"""Immutable fictional intent/resource metadata on the existing local Store.

Trusted test harness ONLY: registry IDs are declarations, not real account
identity, consent, semantic-equivalence detection or physical capacity proof.
No API, transport, dispatch, or evidence acceptance is implemented here.

Create this registry on a fresh fixture Store. It has no separate connection
or task authority: binding seeds the single existing Store approval, never a
task/outbox row. The public setup wrappers use Store._tx; *_in helpers only
use the caller's already-open connection and never commit or roll back.
Mutations must be called within Store._tx(write=True) with exceptions escaping
the transaction. Callers must integrate the resource guard into both claim
and arm in that same transaction; the unchanged bare Store/service do NOT
enforce it themselves. This module is not a migration or rollback detector.
"""
import sqlite3

from .security import _identifier
from .store import Store, _require, _sha


_TABLES = frozenset({
    "fixture_intent_meta", "fixture_resources", "fixture_resource_aliases",
    "fixture_intents", "fixture_task_bindings",
})
_SCHEMA = (
    """CREATE TABLE fixture_intent_meta (
       singleton INTEGER PRIMARY KEY CHECK(singleton=1),
       version INTEGER NOT NULL CHECK(version=1))""",
    "INSERT INTO fixture_intent_meta VALUES(1,1)",
    """CREATE TABLE fixture_resources (
       resource_id TEXT PRIMARY KEY NOT NULL,
       unit_capacity INTEGER NOT NULL CHECK(unit_capacity=1))""",
    """CREATE TABLE fixture_resource_aliases (
       subject TEXT PRIMARY KEY NOT NULL,
       resource_id TEXT NOT NULL REFERENCES fixture_resources(resource_id))""",
    """CREATE TABLE fixture_intents (
       intent_id TEXT PRIMARY KEY NOT NULL,
       owner_subject TEXT NOT NULL, action_key TEXT NOT NULL,
       project TEXT NOT NULL, queue TEXT NOT NULL,
       resource_id TEXT NOT NULL REFERENCES fixture_resources(resource_id),
       spec_sha256 TEXT NOT NULL,
       UNIQUE(owner_subject,action_key))""",
    """CREATE TABLE fixture_task_bindings (
       task_id TEXT PRIMARY KEY NOT NULL REFERENCES approvals(task_id),
       intent_id TEXT NOT NULL UNIQUE REFERENCES fixture_intents(intent_id),
       approval_id TEXT NOT NULL UNIQUE REFERENCES approvals(approval_id),
       recipient TEXT NOT NULL REFERENCES fixture_resource_aliases(subject),
       digest TEXT NOT NULL UNIQUE,
       resource_id TEXT NOT NULL REFERENCES fixture_resources(resource_id))""",
    "CREATE INDEX fixture_bindings_by_resource ON fixture_task_bindings(resource_id,task_id)",
)


def _ids(*values):
    # Use the narrower service identifier grammar, not Store's internal
    # colon-bearing identifier format, so bindings can later be integrated.
    _require(all(_identifier(value) for value in values),
             "invalid fixture registry identifier")


def _main_database(db):
    rows = db.execute("PRAGMA database_list").fetchall()
    return next((row[2] for row in rows if row[1] == "main"), None)


def _table_names(db):
    return {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}


