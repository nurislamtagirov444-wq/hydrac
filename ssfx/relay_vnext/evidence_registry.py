"""Standalone immutable synthetic evidence intake, never an execution reducer.

Trust boundary: only a local trusted fixture harness seeds context and evidence.
The context's intent_id/resource_id are opaque assertions, NOT a canonical
identity resolver. The resource_alias must equal the existing assigned worker.
D2's canonical intent/alias registry must eventually supply those fields via
its checked binding IN THE SAME Store transaction; this context is only an
immutable evidence reference, never a second admission/resource authority.

A record is accepted only for the exact existing spent lease and its original,
still-current assigned internal observer grant. A newer authority epoch
cannot silently adopt old evidence; explicit reconciliation delegation is
not implemented. Revocation of another participant is not cessation.
RELEASED/CONFLICT retain their original spent lease; late evidence is
recorded PENDING for review, not applied. Unarmed/closed/superseded leases
cannot seed or intake. Task revision may advance since observation: this
is a separate append-only intake, not an ordinary stale-CAS task write.

No fact is applied, no holds are released or reserved, no task/revision,
grant, reply, outbox or result is changed. Pending evidence is NOT YET an
effective resource gate in the existing Store. Future integration must
atomically consult canonical resource bindings plus all pending records
before claim/arm, fold evidence in a separate trusted reconciliation, and
preserve intake despite later grant revocation. No actual provider, external
receipt/source verification, transport, permission or identity attestation.
"""
from dataclasses import astuple, dataclass
from pathlib import Path
import re

from .security import HostIdentity, SecurityError, authorize, _identifier, _integer
from .service import current_assignment, current_grant
from .store import Store


