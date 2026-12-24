"""Explicit opt-in bound LOCAL fixture service; no API/transport/remote actions.

A single trusted fresh Store owns tasks, approvals, facts and reply ledger.
IntentRegistry adds immutable metadata, not execution authority. Reuse
FixtureService.handle/configure_grant/revoke unchanged with an explicit narrow
Store adapter: every protected view/binding and new claim/arm checks the
registry inside that very same Store transaction. No generic delegation of
Store operations. Base/bare service remains unchanged and MUST NOT be mixed
with bound service except deliberate synthetic negative tests.

The legacy internal fixture receipt path is available ONLY before evidence
registry tables exist. Once such tables exist, new legacy fact writes are
denied, and claim/arm require an explicitly provided trusted resource gate.
Pending evidence application/reconciliation is not implemented here.

Initialize on a fresh isolated Store or reopen the exact marked bound fixture.
No migration, account/physical-resource identity, real grant, dispatch,
artifact authenticity, remote verification, or rollback/failover claim.
"""
from .intent_registry import IntentRegistry
from .security import Assignment, SecurityError, decode_request, _identifier, _require
from .service import FixtureService, _SCHEMA as _SERVICE_SCHEMA, _sha
from .store import Store, RelayError


_CORE_TABLES = frozenset({"control","approvals","tasks","outbox","facts"})
_SERVICE_TABLES = frozenset({"service_grants","service_assignments","service_claims",
                             "service_replies","service_cursors"})
_MARKER = "fixture_bound_service_meta"


def _tables(db):
    return {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}


def _has_evidence(db):
    # Fail closed even on a partial/incomplete evidence schema.
    return any(name.startswith("fixture_evidence_") for name in _tables(db))


class _BoundStore:
    """Only methods actually used by unchanged FixtureService.

    The core Store serializes state/CAS/commit and retains its own ordinary
    slot checks. This adapter enforces additional immutable binding/resource
    checks; it never creates another connection or shadows mutable task state.
    """

    def __init__(self, core, registry, resource_gate):
        self._core = core
        self._registry = registry
        self._resource_gate = resource_gate

    def _tx(self, write=True):
        return self._core._tx(write=write)

    def binding_in(self, db, task_id):
        """Check exact canonical binding and existing service assignment.

        This accessor is for same-transaction trusted fixture integration;
        it is not an authorization check or public tool.
        """
        try:
            binding = self._registry.binding_in(db,task_id)
        except RelayError:
            raise SecurityError("denied") from None
        row = db.execute("""SELECT project,queue,worker,approval_id,digest
                            FROM service_assignments WHERE task=?""",
                         (task_id,)).fetchone()
        _require(row is not None and tuple(row)==(
            binding["project"],binding["queue"],binding["recipient"],
            binding["approval_id"],binding["digest"]), "denied")
        return binding

    def _view(self, db, task_id):
        # Base handle obtains the view AFTER current authorization and BEFORE
        # exact replay lookup, CAS, and any task transition. A legacy task
        # cannot become bound merely by a replay or status/claim request.
        self.binding_in(db,task_id)
        return self._core._view(db,task_id)

    def _submit_in(self, db, approval_id, task_id, recipient, digest):
        binding = self.binding_in(db,task_id)
        _require((approval_id,recipient,digest)==(
            binding["approval_id"],binding["recipient"],binding["digest"]), "denied")
        return self._core._submit_in(db,approval_id,task_id,recipient,digest)

    def _must_allow_resource_in(self, db, task_id):
        binding = self.binding_in(db,task_id)
        self._registry.must_have_free_resource_in(db,task_id)
        if self._resource_gate is None:
            _require(not _has_evidence(db), "state_conflict")
        else:
            # Expected contract: trusted gate(db, canonical resource_id)
            # returns None on success, raises on denial; must only read within
            # this transaction, never open/commit/rollback or call external I/O.
            try:
                result = self._resource_gate(db,binding["resource_id"])
            except ValueError:
                raise SecurityError("state_conflict") from None
            _require(result is None and db.in_transaction, "state_conflict")

    def _claim_in(self, db, task_id, recipient):
        binding = self.binding_in(db,task_id)
        _require(recipient==binding["recipient"], "denied")
        self._must_allow_resource_in(db,task_id)
        return self._core._claim_in(db,task_id,recipient)

    def _arm_in(self, db, task_id, epoch):
        self._must_allow_resource_in(db,task_id)
        return self._core._arm_in(db,task_id,epoch)

    def _close_claim_in(self, db, task_id, epoch):
        # Protective revoke must remain possible for an unarmed legacy row,
        # even if it is unbound. Core only closes exact CLAIMED/epoch; no
        # admission, spend, unknown release, or permission is created.
        return self._core._close_claim_in(db,task_id,epoch)

    def _fact_in(self, db, task_id, fact, evidence_sha256):
        self.binding_in(db,task_id)
        # When evidence intake is installed, do not bypass it with the older
        # synthetic bare-fact route. Historical exact replays remain historical.
        _require(not _has_evidence(db), "state_conflict")
        return self._core._fact_in(db,task_id,fact,evidence_sha256)


