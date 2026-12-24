"""Trusted, local, synthetic SQLite relay. All real routes are unsupported.

This is NOT an API, authorization service, account connector or dispatcher.
Only a test harness may preload fictional grants and attest fixture facts. A
recipient is one synthetic capacity unit. Its label does not prove identity.
There is one authoritative local file, not a distributed lock: copying/rewinding
it, writing to it externally or running against multiple copies is unsupported.
"""

from contextlib import closing, contextmanager
from pathlib import Path
import re
import sqlite3


class RelayError(ValueError):
    """Fixture contract violation; no successful state transition."""


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}", re.ASCII)
_SHA = re.compile(r"[0-9a-f]{64}", re.ASCII)
_SPENT = frozenset(("UNKNOWN", "RELEASED", "CONFLICT"))
_HELD = frozenset(("CLAIMED", "UNKNOWN", "CONFLICT"))
_FACTS = frozenset(("C", "E", "N", "L", "X"))
_APP = 0x52564E31  # RVN1: isolate fixture tables from legacy relay databases.

_SCHEMA = (
    "CREATE TABLE control (singleton INTEGER PRIMARY KEY CHECK(singleton=1), "
    "paused INTEGER NOT NULL CHECK(paused IN (0,1)))",
    "INSERT INTO control VALUES(1,0)",
    """CREATE TABLE approvals (
        approval_id TEXT PRIMARY KEY NOT NULL, task_id TEXT NOT NULL UNIQUE,
        recipient TEXT NOT NULL, digest TEXT NOT NULL UNIQUE)""",
    "CREATE INDEX by_recipient ON approvals(recipient,task_id)",
    """CREATE TABLE tasks (
        task_id TEXT PRIMARY KEY NOT NULL REFERENCES approvals(task_id),
        state TEXT NOT NULL CHECK(state IN
        ('QUEUED','CLAIMED','UNKNOWN','RELEASED','CONFLICT')),
        epoch INTEGER NOT NULL CHECK(epoch>=0),
        revision INTEGER NOT NULL CHECK(revision>0))""",
    """CREATE TABLE outbox (
        event_id TEXT PRIMARY KEY NOT NULL, task_id TEXT UNIQUE NOT NULL
        REFERENCES tasks(task_id))""",
    """CREATE TABLE facts (
        task_id TEXT NOT NULL REFERENCES tasks(task_id),
        fact TEXT NOT NULL CHECK(fact IN ('C','E','N','L','X')),
        evidence_sha256 TEXT NOT NULL, PRIMARY KEY(task_id,fact))""",
)


def _require(ok, reason):
    if not ok:
        raise RelayError(reason)


def _id(value):
    _require(type(value) is str and _ID.fullmatch(value), "invalid fixture identifier")
    return value


def _sha(value):
    _require(type(value) is str and _SHA.fullmatch(value), "invalid lowercase SHA-256")
    return value


def _binding(approval_id, task_id, recipient, digest):
    return (_id(approval_id), _id(task_id), _id(recipient), _sha(digest))


def _epoch(value):
    _require(type(value) is int and 0 < value < 2**63, "invalid fixture epoch")