_SHA = re.compile(r"[a-f0-9]{64}", re.ASCII)
_FACTS = frozenset(("C", "E", "N", "L", "X"))
_SERVICE = frozenset(("service_grants", "service_assignments", "service_claims"))
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS fixture_evidence_context (
       project TEXT NOT NULL, queue TEXT NOT NULL,
       task_id TEXT PRIMARY KEY NOT NULL REFERENCES approvals(task_id),
       approval_id TEXT NOT NULL UNIQUE REFERENCES approvals(approval_id),
       approval_digest TEXT NOT NULL, intent_id TEXT NOT NULL UNIQUE,
       resource_alias TEXT NOT NULL, resource_id TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS fixture_evidence_registry (
       evidence_id TEXT PRIMARY KEY NOT NULL,
       task_id TEXT NOT NULL REFERENCES fixture_evidence_context(task_id),
       lease_epoch INTEGER NOT NULL CHECK(lease_epoch>0),
       fact TEXT NOT NULL CHECK(fact IN ('C','E','N','L','X')),
       evidence_sha256 TEXT NOT NULL UNIQUE,
       observer_subject TEXT NOT NULL, observer_epoch INTEGER NOT NULL CHECK(observer_epoch>0))""",
    """CREATE TABLE IF NOT EXISTS fixture_evidence_intake (
       evidence_id TEXT PRIMARY KEY NOT NULL REFERENCES fixture_evidence_registry(evidence_id),
       observed_revision INTEGER NOT NULL CHECK(observed_revision>0),
       received_subject TEXT NOT NULL, received_epoch INTEGER NOT NULL CHECK(received_epoch>0),
       state TEXT NOT NULL CHECK(state='PENDING'),
       conflict_pending INTEGER NOT NULL CHECK(conflict_pending IN (0,1)))""",
)


class EvidenceError(ValueError):
    """Stable fixture diagnostic, never echoes supplied identifiers or bytes."""


@dataclass(frozen=True)
class EvidenceContext:
    project: str
    queue: str
    task_id: str
    approval_id: str
    approval_digest: str
    intent_id: str
    resource_alias: str
    resource_id: str


@dataclass(frozen=True)
class EvidenceStatement:
    evidence_id: str
    context: EvidenceContext
    lease_epoch: int
    fact: str
    evidence_sha256: str
    observer_subject: str
    observer_epoch: int


def _need(condition, reason="denied"):
    if not condition:
        raise EvidenceError(reason)


def _sha(value):
    return type(value) is str and _SHA.fullmatch(value) is not None


def _validate_context(context):
    _need(type(context) is EvidenceContext, "invalid_context")
    _need(all(_identifier(x) for x in (
        context.project, context.queue, context.task_id, context.approval_id,
        context.intent_id, context.resource_alias, context.resource_id))
        and _sha(context.approval_digest), "invalid_context")


def _validate_statement(statement):
    _need(type(statement) is EvidenceStatement, "invalid_statement")
    _validate_context(statement.context)
    _need(_identifier(statement.evidence_id)
          and _integer(statement.lease_epoch, 1)
          and type(statement.fact) is str and statement.fact in _FACTS
          and _sha(statement.evidence_sha256)
          and _identifier(statement.observer_subject)
          and _integer(statement.observer_epoch, 1), "invalid_statement")


def _statement_tuple(statement):
    return (statement.evidence_id, statement.context.task_id,
            statement.lease_epoch, statement.fact, statement.evidence_sha256,
            statement.observer_subject, statement.observer_epoch)


def _reply(row):
    # This is the immutable intake snapshot, NOT the current state of a task.
    return {"evidence_id": row["evidence_id"], "state": row["state"],
            "observed_revision": row["observed_revision"],
            "conflict_pending": bool(row["conflict_pending"]),
            "applied": False, "dispatch": False, "execution_verified": False}


class EvidenceRegistry:
    """Append-only statements on one authoritative synthetic Store.

    Public fixture convenience wrappers open Store._tx; *_in helpers assume
    the TRUSTED caller already owns that SAME Store's BEGIN IMMEDIATE
    transaction, propagates any exception to rollback, and does not return
    successful replies until commit. Helpers never begin/commit separately.
    SQLite cannot attest that an arbitrary caller-supplied transaction is
    the intended writer, so never expose helpers to untrusted callers.
    """

    def __init__(self, store):
        _need(type(store) is Store)
        self._store = store
        with store._tx() as db:
            self._require_tx(db)
            for sql in _SCHEMA:
                db.execute(sql)

    def _require_tx(self, db):
        _need(db.in_transaction, "transaction_required")
        # Guard accidental cross-file helper use. Path equality is not an
        # inode incarnation or stale-copy attestation.
        main = next((r[2] for r in db.execute("PRAGMA database_list")
                     if r[1] == "main"), None)
        _need(type(main) is str and bool(main)
              and Path(main).absolute().as_uri() == self._store._uri, "wrong_store")
        _need(db.execute("PRAGMA foreign_keys").fetchone()[0] == 1,
              "foreign_keys_required")
        names = {r[0] for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        _need(_SERVICE <= names, "service_required")

    def _check_context(self, db, context):
        _validate_context(context)
        assignment = current_assignment(db, context.task_id)
        row = db.execute("""SELECT approval_id,digest,worker
                             FROM service_assignments WHERE task=?""",
                         (context.task_id,)).fetchone()
        approved = self._store._approved(db, context.approval_id)
        _need(assignment is not None and row is not None
              and (assignment.project, assignment.queue, assignment.task,
                   assignment.worker) == (context.project, context.queue,
                                           context.task_id, context.resource_alias)
              and tuple(row) == (context.approval_id, context.approval_digest,
                                 context.resource_alias)
              and approved == (context.approval_id, context.task_id,
                               context.resource_alias, context.approval_digest))
        return assignment

    def bind_fixture(self, context):
        """Trusted harness only: bind an existing approval/assignment once.

        No task need yet be submitted. The recorded canonical labels must
        come from trusted fixture provisioning; no semantic alias resolution.
        """
        with self._store._tx() as db:
            return self._bind_in(db, context)

    def _bind_in(self, db, context):
        self._require_tx(db)
        self._check_context(db, context)
        values = astuple(context)
        old = db.execute("SELECT * FROM fixture_evidence_context WHERE task_id=?",
                         (context.task_id,)).fetchone()
        if old is not None:
            _need(tuple(old) == values, "immutable_context")
            return
        _need(db.execute("""SELECT 1 FROM fixture_evidence_context
                            WHERE intent_id=? OR approval_id=?""",
                         (context.intent_id, context.approval_id)).fetchone() is None,
              "immutable_context")
        db.execute("INSERT INTO fixture_evidence_context VALUES(?,?,?,?,?,?,?,?)", values)

    def _authorize_in(self, db, statement, identity):
        self._require_tx(db)
        _validate_statement(statement)
        context = statement.context
        assignment = self._check_context(db, context)
        bound = db.execute("SELECT * FROM fixture_evidence_context WHERE task_id=?",
                           (context.task_id,)).fetchone()
        _need(bound is not None and tuple(bound) == astuple(context))
        _need(type(identity) is HostIdentity
              and identity.subject == statement.observer_subject
              and type(identity.epoch) is int and identity.epoch == statement.observer_epoch)
        grant = current_grant(db, identity.subject, context.project, context.queue)
        # Reuse the existing role/scope/host gate. Version=0 is an inert
        # envelope for validation only, not a CAS value or a service request.
        request = {"v": 1, "method": "report.receipt", "project": context.project,
                   "queue": context.queue, "task": context.task_id,
                   "key": statement.evidence_id, "version": 0}
        try:
            authorize(request, identity=identity, grant=grant, assignment=assignment)
        except SecurityError:
            raise EvidenceError("denied") from None
        row = db.execute("""SELECT state,epoch,revision FROM tasks WHERE task_id=?""",
                         (context.task_id,)).fetchone()
        claim = db.execute("""SELECT lease_epoch,observer_epoch FROM service_claims
                              WHERE task=?""", (context.task_id,)).fetchone()
        _need(row is not None and row["state"] in ("UNKNOWN", "RELEASED", "CONFLICT")
              and row["epoch"] == statement.lease_epoch
              and claim is not None and tuple(claim) == (statement.lease_epoch,
                                                          statement.observer_epoch))
        return row

    def seed_fixture(self, statement):
        """Trusted local registration, not verification of external evidence."""
        with self._store._tx() as db:
            return self._seed_in(db, statement)

    def _seed_in(self, db, statement):
        _validate_statement(statement)
        # The trusted fixture harness supplies the original observer binding.
        # Even provisioning cannot bind a stale/revoked/closed attempt.
        identity = HostIdentity(statement.observer_subject, statement.observer_epoch,
                                "internal")
        self._authorize_in(db, statement, identity)
        values = _statement_tuple(statement)
        old = db.execute("SELECT * FROM fixture_evidence_registry WHERE evidence_id=?",
                         (statement.evidence_id,)).fetchone()
        if old is not None:
            _need(tuple(old) == values, "immutable_evidence")
            return
        # Digest collision is a conservative rejection, not a claim that a
        # hash identifies a source or proves independent observation.
        _need(db.execute("""SELECT 1 FROM fixture_evidence_registry
                            WHERE evidence_sha256=?""",
                         (statement.evidence_sha256,)).fetchone() is None,
              "digest_already_bound")
        db.execute("INSERT INTO fixture_evidence_registry VALUES(?,?,?,?,?,?,?)", values)

    def intake(self, statement, identity):
        """Record one exact pre-registered statement as PENDING; no reducer."""
        with self._store._tx() as db:
            return self._intake_in(db, statement, identity)

    def _intake_in(self, db, statement, identity):
        task = self._authorize_in(db, statement, identity)
        registered = db.execute("""SELECT * FROM fixture_evidence_registry
                                    WHERE evidence_id=?""",
                                (statement.evidence_id,)).fetchone()
        _need(registered is not None and tuple(registered) == _statement_tuple(statement))
        old = db.execute("SELECT * FROM fixture_evidence_intake WHERE evidence_id=?",
                         (statement.evidence_id,)).fetchone()
        if old is not None:
            _need((old["received_subject"], old["received_epoch"]) ==
                  (identity.subject, identity.epoch))
            return _reply(old)
        # Compare *applied fixture facts* and already accepted PENDING claims.
        # Same-label different digest flags a potential evidence mismatch,
        # not a proven contradictory observation. A CONFLICT is not applied.
        context = statement.context
        previous = db.execute("SELECT fact,evidence_sha256 FROM facts WHERE task_id=?",
                              (context.task_id,)).fetchall()
        pending = db.execute("""SELECT r.fact,r.evidence_sha256
            FROM fixture_evidence_registry r JOIN fixture_evidence_intake i
              ON i.evidence_id=r.evidence_id
            WHERE r.task_id=? AND r.lease_epoch=?""",
                             (context.task_id, statement.lease_epoch)).fetchall()
        labels = {row[0] for row in previous + pending} | {statement.fact}
        conflict = (task["state"] == "CONFLICT" or "X" in labels
                    or {"C", "N"} <= labels
                    or any(row[0] == statement.fact and row[1] != statement.evidence_sha256
                           for row in previous + pending))
        db.execute("INSERT INTO fixture_evidence_intake VALUES(?,?,?,?,?,?)",
                   (statement.evidence_id, task["revision"], identity.subject,
                    identity.epoch, "PENDING", int(conflict)))
        stored = db.execute("SELECT * FROM fixture_evidence_intake WHERE evidence_id=?",
                            (statement.evidence_id,)).fetchone()
        return _reply(stored)
