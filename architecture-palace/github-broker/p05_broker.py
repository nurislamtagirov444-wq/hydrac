"""P05. Offline fixtures only. No shell, network, credentials, or live PR adapter."""
from __future__ import annotations

import difflib
import json
import re
import sqlite3
import time
from dataclasses import astuple, dataclass
from enum import Enum
from types import MappingProxyType

MAX_WALL_TIME = 2**53 - 1  # exactly representable in SQLite REAL


class Denied(ValueError):
    """Invalid or unauthorized request; never reinterpret as permission."""


def match(value: object, pattern: str) -> bool:
    return type(value) is str and re.fullmatch(pattern, value, re.ASCII) is not None


def branch(name: str) -> bool:
    parts = name.split("/") if type(name) is str else []
    return (0 < len(parts) <= 8 and len(name) <= 120
            and not name.startswith("refs/") and ".." not in name
            and all(match(p, r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,62}")
                    and not p.endswith((".", ".lock")) for p in parts))


@dataclass(frozen=True)
class Pins:
    repo: str
    head_ref: str
    head_sha: str
    base_ref: str
    base_sha: str

    def __post_init__(self):
        if not (match(self.repo, r"[a-z0-9][a-z0-9-]{0,38}/[a-z0-9][a-z0-9._-]{0,99}")
                and branch(self.head_ref) and branch(self.base_ref)
                and self.head_ref != self.base_ref
                and all(match(v, r"[0-9a-f]{40}") and v != "0"*40
                        for v in (self.head_sha, self.base_sha))
                and self.head_sha != self.base_sha):
            raise Denied("invalid pins; same-repo fixture branches and full distinct SHAs required")


def path_ok(path: str) -> bool:
    if type(path) is not str or len(path) > 160:
        return False
    return all(match(p, r"[A-Za-z0-9_][A-Za-z0-9._-]{0,62}")
               for p in path.split("/"))