class Store:
    """One local file per isolated synthetic project; all mutators serialize.

    The *_in primitives are internal building blocks for an already open
    Store._tx. They neither begin nor commit independently. Only a trusted
    fixture service can invoke them, and all errors must leave the outer
    transaction so it rolls back. They do not authenticate their caller.
    """

    def __init__(self, path):
        if str(path) in ("", ":memory:"):
            raise RelayError("a local fixture database file is required")
        self._uri = Path(path).absolute().as_uri()
        with closing(self._connect(create=True)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            app = db.execute("PRAGMA application_id").fetchone()[0]
            if app == 0:
                _require(db.execute("PRAGMA user_version").fetchone()[0] == 0,
                         "not an unversioned fixture database")
                _require(not db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone(),
                         "not an empty fixture database")
                for statement in _SCHEMA:
                    db.execute(statement)
                db.execute(f"PRAGMA application_id = {_APP}")
                db.execute("PRAGMA user_version = 1")
            else:
                self._check_file(db)

    def _connect(self, create=False):
        db = sqlite3.connect(self._uri + ("?mode=rwc" if create else "?mode=rw"),
                             uri=True, isolation_level=None, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA synchronous = FULL")
        return db

    @staticmethod
    def _check_file(db):
        app = db.execute("PRAGMA application_id").fetchone()[0]
        version = db.execute("PRAGMA user_version").fetchone()[0]
        _require(app == _APP and version == 1, "unsupported fixture database")

    @contextmanager
    def _tx(self, write=True):
        # No successful receipt escapes this block until COMMIT succeeds.
        # Missing file on an existing handle must NOT silently create a ledger.
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            self._check_file(db)
            yield db

    @staticmethod
    def _approved(db, approval_id):
        row = db.execute(
            "SELECT approval_id,task_id,recipient,digest FROM approvals WHERE approval_id=?",
            (approval_id,)).fetchone()
        return tuple(row) if row is not None else None

    @staticmethod
    def _view(db, task_id):
        row = db.execute("""
            SELECT a.approval_id,a.task_id,a.recipient,a.digest,t.state,t.epoch,t.revision
            FROM tasks t JOIN approvals a ON a.task_id=t.task_id WHERE t.task_id=?
            """, (task_id,)).fetchone()
        _require(row is not None, "unknown fixture task")
        result = dict(row)
        result["spent"] = row["state"] in _SPENT
        result["held"] = row["state"] in _HELD
        result["facts"] = dict(db.execute(
            "SELECT fact,evidence_sha256 FROM facts WHERE task_id=? ORDER BY fact", (task_id,)))
        return result

    @staticmethod
    def _must_be_open(db):
        row = db.execute("SELECT paused FROM control WHERE singleton=1").fetchone()
        _require(row is not None and row[0] == 0, "fixture admission paused")

    @staticmethod
    def _must_have_free_slot(db, recipient, except_task):
        hit = db.execute("""
            SELECT 1 FROM approvals a JOIN tasks t ON t.task_id=a.task_id
            WHERE a.recipient=? AND t.task_id<>?
              AND t.state IN ('CLAIMED','UNKNOWN','CONFLICT') LIMIT 1
            """, (recipient, except_task)).fetchone()
        _require(hit is None, "fixture slot held or quarantined")

    def seed_fixture_approval(self, approval_id, task_id, recipient, digest):
        """Harness setup ONLY. Does not confer, solicit or prove real consent.

        The trusted fixture supplies a canonical digest of a *logical action*,
        not of its submission/request ID. Uniqueness is permanent even after
        release; byte equality does not detect semantically equivalent actions.
        """
        with self._tx() as db:
            return self._seed_in(db, approval_id, task_id, recipient, digest)

    def _seed_in(self, db, approval_id, task_id, recipient, digest):
        """Internal fixture unit of work. Caller owns transaction and rollback."""
        _require(db.in_transaction, "active fixture transaction required")
        binding = _binding(approval_id, task_id, recipient, digest)
        old = self._approved(db, approval_id)
        if old is not None:
            _require(old == binding, "immutable fixture grant")
            return
        exists = db.execute(
            "SELECT 1 FROM approvals WHERE task_id=? OR digest=? LIMIT 1",
            (task_id, digest)).fetchone()
        _require(exists is None, "fixture task or action already bound")
        db.execute("INSERT INTO approvals VALUES(?,?,?,?)", binding)

    def submit(self, approval_id, task_id, recipient, digest):
        """Consume a matching seeded fixture grant; atomically append one pointer.

        The task row is the durable one-to-one consumption record. Replays
        return its current view, never recreate the outbox row or spend again.
        """
        with self._tx() as db:
            return self._submit_in(db, approval_id, task_id, recipient, digest)

    def _submit_in(self, db, approval_id, task_id, recipient, digest):
        """Internal fixture unit of work. Caller owns transaction and rollback."""
        _require(db.in_transaction, "active fixture transaction required")
        binding = _binding(approval_id, task_id, recipient, digest)
        _require(self._approved(db, approval_id) == binding, "fixture grant mismatch")
        if db.execute("SELECT 1 FROM tasks WHERE task_id=?", (task_id,)).fetchone() is None:
            self._must_be_open(db)
            db.execute("INSERT INTO tasks VALUES(?,'QUEUED',0,1)", (task_id,))
            db.execute("INSERT INTO outbox VALUES(?,?)", ("assigned:" + task_id, task_id))
        return self._view(db, task_id)

    def snapshot(self, task_id):
        _id(task_id)
        with self._tx(write=False) as db:
            return self._view(db, task_id)

    def set_paused(self, paused):
        """Pause also invalidates ALL unarmed claims. Resume never revives them."""
        _require(type(paused) is bool, "pause must be boolean")
        with self._tx() as db:
            db.execute("UPDATE control SET paused=? WHERE singleton=1", (int(paused),))
            if paused:
                db.execute("""
                    UPDATE tasks SET state='QUEUED', revision=revision+1
                    WHERE state='CLAIMED'
                    """)

    def claim(self, task_id, recipient):
        with self._tx() as db:
            return self._claim_in(db, task_id, recipient)

    def _claim_in(self, db, task_id, recipient):
        """Internal fixture unit of work. Caller owns transaction and rollback."""
        _require(db.in_transaction, "active fixture transaction required")
        _id(task_id)
        _id(recipient)
        self._must_be_open(db)
        v = self._view(db, task_id)
        _require(v["recipient"] == recipient and v["state"] == "QUEUED",
                 "fixture task not claimable by this slot")
        self._must_have_free_slot(db, recipient, task_id)
        db.execute("""
            UPDATE tasks SET state='CLAIMED', epoch=epoch+1, revision=revision+1
            WHERE task_id=?
            """, (task_id,))
        return self._view(db, task_id)

    def close_claim(self, task_id, epoch):
        """Explicit pre-arm closure only. No elapsed time is proof of nonexecution."""
        with self._tx() as db:
            return self._close_claim_in(db, task_id, epoch)

    def _close_claim_in(self, db, task_id, epoch):
        """Internal fixture unit of work. Caller owns transaction and rollback."""
        _require(db.in_transaction, "active fixture transaction required")
        _id(task_id)
        _epoch(epoch)
        v = self._view(db, task_id)
        _require(v["state"] == "CLAIMED" and v["epoch"] == epoch,
                 "cannot close spent, absent or stale fixture claim")
        db.execute("UPDATE tasks SET state='QUEUED',revision=revision+1 WHERE task_id=?",
                   (task_id,))
        return self._view(db, task_id)

    def arm(self, task_id, epoch):
        """Return True to one committed local winner, False on spent-epoch replay.

        This records UNKNOWN *before* any hypothetical effect. It never issues
        commands. True is not a transferable ticket, receiver-side fencing,
        proof of start, or authority to contact any real system.
        """
        with self._tx() as db:
            return self._arm_in(db, task_id, epoch)

    def _arm_in(self, db, task_id, epoch):
        """Internal fixture unit of work. Caller owns transaction and rollback."""
        _require(db.in_transaction, "active fixture transaction required")
        _id(task_id)
        _epoch(epoch)
        v = self._view(db, task_id)
        _require(v["epoch"] == epoch, "stale fixture epoch")
        if v["spent"]:
            return False
        self._must_be_open(db)
        _require(v["state"] == "CLAIMED", "no active fixture claim")
        self._must_have_free_slot(db, v["recipient"], task_id)
        db.execute("UPDATE tasks SET state='UNKNOWN',revision=revision+1 WHERE task_id=?",
                   (task_id,))
        return True

    def record_fact(self, task_id, fact, evidence_sha256):
        """Accept an immutable trusted fixture assertion, NOT verified remote evidence.

        C=completed; E=entire group ceased; N=not executed; L=no late start;
        X=conflict. A late contradiction quarantines the recipient even if a
        second job is already claimed. It cannot undo an earlier simulated arm.
        """
        with self._tx() as db:
            return self._fact_in(db, task_id, fact, evidence_sha256)

    def _fact_in(self, db, task_id, fact, evidence_sha256):
        """Internal fixture unit of work. Caller owns transaction and rollback."""
        _require(db.in_transaction, "active fixture transaction required")
        _id(task_id)
        _require(type(fact) is str and fact in _FACTS, "unsupported fixture fact")
        _sha(evidence_sha256)
        v = self._view(db, task_id)
        _require(v["spent"], "cannot report fixture evidence before arm")
        seen = v["facts"]
        if fact in seen:
            _require(seen[fact] == evidence_sha256, "immutable fixture evidence")
            return v
        db.execute("INSERT INTO facts VALUES(?,?,?)", (task_id, fact, evidence_sha256))
        labels = set(seen) | {fact}
        if "X" in labels or {"C", "N"} <= labels:
            state = "CONFLICT"
        elif {"C", "E"} <= labels or {"N", "L"} <= labels:
            state = "RELEASED"
        else:
            state = "UNKNOWN"
        db.execute("UPDATE tasks SET state=?,revision=revision+1 WHERE task_id=?",
                   (state, task_id))
        return self._view(db, task_id)
