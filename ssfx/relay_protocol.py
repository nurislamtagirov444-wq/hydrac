"""Local, durable journal for the ssfx/1 reducer used by the SSFX/2 prototype.

This module does NOT authenticate GitHub, Dot or a provider. The caller must pass
a previously authenticated principal, not the identity asserted by a JSON author.
An accepted start is a worker report; it is not proof of a provider model, task or
runtime. Incoming transport metadata uses an isolated table with no execution path.
Trusted local filesystem only. Portable preflight checks an ordinary private file
and non-writable immediate parent on POSIX. Windows ACLs and ancestor/race
protection remain the host's responsibility. See Ledger for report-only semantics.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from types import MappingProxyType
from contextlib import contextmanager, closing

from .coordination import InvalidEvent, Ledger, SHA, TASK, parse_event

LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}\Z")
DELIVERY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
MAX_UNVERIFIED = 10000
MAX_ACCEPTED = 10000


def _check(ok, msg):
    if not ok:
        raise InvalidEvent(msg)


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


class RelayStore:
    """append and record_untrusted return True for new, False for exact duplicate."""

    def __init__(self, path, roster, repository):
        if not isinstance(path, (str, os.PathLike)) or not path or str(path) == ":memory:":
            raise ValueError("use a local SQLite file")
        _check(isinstance(roster, dict) and 1 <= len(roster) <= 256, "invalid roster")
        _check(all(isinstance(k, str) and 1 <= len(k) <= 256 for k in roster), "invalid source")
        _check(isinstance(repository, str) and all(type(v) in (tuple, list) and len(v) == 3
               and all(type(field) is str for field in v) for v in roster.values()), "invalid configuration")
        self._roster = MappingProxyType({k: tuple(v) for k, v in roster.items()})
        self._repository = repository
        self._ledger()  # validate all roles and repository before creating a DB
        self._manifest = hashlib.sha256(_json([repository, dict(self.roster)]).encode("utf-8")).hexdigest()
        # Do not resolve a final symlink into an existing trusted journal.
        self.path = Path(os.path.abspath(os.path.expanduser(str(path))))
        _check(not self.path.is_symlink() and not self.path.parent.is_symlink(), "unsafe relay path")
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        if os.name == "posix":
            _check(not (self.path.parent.stat().st_mode & 0o022), "private relay directory required")
        try:
            if self.path.exists():
                _check(stat.S_ISREG(self.path.lstat().st_mode), "ordinary relay file required")
            fd = os.open(self.path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
        except OSError as err:
            raise InvalidEvent("unsafe relay file") from err
        try:
            mode = os.fstat(fd).st_mode
            _check(stat.S_ISREG(mode) and not self.path.is_symlink(), "ordinary relay file required")
            if os.name == "posix":
                _check(not (mode & 0o077), "private relay file required")
        finally:
            os.close(fd)
        with closing(self._connect()) as db:
            if db.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() != "wal":
                raise ValueError("local WAL-capable storage required")
        with self._tx(write=True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS ssfx_relay_config (id INTEGER PRIMARY KEY CHECK(id=1), manifest TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS ssfx_relay_events (
                seq INTEGER PRIMARY KEY, event_id TEXT NOT NULL UNIQUE,
                source TEXT NOT NULL, payload TEXT NOT NULL, checked_ci TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS ssfx_relay_unverified (
                source TEXT NOT NULL, delivery TEXT NOT NULL, digest TEXT NOT NULL,
                PRIMARY KEY(source, delivery))""")
            db.execute("INSERT OR IGNORE INTO ssfx_relay_config(id,manifest) VALUES(1,?)", (self._manifest,))
            self._check_manifest(db)

    @property
    def roster(self):
        """Immutable copy; mutating an existing journal’s local identity map is not supported."""
        return self._roster

    @property
    def repository(self):
        return self._repository

    def _ledger(self):
        return Ledger(self.roster, self.repository, max_events=MAX_ACCEPTED)

    def _connect(self):
        db = sqlite3.connect(str(self.path), timeout=30, isolation_level=None)
        db.execute("PRAGMA synchronous=FULL")
        return db

    @contextmanager
    def _tx(self, write=False):
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def _check_manifest(self, db):
        row = db.execute("SELECT manifest FROM ssfx_relay_config WHERE id=1").fetchone()
        _check(row == (self._manifest,), "journal bound to a different roster/repository")

    def _replay(self, db):
        self._check_manifest(db)
        ledger = self._ledger()
        rows = db.execute("SELECT event_id,source,payload,checked_ci FROM ssfx_relay_events ORDER BY seq")
        for eid, source, payload, receipts in rows:
            e = parse_event(payload)
            _check(isinstance(e, dict) and e.get("event_id") == eid, "journal event ID mismatch")
            # Existing durable unbound rejection reports remain replayable; no new
            # public append can create them. Legacy state is still report-only.
            _check(ledger._apply(source, e, checked_ci=tuple(map(tuple, json.loads(receipts))),
                                 replay_legacy=True), "invalid duplicate in durable journal")
        return ledger

    @staticmethod
    def _receipts(ledger, event, checked_ci):
        # Grant is supplied by a separate verifier adapter. Do not retain any
        # unrelated receipts, secrets or URLs. The adapter verifies the recorded
        # candidate_pr and actual changed paths; legacy four-tuples bind task/base/
        # head/run but don't independently encode PR identity. A source's self-
        # asserted check is NOT eligible just because it has the right shape.
        _check(isinstance(checked_ci, (list, tuple, set, frozenset)) and len(checked_ci) <= 32,
               "invalid checked_ci receipts")
        if not isinstance(event, dict) or event.get("kind") != "verify":
            return ()
        task = event.get("task")
        if not isinstance(task, str):
            return ()
        t = ledger.tasks.get(task, {})
        out = set()
        for rec in checked_ci:
            _check(isinstance(rec, (tuple, list)) and len(rec) == 4, "bad CI receipt")
            taskid, base, candidate, url = rec
            _check(all(type(v) is str for v in rec) and TASK.fullmatch(taskid) and
                   SHA.fullmatch(base) and SHA.fullmatch(candidate) and len(url) <= 300 and
                   ledger.ref.fullmatch(url) and "/actions/runs/" in url, "bad CI receipt")
            if (taskid == task and base == event.get("base_sha") and candidate == t.get("candidate_sha")
                    and isinstance(event.get("evidence"), list) and url in event["evidence"]):
                out.add((taskid, base, candidate, url))
        return sorted(out)

    def append(self, trusted_source, raw_json, checked_ci=()):
        """Atomic reducer validation and commit. Source is out-of-band authority."""
        _check(isinstance(trusted_source, str) and trusted_source in self.roster, "untrusted source")
        event = parse_event(raw_json)
        with self._tx(write=True) as db:
            ledger = self._replay(db)
            receipts = self._receipts(ledger, event, checked_ci)
            if not ledger.apply(trusted_source, event, checked_ci=receipts):
                return False
            db.execute("INSERT INTO ssfx_relay_events(event_id,source,payload,checked_ci) VALUES(?,?,?,?)",
                       (event["event_id"], trusted_source, _json(event), _json(receipts)))
            return True

    def record_untrusted(self, delivery_id, payload_digest, source_label):
        """Transport-only receipt. Source is a caller-supplied opaque nonpersonal label;
        addresses/URLs are rejected. No raw body or execution claims."""

        _check(isinstance(delivery_id, str) and DELIVERY.fullmatch(delivery_id), "invalid delivery_id")
        _check(isinstance(payload_digest, str) and DIGEST.fullmatch(payload_digest), "invalid payload digest")
        _check(isinstance(source_label, str) and LABEL.fullmatch(source_label), "invalid source label")
        with self._tx(write=True) as db:
            self._check_manifest(db)
            prior = db.execute("SELECT digest FROM ssfx_relay_unverified WHERE source=? AND delivery=?",
                               (source_label, delivery_id)).fetchone()
            if prior is not None:
                _check(prior == (payload_digest,), "delivery ID collision")
                return False
            n = db.execute("SELECT count(*) FROM ssfx_relay_unverified").fetchone()[0]
            _check(n < MAX_UNVERIFIED, "transport receipt capacity")
            db.execute("INSERT INTO ssfx_relay_unverified(source,delivery,digest) VALUES(?,?,?)",
                       (source_label, delivery_id, payload_digest))
            return True

    def snapshot(self):
        """Redacted, consistent snapshot, never returns task bodies or identities."""
        with self._tx() as db:
            ledger = self._replay(db)
            return {**ledger.summary(), "unverified_deliveries":
                    db.execute("SELECT count(*) FROM ssfx_relay_unverified").fetchone()[0],
                    "runtime_verified_workers": 0, "runtime_verified_tasks": 0,
                    "runtime_verification": "not_connected"}