class TestState(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    PENDING = "PENDING"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class TestReport:
    repo: str
    head_sha: str
    suite: str
    state: TestState


@dataclass(frozen=True)
class Status:
    pins: Pins
    changed_paths: tuple[str, ...]
    tests: TestState
    evidence: str = "offline-fixture"


@dataclass(frozen=True)
class Grant:
    """Trusted fixture configuration, not a field accepted from draft callers."""
    pins: Pins
    expires_at: int


@dataclass(frozen=True)
class Draft:
    number: int
    pins: Pins
    is_draft: bool


@dataclass(frozen=True)
class Outcome:
    state: str
    number: int | None = None
    evidence: str = "offline-fixture"


class FixtureRepo:
    """Two bounded text trees and simulated provider, with no external I/O."""
    def __init__(self, pins, head, base, test=None):
        self.pins = pins
        self.refs = {pins.head_ref: pins.head_sha, pins.base_ref: pins.base_sha}
        self.trees = {}
        for sha, files in ((pins.head_sha, head), (pins.base_sha, base)):
            if (type(files) is not dict or len(files) > 128
                    or any(not path_ok(k) or type(v) is not str or len(v) > 32768
                           for k, v in files.items())):
                raise Denied("only bounded, relative text fixture trees allowed")
            self.trees[sha] = MappingProxyType(dict(files))
        self.test = test
        self.rows = []
        self.calls = 0

    def require(self, pins: Pins) -> None:
        if (type(pins) is not Pins or pins != self.pins
                or self.refs.get(pins.head_ref) != pins.head_sha
                or self.refs.get(pins.base_ref) != pins.base_sha):
            raise Denied("repo, branch or revision mismatch")

    def read(self, pins: Pins, path: str, *, side: str = "head") -> str:
        self.require(pins)
        if not path_ok(path) or side not in ("head", "base"):
            raise Denied("invalid file selector")
        tree = self.trees[pins.head_sha if side == "head" else pins.base_sha]
        return tree[path]  # absent is not an empty file

    def status(self, pins: Pins) -> Status:
        self.require(pins)
        head, base = self.trees[pins.head_sha], self.trees[pins.base_sha]
        changes = tuple(sorted(k for k in head.keys() | base.keys()
                               if head.get(k) != base.get(k)))
        t = self.test
        state = (t.state if type(t) is TestReport and t.repo == pins.repo
                 and t.head_sha == pins.head_sha and t.suite == "required-fixture"
                 and type(t.state) is TestState else TestState.UNKNOWN)
        return Status(pins, changes, state)

    def diff(self, pins: Pins, path: str) -> tuple[str, ...]:
        self.require(pins)
        if not path_ok(path):
            raise Denied("invalid fixture path")
        head, base = self.trees[pins.head_sha], self.trees[pins.base_sha]
        if path not in base and path not in head:
            raise KeyError(path)
        # Comparison is an inspection view, not a patch to apply.
        old, new = base.get(path, ""), head.get(path, "")
        return tuple(difflib.unified_diff(
            old.splitlines(keepends=True), new.splitlines(keepends=True),
            "a/"+path if path in base else "/dev/null",
            "b/"+path if path in head else "/dev/null"))

    def lookup(self, pins: Pins) -> tuple[Draft, ...]:
        self.require(pins)
        return tuple(row for row in self.rows
                     if (row.pins.repo, row.pins.head_ref, row.pins.base_ref)
                     == (pins.repo, pins.head_ref, pins.base_ref))

    def submit_fixture(self, pins: Pins) -> None:
        self.require(pins)
        self.calls += 1
        self.rows.append(Draft(len(self.rows)+1, pins, True))
        # Deliberately no receipt: confirmation requires a separate lookup.


class FixtureBroker:
    """Fixture-only operation guard. Not the task queue and not a production ledger."""
    def __init__(self, repo, database, grants=(), clock=time.time):
        self.repo, self.clock = repo, clock
        self.grants = tuple(grants)
        self.db = sqlite3.connect(database, timeout=5)
        try:
            with self.db:
                # Create the operation table and clock checkpoint together on
                # a new fixture DB; do not silently initialize legacy history.
                self.db.execute("BEGIN IMMEDIATE")
                tables = {r[0] for r in self.db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                if "p05_clock_guard" in tables and "p05_guard" not in tables:
                    raise Denied("fixture operation reservations missing")
                self.db.execute("""CREATE TABLE IF NOT EXISTS p05_guard(
                  op TEXT PRIMARY KEY NOT NULL, repo TEXT NOT NULL, head TEXT NOT NULL,
                  base TEXT NOT NULL, pins TEXT NOT NULL, state TEXT NOT NULL
                  CHECK(state IN ('UNKNOWN','CONFIRMED_FIXTURE')), number INTEGER,
                  UNIQUE(repo,head,base))""")
                if "p05_guard" not in tables:
                    self.db.execute("""CREATE TABLE p05_clock_guard(
                      singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                      high_water REAL NOT NULL
                      CHECK(high_water>=0 AND high_water<=9007199254740991))""")
                    self.db.execute("INSERT INTO p05_clock_guard VALUES(1,0)")
        except BaseException:
            self.db.close()
            raise

    def close(self) -> None:
        self.db.close()

    @staticmethod
    def _valid_time(value) -> bool:
        return type(value) in (int, float) and 0 <= value <= MAX_WALL_TIME

    def _observe_time(self):
        # BEGIN IMMEDIATE serializes observations across independent SQLite
        # clients. Commit the checkpoint even if the subsequent grant check
        # denies an expired grant. A rollback must not revive it on restart.
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.db.execute("SELECT name FROM sqlite_master WHERE "
                               "type='table' AND name='p05_clock_guard'").fetchone() is None:
                raise Denied("no durable clock checkpoint; legacy fixture is read-only")
            row = self.db.execute(
                "SELECT high_water FROM p05_clock_guard WHERE singleton=1").fetchone()
            now = self.clock()
            if (row is None or not self._valid_time(row[0])
                    or not self._valid_time(now) or now < row[0]):
                raise Denied("invalid or regressed fixture clock")
            if now > row[0]:
                self.db.execute("UPDATE p05_clock_guard SET high_water=? "
                                "WHERE singleton=1", (now,))
        return now

    def authorize(self, pins: Pins) -> None:
        now = self._observe_time()
        if not any(type(g) is Grant and g.pins == pins and type(g.expires_at) is int
                   and now < g.expires_at for g in self.grants):
            raise Denied("no current exact draft grant")
        s = self.repo.status(pins)
        if s.tests is not TestState.PASS or not s.changed_paths:
            raise Denied("exact required fixture test pass and changes required")

    def _identity(self, op: str, pins: Pins) -> str:
        if type(pins) is not Pins or not match(op, r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}"):
            raise Denied("invalid operation identity")
        return json.dumps(astuple(pins), separators=(",", ":"))

    def _existing(self, op: str, pins: Pins, encoded: str) -> Outcome | None:
        row = self.db.execute("SELECT op,pins,state,number FROM p05_guard "
                              "WHERE op=? OR (repo=? AND head=? AND base=?)",
                              (op, pins.repo, pins.head_ref, pins.base_ref)).fetchall()
        if not row:
            return None
        if len(row) != 1 or row[0][:2] != (op, encoded):
            raise Denied("operation or branch pair already reserved; no retry")
        return Outcome(*row[0][2:])

    def request_draft(self, op: str, pins: Pins) -> Outcome:
        ident = self._identity(op, pins)
        try:
            existing = self._existing(op, pins, ident)
            if existing:
                return existing  # even UNKNOWN never re-submits
            self.authorize(pins)
        except sqlite3.Error:
            # Cannot prove reservation absent or policy durable. No submission.
            return Outcome("UNKNOWN")
        # Hold the intent DURABLY BEFORE the first possible side effect. Two
        # processes sharing this DB cannot both win either UNIQUE constraint.
        try:
            with self.db:
                self.db.execute("INSERT INTO p05_guard VALUES(?,?,?,?,?,'UNKNOWN',NULL)",
                                (op, pins.repo, pins.head_ref, pins.base_ref, ident))
        except sqlite3.IntegrityError:
            try:
                raced = self._existing(op, pins, ident)
            except sqlite3.Error:
                return Outcome("UNKNOWN")
            return raced if raced is not None else Outcome("UNKNOWN")
        except sqlite3.Error:
            # Commit could have happened. Never submit without confirmed hold.
            return Outcome("UNKNOWN")
        try:
            if not self.repo.lookup(pins):
                self.authorize(pins)  # fresh durable clock, exact pins and test/grant
                self.repo.submit_fixture(pins)
            return self.reconcile(op, pins)
        except (OSError, Denied, sqlite3.Error):
            # The durable intent may already have caused a fixture effect.
            # Do not release or repeat it when evidence/guard I/O fails.
            return Outcome("UNKNOWN")

    def reconcile(self, op: str, pins: Pins) -> Outcome:
        ident = self._identity(op, pins)
        try:
            existing = self._existing(op, pins, ident)
        except sqlite3.Error:
            return Outcome("UNKNOWN")
        if existing is None:
            raise Denied("operation not reserved")
        if existing.state == "CONFIRMED_FIXTURE":
            return existing  # historical evidence; not a current PR status
        try:
            rows = self.repo.lookup(pins)
        except (OSError, Denied, sqlite3.Error):
            return Outcome("UNKNOWN")
        if len(rows) != 1:
            return Outcome("UNKNOWN")
        row = rows[0]
        if (type(row) is not Draft or row.is_draft is not True or row.pins != pins
                or type(row.number) is not int or row.number < 1):
            return Outcome("UNKNOWN")
        try:
            with self.db:
                self.db.execute("UPDATE p05_guard SET state='CONFIRMED_FIXTURE', number=? "
                                "WHERE op=? AND pins=? AND state='UNKNOWN'", (row.number, op, ident))
            confirmed = self._existing(op, pins, ident)
            return confirmed if confirmed is not None else Outcome("UNKNOWN")
        except sqlite3.Error:
            # A row may remain UNKNOWN or another reader may have confirmed;
            # only a later successful readback can settle it for this caller.
            return Outcome("UNKNOWN")
