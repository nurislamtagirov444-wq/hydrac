"""Offline fixture service: authorize, CAS, mutate and save reply in one SQLite tx.

This is not a remote API. The caller must be a trusted test harness which assigns
fictional stable subjects and feeds predecoded, schema-safe payload objects. It
does not authenticate OAuth, establish real identities/independence, verify
artifacts, deliver events, or dispatch commands. An arm reply (including exact
replay) is a historical task snapshot, never a launch permit.
"""
import hashlib
import json
import re

from .security import (
    Assignment, Grant, HostIdentity, SecurityError, authorize, decode_request,
    _identifier, _integer, _require,
)
from .store import Store, RelayError

_ROLES = frozenset({"owner","coordinator","worker","observer","reviewer","adapter"})
_SHA = re.compile(r"[0-9a-f]{64}", re.ASCII)
_FIELDS = {
    "submit": {"approval_id","task_id","recipient","digest"},
    "claim": set(), "report.arm": {"epoch"},
    "report.receipt": {"fact","evidence_sha256"}, "status": set(),
}
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS service_grants (
      subject TEXT NOT NULL, project TEXT NOT NULL, queue TEXT NOT NULL,
      role TEXT NOT NULL, epoch INTEGER NOT NULL CHECK(epoch>0),
      revoked INTEGER NOT NULL CHECK(revoked IN (0,1)),
      PRIMARY KEY(subject,project,queue))""",
    """CREATE TABLE IF NOT EXISTS service_assignments (
      task TEXT PRIMARY KEY NOT NULL, project TEXT NOT NULL, queue TEXT NOT NULL,
      worker TEXT NOT NULL, observer TEXT NOT NULL, reviewer TEXT NOT NULL,
      adapter TEXT, approval_id TEXT NOT NULL UNIQUE, digest TEXT NOT NULL UNIQUE)""",
    """CREATE TABLE IF NOT EXISTS service_claims (
      task TEXT PRIMARY KEY NOT NULL REFERENCES service_assignments(task),
      lease_epoch INTEGER NOT NULL,
      worker_epoch INTEGER NOT NULL, observer_epoch INTEGER NOT NULL,
      reviewer_epoch INTEGER NOT NULL, adapter_epoch INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS service_replies (
      subject TEXT NOT NULL, project TEXT NOT NULL, queue TEXT NOT NULL, method TEXT NOT NULL,
      key TEXT NOT NULL, digest TEXT NOT NULL, reply TEXT NOT NULL,
      PRIMARY KEY(subject,project,queue,method,key))""",
)


def _sha(value):
    return type(value) is str and _SHA.fullmatch(value) is not None


def _json(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=True,
                      separators=(",",":"), allow_nan=False)


def _payload(method, value):
    _require(type(value) is dict, "invalid_payload")
    payload = dict(value)
    _require(payload.keys() == _FIELDS[method], "invalid_payload")
    if method == "submit":
        _require(all(_identifier(payload[k]) for k in ("approval_id","task_id","recipient"))
                 and _sha(payload["digest"]), "invalid_payload")
    elif method == "report.arm":
        _require(_integer(payload["epoch"],1), "invalid_payload")
    elif method == "report.receipt":
        _require(type(payload["fact"]) is str and payload["fact"] in ("C","E","N","L","X")
                 and _sha(payload["evidence_sha256"]), "invalid_payload")
    return payload


def current_grant(db, subject, project, queue):
    """Read the exact synthetic scope from the caller's current store transaction."""
    row = db.execute("""SELECT subject,project,queue,role,epoch,revoked FROM service_grants
                        WHERE subject=? AND project=? AND queue=?""",
                     (subject,project,queue)).fetchone()
    return None if row is None else Grant(*tuple(row)[:-1], revoked=bool(row[-1]))


def current_assignment(db, task):
    """This fixture binds an immutable assignment to a single task ID globally."""
    row = db.execute("""SELECT project,queue,task,worker,observer,reviewer,adapter
                        FROM service_assignments WHERE task=?""", (task,)).fetchone()
    return None if row is None else Assignment(*tuple(row))


def _participant_epochs(db, assignment):
    epochs = []
    for role in ("worker","observer","reviewer","adapter"):
        subject = getattr(assignment,role)
        _require(_identifier(subject), "denied")
        grant = current_grant(db,subject,assignment.project,assignment.queue)
        _require(grant is not None and not grant.revoked and grant.role == role
                 and _integer(grant.epoch,1), "denied")
        epochs.append(grant.epoch)
    return tuple(epochs)


def _invalidate_claims(store, db, subject, project, queue):
    # Revoke before any arm in the same serialization boundary. Never touch
    # already-spent attempts or interpret revocation as proof of quiescence.
    rows = db.execute("""SELECT a.task,t.epoch FROM service_assignments a
                    JOIN tasks t ON t.task_id=a.task
                    WHERE a.project=? AND a.queue=? AND t.state='CLAIMED'
                    AND (? IN (a.worker,a.observer,a.reviewer,a.adapter))""",
                    (project,queue,subject)).fetchall()
    for task, epoch in rows:
        store._close_claim_in(db,task,epoch)
        db.execute("DELETE FROM service_claims WHERE task=?", (task,))


class FixtureService:
    def __init__(self, path):
        self._store = Store(path)
        with self._store._tx() as db:
            for stmt in _SCHEMA:
                db.execute(stmt)

    def configure_grant(self, grant):
        """Trusted harness provisioning, never a method available to a client."""
        _require(type(grant) is Grant and
                 all(_identifier(x) for x in (grant.subject,grant.project,grant.queue,grant.role))
                 and grant.role in _ROLES and _integer(grant.epoch,1)
                 and type(grant.revoked) is bool, "denied")
        scope = (grant.subject,grant.project,grant.queue)
        with self._store._tx() as db:
            old = current_grant(db,*scope)
            if old == grant:
                return
            _require(old is None or old.epoch < grant.epoch, "denied")
            if old is not None:
                _invalidate_claims(self._store,db,*scope)
            db.execute("""
                INSERT INTO service_grants VALUES(?,?,?,?,?,?)
                ON CONFLICT(subject,project,queue) DO UPDATE SET
                    role=excluded.role, epoch=excluded.epoch, revoked=excluded.revoked
                """, (*scope,grant.role,grant.epoch,int(grant.revoked)))

    def revoke(self, subject, project, queue):
        """Trusted harness revokes one exact grant; unaffected receipts remain recorded."""
        scope = (subject,project,queue)
        _require(all(_identifier(x) for x in scope), "denied")
        with self._store._tx() as db:
            old = current_grant(db,*scope)
            _require(old is not None, "denied")
            if old.revoked:
                return
            _require(_integer(old.epoch+1,1), "denied")
            _invalidate_claims(self._store,db,*scope)
            db.execute("""UPDATE service_grants SET epoch=epoch+1,revoked=1
                          WHERE subject=? AND project=? AND queue=?""", scope)

    def seed_fixture(self, assignment, approval_id, digest):
        """Trusted local setup only. Nothing here confirms real account consent."""
        _require(type(assignment) is Assignment and _identifier(approval_id) and _sha(digest),
                 "denied")
        a = assignment
        parties = (a.worker,a.observer,a.reviewer)
        if a.adapter is not None:
            parties += (a.adapter,)
        _require(all(_identifier(x) for x in (a.project,a.queue,a.task,*parties))
                 and len(set(parties)) == len(parties), "denied")
        try:
            with self._store._tx() as db:
                old = db.execute("SELECT * FROM service_assignments WHERE task=?",
                                 (a.task,)).fetchone()
                binding = (a.task,a.project,a.queue,a.worker,a.observer,a.reviewer,
                           a.adapter,approval_id,digest)
                if old is not None:
                    _require(tuple(old)==binding, "denied")
                    return
                # Do not adopt unscoped approval/task state seeded through Store directly.
                _require(db.execute("""SELECT 1 FROM approvals
                                       WHERE approval_id=? OR task_id=? OR digest=?""",
                                    (approval_id,a.task,digest)).fetchone() is None, "denied")
                self._store._seed_in(db,approval_id,a.task,a.worker,digest)
                db.execute("INSERT INTO service_assignments VALUES(?,?,?,?,?,?,?,?,?)", binding)
        except RelayError:
            raise SecurityError("denied") from None

    def handle(self, raw: bytes, payload: dict, identity: HostIdentity) -> dict:
        """Strict selector/payload, current auth first, exact replay then CAS and effect."""
        request = decode_request(raw)
        method = request["method"]
        _require(method in _FIELDS, "unsupported")
        data = _payload(method,payload)
        _require(type(identity) is HostIdentity and _identifier(identity.subject), "denied")
        project, queue = request["project"], request["queue"]
        task = data["task_id"] if method == "submit" else request["task"]
        try:
            with self._store._tx(write=method != "status") as db:
                grant = current_grant(db,identity.subject,project,queue)
                assignment = current_assignment(db,task)
                authorize(request,identity=identity,grant=grant,assignment=assignment)
                _require(assignment is not None and
                         (assignment.project,assignment.queue)==(project,queue), "denied")

                binding = db.execute("""SELECT approval_id,digest,worker
                                        FROM service_assignments WHERE task=?""",
                                     (task,)).fetchone()
                if method == "submit":
                    _require(tuple(binding)==(data["approval_id"],data["digest"],data["recipient"]),
                             "denied")
                found = db.execute("SELECT 1 FROM tasks WHERE task_id=?", (task,)).fetchone()
                if method != "submit":
                    _require(found is not None, "denied")
                view = self._store._view(db,task) if found else None
                if view is not None:
                    _require(tuple(binding)==(view["approval_id"],view["digest"],view["recipient"]),
                             "denied")
                if method == "status":
                    return view

                epochs = None
                if method == "report.arm":
                    # Current participant grants AND recorded claim authority are
                    # checked even on a replay: no expired authority is returned.
                    epochs = _participant_epochs(db,assignment)
                    claim = db.execute("""SELECT lease_epoch,worker_epoch,observer_epoch,
                                          reviewer_epoch,adapter_epoch FROM service_claims
                                          WHERE task=?""", (task,)).fetchone()
                    _require(claim is not None and tuple(claim)==(data["epoch"],*epochs)
                             and view["epoch"] == data["epoch"], "denied")

                key = (identity.subject,project,queue,method,request["key"])
                digest = hashlib.sha256(_json([request,data]).encode("ascii")).hexdigest()
                prior = db.execute("""SELECT digest,reply FROM service_replies
                                      WHERE subject=? AND project=? AND queue=? AND method=? AND key=?""",
                                   key).fetchone()
                if prior is not None:
                    _require(prior["digest"]==digest, "idempotency_conflict")
                    return json.loads(prior["reply"])

                _require(request["version"] == (0 if view is None else view["revision"]),
                         "version_conflict")
                if method == "submit":
                    # A different key cannot convert prior consent into new admission.
                    _require(view is None, "version_conflict")
                    reply = self._store._submit_in(db,data["approval_id"],task,data["recipient"],data["digest"])
                elif method == "claim":
                    epochs = _participant_epochs(db,assignment)
                    reply = self._store._claim_in(db,task,identity.subject)
                    db.execute("""INSERT INTO service_claims VALUES(?,?,?,?,?,?)
                                  ON CONFLICT(task) DO UPDATE SET
                                  lease_epoch=excluded.lease_epoch,worker_epoch=excluded.worker_epoch,
                                  observer_epoch=excluded.observer_epoch,reviewer_epoch=excluded.reviewer_epoch,
                                  adapter_epoch=excluded.adapter_epoch""",
                               (task,reply["epoch"],*epochs))
                elif method == "report.arm":
                    _require(not view["spent"], "version_conflict")
                    _require(self._store._arm_in(db,task,data["epoch"]), "version_conflict")
                    reply = self._store._view(db,task)
                else:
                    reply = self._store._fact_in(db,task,data["fact"],data["evidence_sha256"])
                db.execute("INSERT INTO service_replies VALUES(?,?,?,?,?,?,?)", (*key,digest,_json(reply)))
                return reply
        except RelayError:
            # Mapping is after leaving _tx; no partial operation can commit.
            raise SecurityError("state_conflict") from None
