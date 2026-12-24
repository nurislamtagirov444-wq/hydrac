"""Durable *synthetic* notification policy in the existing Store transaction.

The trusted test harness supplies a monotonic fixture clock, endpoint-specific
HMAC key, and subscription/fallback consent. No external authority, clock,
secret storage, OAuth, registration endpoint, transport, wakeup, or SLA is
implemented. Event registration pins a synthetic timing origin before the
first claim; it is NOT evidence of the original Store publication time.

Service-mode subscriptions use the existing service assignment/grant tables.
Bare fixture mode is explicit and permitted only in a database without either
service table. All notification reservations and dedupe are metadata on the
same authoritative file. No notification changes task execution state.
"""
import hashlib
import re

from .events import (Binding, Pointer, delivery_outcome, encode_pointer,
                     fallback_decision, verify_event)
from .store import Store
from .security import _integer as _safe_integer


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}", re.ASCII)
_CLOCK_MAX = 999_999_999_999
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS fixture_subscriptions (
        recipient TEXT NOT NULL, project TEXT NOT NULL, queue TEXT NOT NULL,
        subscription_epoch INTEGER NOT NULL, grant_epoch INTEGER NOT NULL,
        started_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
        revoked INTEGER NOT NULL CHECK(revoked IN(0,1)),
        PRIMARY KEY(recipient,project,queue))""",
    """CREATE TABLE IF NOT EXISTS fixture_event_binding (
        task_id TEXT PRIMARY KEY NOT NULL REFERENCES tasks(task_id),
        original_event TEXT UNIQUE NOT NULL REFERENCES outbox(event_id),
        project TEXT NOT NULL, queue TEXT NOT NULL, subscription_epoch INTEGER NOT NULL,
        grant_epoch INTEGER NOT NULL, registered_at INTEGER NOT NULL,
        fallback_approved INTEGER NOT NULL CHECK(fallback_approved IN(0,1)))""",
    """CREATE TABLE IF NOT EXISTS fixture_event_seen (
        recipient TEXT NOT NULL, event_id TEXT NOT NULL,
        task_id TEXT UNIQUE NOT NULL REFERENCES fixture_event_binding(task_id),
        PRIMARY KEY(recipient,event_id))""",
    """CREATE TABLE IF NOT EXISTS fixture_primary_attempt (
        task_id TEXT NOT NULL REFERENCES fixture_event_binding(task_id),
        ordinal INTEGER NOT NULL CHECK(ordinal BETWEEN 1 AND 3),
        reserved_at INTEGER NOT NULL, status INTEGER, outcome TEXT, outcome_at INTEGER,
        PRIMARY KEY(task_id,ordinal))""",
    """CREATE TABLE IF NOT EXISTS fixture_fallback_attempt (
        task_id TEXT PRIMARY KEY NOT NULL REFERENCES fixture_event_binding(task_id),
        reserved_at INTEGER NOT NULL, status INTEGER, receipt_at INTEGER,
        accepted INTEGER CHECK(accepted IN (0,1)))""",
)


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _identifier(value):
    _require(type(value) is str and _ID.fullmatch(value) is not None, "invalid identifier")
    return value


def _time(value):
    _require(type(value) is int and 0 <= value <= _CLOCK_MAX, "invalid fixture clock")
    return value


def _service_tables(db):
    rows = db.execute("""SELECT name FROM sqlite_master WHERE type='table'
                         AND name IN('service_grants','service_assignments')""")
    return {row[0] for row in rows}


def _scope_args(project, queue):
    if project is None and queue is None:
        return "", ""
    return _identifier(project), _identifier(queue)


class Outbox:
    """One Store, no independent authoritative storage or task mutations."""

    def __init__(self, store, *, allow_bare_fixture=False):
        _require(type(store) is Store and type(allow_bare_fixture) is bool,
                 "invalid fixture configuration")
        self._store = store
        self._bare = allow_bare_fixture
        with store._tx() as db:
            for stmt in _SCHEMA:
                db.execute(stmt)

    def _grant_epoch(self, db, recipient, project, queue):
        names = _service_tables(db)
        if not names:
            _require(self._bare and (project, queue) == ("", ""),
                     "service grant required")
            return 0
        _require(names == {"service_grants", "service_assignments"} and project and queue,
                 "incomplete service scope")
        from .service import current_grant
        grant = current_grant(db, recipient, project, queue)
        _require(grant is not None and grant.role == "worker" and grant.revoked is False
                 and _safe_integer(grant.epoch, 1),
                 "inactive recipient grant")
        return grant.epoch

    def _task(self, db, task_id):
        """Read the real fixture assignment; never accept task fields from caller."""
        row = db.execute("""SELECT t.task_id,t.state,t.epoch,t.revision,
                            a.approval_id,a.recipient,a.digest,o.event_id
                            FROM tasks t JOIN approvals a ON a.task_id=t.task_id
                            JOIN outbox o ON o.task_id=t.task_id WHERE t.task_id=?""",
                         (_identifier(task_id),)).fetchone()
        _require(row is not None and row["state"] == "QUEUED"
                 and row["epoch"] == 0 and row["revision"] == 1,
                 "original assignment is not pending")
        names = _service_tables(db)
        if not names:
            project, queue = "", ""
        else:
            _require(names == {"service_grants", "service_assignments"},
                     "incomplete service scope")
            # Bind notification to the same immutable assignment/approval in the
            # service ledger, not to an arbitrary user-supplied recipient.
            assignment = db.execute("""SELECT project,queue,worker,approval_id,digest
                         FROM service_assignments WHERE task=?""", (task_id,)).fetchone()
            _require(assignment is not None
                     and assignment["worker"] == row["recipient"]
                     and assignment["approval_id"] == row["approval_id"]
                     and assignment["digest"] == row["digest"],
                     "service assignment mismatch")
            project, queue = assignment["project"], assignment["queue"]
        grant_epoch = self._grant_epoch(db, row["recipient"], project, queue)
        self._store._must_be_open(db)
        return row, project, queue, grant_epoch

    @staticmethod
    def _sub(db, recipient, project, queue):
        return db.execute("""SELECT * FROM fixture_subscriptions
                WHERE recipient=? AND project=? AND queue=?""",
                (recipient, project, queue)).fetchone()

    @staticmethod
    def _event(db, task_id):
        return db.execute("SELECT * FROM fixture_event_binding WHERE task_id=?",
                          (task_id,)).fetchone()

    @staticmethod
    def _live_sub(sub, grant_epoch, now):
        _require(sub is not None and sub["revoked"] == 0
                 and sub["grant_epoch"] == grant_epoch
                 and sub["started_at"] <= now < sub["expires_at"],
                 "inactive fixture subscription")

    def register_fixture_subscription(self, recipient, expires_at, *, now,
                                      project=None, queue=None):
        """Harness only: create or renew an exact synthetic scoped subscription."""
        recipient = _identifier(recipient)
        project, queue = _scope_args(project, queue)
        now, expires_at = _time(now), _time(expires_at)
        _require(now < expires_at, "invalid fixture expiry")
        with self._store._tx() as db:
            self._store._must_be_open(db)
            grant_epoch = self._grant_epoch(db, recipient, project, queue)
            old = self._sub(db, recipient, project, queue)
            if old is not None:
                _require(old["started_at"] <= now, "fixture clock rewound")
                live = (old["revoked"] == 0 and now < old["expires_at"]
                        and old["grant_epoch"] == grant_epoch)
                epoch = old["subscription_epoch"] if live else old["subscription_epoch"] + 1
                started_at = old["started_at"] if live else now
                db.execute("""UPDATE fixture_subscriptions SET subscription_epoch=?,
                           grant_epoch=?,started_at=?,expires_at=?,revoked=0
                           WHERE recipient=? AND project=? AND queue=?""",
                           (epoch,grant_epoch,started_at,expires_at,recipient,project,queue))
            else:
                epoch = 1
                db.execute("INSERT INTO fixture_subscriptions VALUES(?,?,?,?,?,?,?,0)",
                           (recipient,project,queue,epoch,grant_epoch,now,expires_at))
            return epoch

    def revoke_fixture_subscription(self, recipient, *, project=None, queue=None):
        """Harness only; idempotently discontinue this subscription epoch."""
        recipient = _identifier(recipient)
        project, queue = _scope_args(project, queue)
        with self._store._tx() as db:
            old = self._sub(db, recipient, project, queue)
            _require(old is not None, "unknown fixture subscription")
            epoch = old["subscription_epoch"]
            if old["revoked"] == 0:
                epoch += 1
                db.execute("""UPDATE fixture_subscriptions SET revoked=1,subscription_epoch=?
                              WHERE recipient=? AND project=? AND queue=?""",
                           (epoch,recipient,project,queue))
            return epoch

    @staticmethod
    def _pointer(task):
        # The source Store event ID may be >96 characters. Preserve identity
        # through a stable domain-separated bounded opaque event ID.
        event = hashlib.sha256(b"relay-fixture-event-v1\0" +
                               task["event_id"].encode("ascii")).hexdigest()
        return Pointer(task["task_id"], 1, task["digest"], "evt:" + event)

    def _binding_in(self, db, task_id, now):
        task, project, queue, grant_epoch = self._task(db, task_id)
        event = self._event(db, task_id)
        sub = self._sub(db, task["recipient"], project, queue)
        self._live_sub(sub, grant_epoch, now)
        _require(event is not None and event["project"] == project and event["queue"] == queue
                 and event["grant_epoch"] == grant_epoch
                 and event["original_event"] == task["event_id"]
                 and event["subscription_epoch"] == sub["subscription_epoch"]
                 and sub["started_at"] <= event["registered_at"] <= now,
                 "event binding absent or stale")
        pointer = self._pointer(task)
        encode_pointer(pointer)  # fail closed before any reservation
        return Binding(pointer, task["recipient"], event["registered_at"], sub["expires_at"])

    def register_fixture_event(self, task_id, *, now, fallback_approved=False):
        """Bind existing original queued event to synthetic timing and consent.

        The timestamp is fixture registration time, not measured creation time.
        No historical/requeued task can acquire a new timing origin.
        """
        _time(now)
        _require(type(fallback_approved) is bool, "invalid fixture approval")
        with self._store._tx() as db:
            task, project, queue, grant_epoch = self._task(db, task_id)
            sub = self._sub(db, task["recipient"], project, queue)
            self._live_sub(sub, grant_epoch, now)
            old = self._event(db, task_id)
            if old is not None:
                _require(old["registered_at"] == now
                         and old["fallback_approved"] == int(fallback_approved),
                         "immutable event registration")
            else:
                db.execute("INSERT INTO fixture_event_binding VALUES(?,?,?,?,?,?,?,?)",
                           (task_id,task["event_id"],project,queue,sub["subscription_epoch"],
                            grant_epoch,now,int(fallback_approved)))
            return self._binding_in(db, task_id, now)

    def binding(self, task_id, *, now):
        """Read inert fresh projection; stale projection is not a reservation."""
        _time(now)
        with self._store._tx(write=False) as db:
            return self._binding_in(db, task_id, now)

    def verify(self, task_id, raw, headers, key, *, now):
        """Authenticate exact pointer and record receipt atomically; not ACK."""
        _time(now)
        with self._store._tx() as db:
            binding = self._binding_in(db, task_id, now)
            def reserve(eid):
                return db.execute("INSERT OR IGNORE INTO fixture_event_seen VALUES(?,?,?)",
                                  (binding.recipient,eid,task_id)).rowcount == 1
            return verify_event(binding, raw, headers, key, now=now, reserve_seen=reserve)

    def reserve_primary(self, task_id, *, now):
        """Persist the next bounded attempt before any hypothetical send."""
        _time(now)
        with self._store._tx() as db:
            binding = self._binding_in(db, task_id, now)
            _require(db.execute("SELECT 1 FROM fixture_fallback_attempt WHERE task_id=?",
                                (task_id,)).fetchone() is None, "fallback already reserved")
            last = db.execute("""SELECT ordinal,outcome,outcome_at FROM fixture_primary_attempt
                                 WHERE task_id=? ORDER BY ordinal DESC LIMIT 1""",
                              (task_id,)).fetchone()
            ordinal = 1
            if last is not None:
                _require(last["outcome"] == "retry_same_event" and last["ordinal"] < 3
                         and now >= last["outcome_at"], "primary attempt not retryable")
                ordinal = last["ordinal"] + 1
            db.execute("""INSERT INTO fixture_primary_attempt(task_id,ordinal,reserved_at)
                          VALUES(?,?,?)""", (task_id,ordinal,now))
            return binding, ordinal

    def record_primary_outcome(self, task_id, attempt, status, *, now):
        """Immutable transport metadata. Only explicit timeout permits a retry."""
        _time(now)
        outcome = delivery_outcome(status, attempt)
        with self._store._tx() as db:
            self._binding_in(db, task_id, now)
            row = db.execute("""SELECT reserved_at,status,outcome FROM fixture_primary_attempt
                                WHERE task_id=? AND ordinal=?""", (task_id,attempt)).fetchone()
            _require(row is not None and now >= row["reserved_at"], "unreserved primary")
            if row["outcome"] is not None:
                _require(row["status"] == status and row["outcome"] == outcome,
                         "immutable primary outcome")
                return outcome
            db.execute("""UPDATE fixture_primary_attempt SET status=?,outcome=?,outcome_at=?
                          WHERE task_id=? AND ordinal=?""",
                       (status,outcome,now,task_id,attempt))
            return outcome

    def reserve_fallback(self, task_id, *, now, approved):
        """Same event and recipient only; no new task, claim, or arm."""
        _time(now)
        with self._store._tx() as db:
            binding = self._binding_in(db, task_id, now)
            event = self._event(db, task_id)
            terminal = db.execute("""SELECT 1 FROM fixture_primary_attempt WHERE task_id=?
                                     AND status IN(410,413)""", (task_id,)).fetchone()
            _require(terminal is None, "terminal transport refusal")
            already = db.execute("SELECT 1 FROM fixture_fallback_attempt WHERE task_id=?",
                                 (task_id,)).fetchone() is not None
            decision = fallback_decision(binding,binding.pointer,binding.recipient,now=now,
                ledger_pending=True,approved=approved is True and event["fallback_approved"] == 1,
                previously_sent=already)
            _require(decision == "notify_same_event", "fallback not authorized")
            db.execute("INSERT INTO fixture_fallback_attempt(task_id,reserved_at) VALUES(?,?)",
                       (task_id,now))
            return binding

    def record_fallback_receipt(self, task_id, *, now, status):
        """Record synthetic timely HTTP receipt, never execution or claim ACK."""
        _time(now)
        outcome = delivery_outcome(status, 1)
        with self._store._tx() as db:
            binding = self._binding_in(db, task_id, now)
            row = db.execute("SELECT * FROM fixture_fallback_attempt WHERE task_id=?",
                             (task_id,)).fetchone()
            _require(row is not None and now >= row["reserved_at"], "unreserved fallback")
            if row["receipt_at"] is not None:
                _require(row["status"] == status, "immutable fallback receipt")
                return bool(row["accepted"])
            accepted = outcome == "http_received" and now <= binding.created_at + 300
            db.execute("""UPDATE fixture_fallback_attempt SET status=?,receipt_at=?,accepted=?
                          WHERE task_id=?""", (status,now,int(accepted),task_id))
            return accepted