class BoundFixtureService(FixtureService):
    """Trusted local opt-in service constructed from a genuine Store instance.

    resource_gate is an optional trusted local callable with signature
    must_allow_resource_in(db, resource_id) -> None (raise on failure).
    It is consulted before every NEW claim/arm inside Store._tx; never
    supplied by a request. To use the future evidence gate, provide it on
    reopen over the same Store. No automatic retry or stale task mutation.
    Inherited exact replay returns only old snapshots, not renewed authority.

    Supported task methods: submit, status, claim, internal report.arm and
    pre-evidence internal report.receipt. whoami reuses current-grant logic.
    inbox is deliberately unsupported until bound row filtering is integrated.
    No public result/verify, transport or provider interfaces.
    """

    def __init__(self, store, *, resource_gate=None):
        _require(type(store) is Store, "denied")
        _require(resource_gate is None or callable(resource_gate), "denied")
        self._core = store

        # No adoption of an old service or standalone registry. Initialization
        # spans IntentRegistry's own setup transaction; a crash before READY
        # leaves an incomplete disposable fixture which is rejected, not
        # silently repaired or treated as an empty bound ledger.
        with store._tx() as db:
            tables = _tables(db)
            fresh = _MARKER not in tables
            if fresh:
                _require(tables == _CORE_TABLES and
                         db.execute("SELECT 1 FROM approvals LIMIT 1").fetchone()
                         is None, "denied")
                db.execute("""CREATE TABLE fixture_bound_service_meta (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    version INTEGER NOT NULL CHECK(version=1),
                    phase TEXT NOT NULL CHECK(phase IN ('INIT','READY')))""")
                db.execute("INSERT INTO fixture_bound_service_meta VALUES(1,1,'INIT')")
            else:
                marker = db.execute(
                    "SELECT singleton,version,phase FROM fixture_bound_service_meta").fetchall()
                _require(len(marker)==1 and tuple(marker[0])==(1,1,"READY")
                         and _SERVICE_TABLES <= tables and "fixture_intent_meta" in tables,
                         "denied")

        self._registry = IntentRegistry(store)
        if fresh:
            with store._tx() as db:
                for statement in _SERVICE_SCHEMA:
                    db.execute(statement)
                db.execute("UPDATE fixture_bound_service_meta SET phase='READY' WHERE singleton=1")
        self._store = _BoundStore(store,self._registry,resource_gate)

    def register_resource(self, resource_id):
        """Trusted synthetic registry provisioning only."""
        return self._registry.register_resource(resource_id)

    def register_alias(self, subject, resource_id):
        return self._registry.register_alias(subject,resource_id)

    def register_intent(self, *, intent_id, owner_subject, action_key, project,
                        queue, resource_id, spec_sha256):
        return self._registry.register_intent(
            intent_id=intent_id,owner_subject=owner_subject,action_key=action_key,
            project=project,queue=queue,resource_id=resource_id,spec_sha256=spec_sha256)

    def binding_in(self, db, task_id):
        """Internal exact canonical accessor for future D4 gate/evidence intake."""
        return self._store.binding_in(db,task_id)

    def seed_fixture(self, assignment, approval_id, digest, *,
                     intent_id, owner_subject, action_key, spec_sha256):
        """Trusted seed: registry + single core approval + assignment atomically.

        The exact assignment schema matches FixtureService.seed_fixture, but
        canonical registry binding replaces its standalone _seed_in call.
        No existing bare grants or assignments are adopted.
        """
        _require(type(assignment) is Assignment and _identifier(approval_id)
                 and _sha(digest), "denied")
        a = assignment
        parties = (a.worker,a.observer,a.reviewer,a.adapter)
        _require(all(_identifier(x) for x in (a.project,a.queue,a.task,*parties))
                 and len(set(parties))==len(parties), "denied")
        row = (a.task,a.project,a.queue,a.worker,a.observer,a.reviewer,
               a.adapter,approval_id,digest)
        try:
            with self._core._tx() as db:
                old = db.execute("SELECT * FROM service_assignments WHERE task=?",
                                 (a.task,)).fetchone()
                if old is not None:
                    _require(tuple(old)==row, "denied")
                else:
                    _require(db.execute("""SELECT 1 FROM approvals
                                            WHERE approval_id=? OR task_id=? OR digest=?""",
                                        (approval_id,a.task,digest)).fetchone() is None,
                             "denied")
                self._registry.bind_task_in(
                    db,intent_id=intent_id,owner_subject=owner_subject,action_key=action_key,
                    project=a.project,queue=a.queue,spec_sha256=spec_sha256,
                    approval_id=approval_id,task_id=a.task,recipient=a.worker,digest=digest)
                if old is None:
                    db.execute("INSERT INTO service_assignments VALUES(?,?,?,?,?,?,?,?,?)",row)
                # Same transaction, including exact seed replay. Binding
                # accessor checks original core ledger and service assignment.
                self.binding_in(db,a.task)
        except RelayError:
            raise SecurityError("denied") from None

    def handle(self, raw, payload, identity):
        request = decode_request(raw)
        _require(request["method"] != "inbox", "unsupported")
        return super().handle(raw,payload,identity)
