"""Immutable synthetic result and review statements on the shared fixture Store.

These are typed statements from fictional assigned participants, not observed
external work, artifact validation, approval, execution, or quiescence. No
filesystem artifact is opened; a digest is merely a bound identifier. Result
and verdict each have a single immutable version. Neither can release a hold,
alter task revision, or add execution evidence. The fixture service supplies
current grants, assignments, and the original claim epoch in the same tx.
"""
import hashlib
import json
import re

from .security import (HostIdentity, SecurityError, authorize, decode_request,
                       _identifier, _integer, _require)
from .service import current_grant, current_assignment
from .store import Store, RelayError


_SHA = re.compile(r"[0-9a-f]{64}", re.ASCII)
_FIELDS = frozenset({"approval_id", "approval_digest", "epoch", "result_version",
                     "artifact_sha256", "criteria_sha256"})
_SERVICE_TABLES = frozenset({"service_grants", "service_assignments", "service_claims",
                             "service_replies"})
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS fixture_results (
       task_id TEXT PRIMARY KEY NOT NULL REFERENCES tasks(task_id),
       approval_id TEXT NOT NULL REFERENCES approvals(approval_id),
       approval_digest TEXT NOT NULL, lease_epoch INTEGER NOT NULL,
       result_version INTEGER NOT NULL CHECK(result_version=1),
       worker TEXT NOT NULL, worker_epoch INTEGER NOT NULL,
       artifact_sha256 TEXT NOT NULL, criteria_sha256 TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS fixture_result_verdicts (
       task_id TEXT PRIMARY KEY NOT NULL REFERENCES fixture_results(task_id),
       reviewer TEXT NOT NULL, reviewer_epoch INTEGER NOT NULL,
       verdict TEXT NOT NULL CHECK(verdict IN ('accept','reject')))""",
)


def _sha(value):
    return type(value) is str and _SHA.fullmatch(value) is not None


def _json(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=True,
                      separators=(",", ":"), allow_nan=False)


def _payload(method, value):
    _require(type(value) is dict, "invalid_payload")
    payload = dict(value)
    fields = _FIELDS if method == "report.result" else _FIELDS | {"verdict"}
    _require(payload.keys() == fields and _identifier(payload["approval_id"])
             and _integer(payload["epoch"], 1)
             and type(payload["result_version"]) is int and payload["result_version"] == 1
             and all(_sha(payload[k]) for k in ("approval_digest","artifact_sha256",
                                               "criteria_sha256")), "invalid_payload")
    if method == "report.verify":
        _require(type(payload["verdict"]) is str and payload["verdict"] in ("accept","reject"),
                 "invalid_payload")
    return payload


def _service_ready(db):
    names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    _require(_SERVICE_TABLES <= names, "denied")


class ResultLedger:
    """One synthetic shared authority. No separate task store or auth bypass."""

    def __init__(self, store):
        _require(type(store) is Store, "denied")
        self._store = store
        with store._tx() as db:
            for stmt in _SCHEMA:
                db.execute(stmt)

    def submit(self, raw, payload, identity):
        return self._handle("report.result", raw, payload, identity)

    def verify(self, raw, payload, identity):
        return self._handle("report.verify", raw, payload, identity)

    def _authorize_in(self, db, request, identity, data):
        _service_ready(db)
        project, queue, task = (request["project"],request["queue"],request["task"])
        grant = current_grant(db,identity.subject,project,queue)
        assignment = current_assignment(db,task)
        authorize(request,identity=identity,grant=grant,assignment=assignment)
        row = db.execute("""SELECT approval_id,digest,worker FROM service_assignments
                            WHERE task=?""", (task,)).fetchone()
        view = self._store._view(db,task)
        _require(row is not None and tuple(row)==(view["approval_id"],view["digest"],
                                                   view["recipient"])
                 and (data["approval_id"],data["approval_digest"])==
                     (view["approval_id"],view["digest"])
                 and view["state"] in ("UNKNOWN","RELEASED") and view["spent"]
                 and view["epoch"] == data["epoch"], "denied")
        claim = db.execute("""SELECT lease_epoch,worker_epoch,reviewer_epoch FROM service_claims
                              WHERE task=?""", (task,)).fetchone()
        # A fresh grant cannot silently adopt a spent claim from a previous
        # authority epoch. No live pilot or reassignment support exists here.
        role_epoch = "worker_epoch" if request["method"] == "report.result" else "reviewer_epoch"
        _require(claim is not None and claim["lease_epoch"] == view["epoch"]
                 and claim[role_epoch] == identity.epoch, "denied")
        return assignment, view, claim

    @staticmethod
    def _base_reply(task, worker, data):
        return {**{k:data[k] for k in _FIELDS}, "task_id":task, "worker":worker,
                "artifact_verified":False, "execution_verified":False,
                "state":"RESULT_REPORTED"}

    def _submit_in(self, db, request, data, identity):
        task = request["task"]
        _require(db.execute("SELECT 1 FROM fixture_results WHERE task_id=?", (task,)).fetchone()
                 is None, "version_conflict")
        db.execute("""INSERT INTO fixture_results VALUES(?,?,?,?,?,?,?,?,?)""",
                   (task,data["approval_id"],data["approval_digest"],data["epoch"],
                    data["result_version"],identity.subject,identity.epoch,data["artifact_sha256"],
                    data["criteria_sha256"]))
        return self._base_reply(task, identity.subject, data)

    def _verify_in(self, db, request, data, identity, assignment, claim):
        task = request["task"]
        result = db.execute("SELECT * FROM fixture_results WHERE task_id=?", (task,)).fetchone()
        _require(result is not None and result["worker"]==assignment.worker
                 and result["worker"]!=identity.subject
                 and result["worker_epoch"]==claim["worker_epoch"]
                 and result["approval_id"]==data["approval_id"]
                 and result["approval_digest"]==data["approval_digest"]
                 and result["lease_epoch"]==data["epoch"]
                 and result["result_version"]==data["result_version"]
                 and result["artifact_sha256"]==data["artifact_sha256"]
                 and result["criteria_sha256"]==data["criteria_sha256"], "denied")
        _require(db.execute("SELECT 1 FROM fixture_result_verdicts WHERE task_id=?", (task,))
                 .fetchone() is None, "version_conflict")
        verdict = data["verdict"]
        db.execute("INSERT INTO fixture_result_verdicts VALUES(?,?,?,?)",
                   (task,identity.subject,identity.epoch,verdict))
        reply = self._base_reply(task, result["worker"], data)
        reply.update(reviewer=identity.subject, verdict=verdict,
                     state="FIXTURE_ACCEPTED" if verdict=="accept" else "FIXTURE_REJECTED")
        return reply

    def _handle(self, method, raw, payload, identity):
        request = decode_request(raw)
        _require(request["method"]==method, "denied")
        data = _payload(method,payload)
        _require(type(identity) is HostIdentity and _identifier(identity.subject), "denied")
        try:
            with self._store._tx() as db:
                assignment, view, claim = self._authorize_in(db,request,identity,data)
                key = (identity.subject,request["project"],request["queue"],
                       method,request["key"])
                digest = hashlib.sha256(_json([request,data]).encode("ascii")).hexdigest()
                # Exact replay only after rechecking current authorization and
                # lease binding. Original CAS applies only to first mutation.
                prior = db.execute("""SELECT digest,reply FROM service_replies WHERE subject=?
                           AND project=? AND queue=? AND method=? AND key=?""", key).fetchone()
                if prior is not None:
                    _require(prior["digest"]==digest, "idempotency_conflict")
                    return json.loads(prior["reply"])
                _require(request["version"]==view["revision"], "version_conflict")
                if method=="report.result":
                    reply = self._submit_in(db,request,data,identity)
                else:
                    reply = self._verify_in(db,request,data,identity,assignment,claim)
                db.execute("INSERT INTO service_replies VALUES(?,?,?,?,?,?,?)",
                           (*key,digest,_json(reply)))
                return reply
        except RelayError:
            raise SecurityError("state_conflict") from None