class IntentRegistry:
    """One trusted registry alongside the same genuine Store approval ledger.

    An intent's owner/action_key identifies a canonical fictional action even
    across queues and submission representations. The harness must supply the
    same key for known aliases; the module cannot infer semantic identity.
    Multiple worker subjects can share one immutable resource_id. The
    resource guard uses globally bound core task state, never a second spend
    counter. Pending evidence and service integration are future work.
    """

    def __init__(self, store):
        _require(type(store) is Store, "genuine fixture Store required")
        self._store = store
        with store._tx() as db:
            self._database = _main_database(db)
            _require(bool(self._database), "local fixture database required")
            seen = _table_names(db) & _TABLES
            if not seen:
                # Do not silently adopt previously provisioned bare approvals.
                _require(db.execute("SELECT 1 FROM approvals LIMIT 1").fetchone()
                         is None, "fresh fixture ledger required")
                for statement in _SCHEMA:
                    db.execute(statement)
            self._check_in(db)

    def _check_in(self, db):
        _require(type(db) is sqlite3.Connection and db.in_transaction,
                 "active fixture transaction required")
        _require(_main_database(db) == self._database,
                 "different fixture database")
        self._store._check_file(db)
        _require(_TABLES <= _table_names(db), "incomplete fixture registry")
        version = db.execute(
            "SELECT singleton,version FROM fixture_intent_meta").fetchall()
        _require(len(version) == 1 and tuple(version[0]) == (1,1),
                 "unsupported fixture registry version")

    def register_resource(self, resource_id):
        """Provision one fictional capacity unit, exact replay is harmless."""
        with self._store._tx() as db:
            return self.register_resource_in(db,resource_id)

    def register_resource_in(self, db, resource_id):
        self._check_in(db)
        _ids(resource_id)
        db.execute("""INSERT INTO fixture_resources VALUES(?,1)
                      ON CONFLICT(resource_id) DO NOTHING""", (resource_id,))
        return resource_id

    def register_alias(self, subject, resource_id):
        """Provision a fictional stable subject's permanent resource mapping."""
        with self._store._tx() as db:
            return self.register_alias_in(db,subject,resource_id)

    def register_alias_in(self, db, subject, resource_id):
        self._check_in(db)
        _ids(subject,resource_id)
        _require(db.execute("SELECT 1 FROM fixture_resources WHERE resource_id=?",
                            (resource_id,)).fetchone() is not None,
                 "unknown fixture resource")
        old = db.execute("""SELECT resource_id FROM fixture_resource_aliases
                            WHERE subject=?""", (subject,)).fetchone()
        if old is not None:
            _require(old[0] == resource_id, "immutable fixture resource alias")
        else:
            db.execute("INSERT INTO fixture_resource_aliases VALUES(?,?)",
                       (subject,resource_id))
        return resource_id

    def register_intent(self, *, intent_id, owner_subject, action_key, project,
                        queue, resource_id, spec_sha256):
        """Register canonical owner action; different IDs cannot alias its key."""
        with self._store._tx() as db:
            return self.register_intent_in(
                db,intent_id=intent_id,owner_subject=owner_subject,
                action_key=action_key,project=project,queue=queue,
                resource_id=resource_id,spec_sha256=spec_sha256)

    def register_intent_in(self, db, *, intent_id, owner_subject, action_key,
                           project, queue, resource_id, spec_sha256):
        self._check_in(db)
        _ids(intent_id,owner_subject,action_key,project,queue,resource_id)
        _sha(spec_sha256)
        _require(db.execute("SELECT 1 FROM fixture_resources WHERE resource_id=?",
                            (resource_id,)).fetchone() is not None,
                 "unknown fixture resource")
        binding = (intent_id,owner_subject,action_key,project,queue,resource_id,
                   spec_sha256)
        row = db.execute("SELECT * FROM fixture_intents WHERE intent_id=?",
                         (intent_id,)).fetchone()
        if row is not None:
            _require(tuple(row)==binding, "immutable fixture intent")
        else:
            _require(db.execute("""SELECT 1 FROM fixture_intents
                                    WHERE owner_subject=? AND action_key=?""",
                                (owner_subject,action_key)).fetchone() is None,
                     "canonical fixture action already registered")
            db.execute("INSERT INTO fixture_intents VALUES(?,?,?,?,?,?,?)",binding)
        return intent_id

    def bind_task(self, *, intent_id, owner_subject, action_key, project,
                  queue, spec_sha256, approval_id, task_id, recipient, digest):
        """Seed the core approval and its permanent intent binding atomically.

        No task admission here. A later service integration must also insert
        the validated service_assignment using the same Store._tx, and must
        not separately call Store._seed_in or adopt old unbound grants.
        """
        with self._store._tx() as db:
            return self.bind_task_in(
                db,intent_id=intent_id,owner_subject=owner_subject,
                action_key=action_key,project=project,queue=queue,
                spec_sha256=spec_sha256,approval_id=approval_id,task_id=task_id,
                recipient=recipient,digest=digest)

    def bind_task_in(self, db, *, intent_id, owner_subject, action_key, project,
                     queue, spec_sha256, approval_id, task_id, recipient, digest):
        self._check_in(db)
        _ids(intent_id,owner_subject,action_key,project,queue,approval_id,task_id,
             recipient)
        _sha(spec_sha256)
        _sha(digest)
        intent = db.execute("SELECT * FROM fixture_intents WHERE intent_id=?",
                            (intent_id,)).fetchone()
        _require(intent is not None and
                 (intent["owner_subject"],intent["action_key"],intent["project"],
                  intent["queue"],intent["spec_sha256"]) ==
                 (owner_subject,action_key,project,queue,spec_sha256),
                 "fixture intent binding mismatch")
        resource_id = intent["resource_id"]
        alias = db.execute("""SELECT resource_id FROM fixture_resource_aliases
                              WHERE subject=?""", (recipient,)).fetchone()
        _require(alias is not None and alias[0]==resource_id,
                 "fixture resource alias mismatch")
        binding = (task_id,intent_id,approval_id,recipient,digest,resource_id)
        old = db.execute("SELECT * FROM fixture_task_bindings WHERE intent_id=?",
                         (intent_id,)).fetchone()
        if old is not None:
            _require(tuple(old)==binding, "fixture intent already bound")
            return self.binding_in(db,task_id)

        # The existing Store ledger is authoritative. Never adopt a prior
        # unbound core grant, irrespective of matching bytes or task state.
        _require(db.execute("""SELECT 1 FROM approvals WHERE approval_id=?
                                OR task_id=? OR digest=?""",
                            (approval_id,task_id,digest)).fetchone() is None,
                 "fixture approval, task or digest already bound")
        self._store._seed_in(db,approval_id,task_id,recipient,digest)
        db.execute("INSERT INTO fixture_task_bindings VALUES(?,?,?,?,?,?)",binding)
        return self.binding_in(db,task_id)

    def binding_in(self, db, task_id):
        """Read exact bound registry/core metadata on caller's transaction.

        This is not authorization. The future service must separately compare
        current scope, grant, assignment, lease, request payload and revision.
        """
        self._check_in(db)
        _ids(task_id)
        row = db.execute("""SELECT b.task_id,b.intent_id,b.approval_id,b.recipient,
                                   b.digest,b.resource_id,i.owner_subject,i.action_key,
                                   i.project,i.queue,i.spec_sha256
                            FROM fixture_task_bindings b
                            JOIN fixture_intents i ON i.intent_id=b.intent_id
                            JOIN fixture_resource_aliases a ON a.subject=b.recipient
                            JOIN approvals g ON g.task_id=b.task_id
                            WHERE b.task_id=? AND i.resource_id=b.resource_id
                              AND a.resource_id=b.resource_id
                              AND g.approval_id=b.approval_id
                              AND g.recipient=b.recipient AND g.digest=b.digest""",
                         (task_id,)).fetchone()
        _require(row is not None, "unknown or inconsistent fixture task binding")
        return dict(row)

    def must_have_free_resource_in(self, db, task_id):
        """Fail closed if a globally bound resource is occupied/quarantined.

        Call immediately before the existing core claim/arm transition in
        the SAME write transaction; the core still checks task state, pause,
        epoch and ordinary recipient hold. Own task excluded to permit arm
        of its own CLAIMED lease; this check alone never admits anything.
        An unbound/inconsistent held core task blocks conservatively rather
        than being ignored. Future evidence-intake PENDING gates are separate.
        """
        binding = self.binding_in(db,task_id)
        held = db.execute("""SELECT t.task_id FROM tasks t
                             WHERE t.state IN ('CLAIMED','UNKNOWN','CONFLICT')
                               AND t.task_id<>?""", (task_id,)).fetchall()
        for row in held:
            other = self.binding_in(db,row[0])  # missing binding fails closed
            _require(other["resource_id"]!=binding["resource_id"],
                     "fixture resource held or quarantined")
