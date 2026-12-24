"""Local TEST-ONLY launcher for the unbound modern Relay read-only fixture.

Run from a trusted checkout (absolute, previously nonexistent dedicated root):
    python -B -m ssfx.relay_vnext.stdio_fixture_launcher init relay-readonly-fixture-v1 /absolute/relay-fixture-demo
    python -B -m ssfx.relay_vnext.stdio_fixture_launcher serve relay-readonly-fixture-v1 /absolute/relay-fixture-demo worker-a

Only an explicit trusted initializer creates a single synthetic DB and paired
filesystem/DB marker. serve validates the existing dedicated root in read-only
SQLite before constructing the existing FixtureService/ResultLedger. The
existing constructors can perform DDL; this is business-read-only, not an OS
read-only sandbox. No input frame can choose a path, subject, command or mode.

Trust boundary: the local owner controls the root and must exclude concurrent
file replacement, untrusted same-OS-user processes or stale restore. A marker
and inode check prevent accidental use/copy, NOT adversarial filesystem races,
real account authentication, backup freshness or OS isolation. No networking,
real accounts, installation, wake, dispatch or live provider operations.
"""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import uuid

from .mcp import FixtureMCP
from .results import ResultLedger
from .security import Assignment, Grant, HostIdentity
from .service import FixtureService
from .stdio_fixture import ReadOnlyStdio
from .store import _APP


PROFILE = "relay-readonly-fixture-v1"
SCHEMA = 1
DB_NAME = "fixture.sqlite"
MARKER_NAME = "fixture-marker.json"
ROOT_NAME = re.compile(r"relay-fixture-[A-Za-z0-9_-]{1,48}", re.ASCII)
INSTANCE = re.compile(r"[a-f0-9]{32}", re.ASCII)
MAX_MARKER = 1024
MAX_DB = 8 * 1024 * 1024
ERROR = "Relay fixture launcher: invalid or unavailable synthetic fixture.\n"
SCOPE = {"project": "relay-demo", "queue": "local"}
TASK = "fixture-task"
APPROVAL = "fixture-approval"
DIGEST = "a" * 64
MEMBERS = frozenset({"worker-a", "worker-b"})
ROLES = {"coord": "coordinator", "worker-a": "worker", "worker-b": "worker",
         "observer": "observer", "reviewer": "reviewer", "adapter": "adapter"}
TABLES = frozenset({"control", "approvals", "tasks", "outbox", "facts",
                    "service_grants", "service_assignments", "service_claims",
                    "service_replies", "service_cursors", "fixture_results",
                    "fixture_result_verdicts", "launcher_fixture_marker"})


class FixtureLaunchError(ValueError):
    """Fixed local failure; caller must never print path/exception data."""


def _require(ok):
    if not ok:
        raise FixtureLaunchError("fixture unavailable")


def _root(value):
    # User/harness CLI only. Reject relative roots, traversal and symlinked
    # parents before any body data or database access.
    _require(type(value) is str and 0 < len(value) <= 4096)
    root = Path(value)
    _require(root.is_absolute() and ROOT_NAME.fullmatch(root.name) is not None
             and root.parent.resolve(strict=True) == root.parent)
    return root


def _reparse(info):
    attr = getattr(info, "st_file_attributes", 0)
    return bool(attr & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _identity(info):
    _require(type(info.st_dev) is int and info.st_dev >= 0
             and type(info.st_ino) is int and info.st_ino > 0)
    return [info.st_dev, info.st_ino]


def _directory(root):
    info = root.lstat()
    _require(stat.S_ISDIR(info.st_mode) and not _reparse(info)
             and root.resolve(strict=True) == root)
    if os.name == "posix":
        _require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) & 0o077 == 0)
    return _identity(info)


def _regular(path, limit):
    info = path.lstat()
    _require(stat.S_ISREG(info.st_mode) and not _reparse(info)
             and info.st_nlink == 1 and 0 < info.st_size <= limit
             and path.resolve(strict=True) == path)
    if os.name == "posix":
        _require(info.st_uid == os.getuid())
    return _identity(info)


def _no_sidecars(path):
    # A leftover hot journal/WAL needs explicit owner reconciliation, never
    # implicit recovery while deciding whether this is our fixture.
    for suffix in ("-wal", "-shm", "-journal"):
        sibling = path.with_name(path.name + suffix)
        try:
            sibling.lstat()
        except FileNotFoundError:
            continue
        raise FixtureLaunchError("fixture unavailable")


def _unique_pairs(pairs):
    obj = {}
    for key, value in pairs:
        _require(key not in obj)
        obj[key] = value
    return obj


def _no_constant(_):
    raise FixtureLaunchError("fixture unavailable")


def _signature(root, path, instance):
    return {"schema": SCHEMA, "profile": PROFILE, "instance": instance,
            "root_file": _directory(root), "db_file": _regular(path, MAX_DB)}


def _preflight(root):
    """Read-only check before any existing runtime constructor may write DDL."""
    root_id = _directory(root)
    marker_path = root / MARKER_NAME
    _regular(marker_path, MAX_MARKER)
    with marker_path.open("rb") as stream:
        raw = stream.read(MAX_MARKER + 1)
    _require(0 < len(raw) <= MAX_MARKER)
    marker = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs,
                        parse_constant=_no_constant)
    _require(type(marker) is dict and marker.keys() ==
             {"schema", "profile", "instance", "root_file", "db_file"}
             and type(marker["schema"]) is int and marker["schema"] == SCHEMA
             and marker["profile"] == PROFILE and type(marker["instance"]) is str
             and INSTANCE.fullmatch(marker["instance"]) is not None)
    for name in ("root_file", "db_file"):
        value = marker[name]
        _require(type(value) is list and len(value) == 2
                 and all(type(i) is int for i in value)
                 and value[0] >= 0 and value[1] > 0)
    path = root / DB_NAME
    _require(marker["root_file"] == root_id
             and marker["db_file"] == _regular(path, MAX_DB))
    _no_sidecars(path)
    # Never open with rwc on an unverified path. Verify app header, exact
    # marker and synthetic binding with no DDL or data mutation.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True,
                                 timeout=2, isolation_level=None)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        _require(db.execute("PRAGMA application_id").fetchone()[0] == _APP
                 and db.execute("PRAGMA user_version").fetchone()[0] == 1)
        objects = set(db.execute("SELECT name,type FROM sqlite_master "
                                 "WHERE type IN ('table','view','trigger')"))
        _require(objects == {(name, "table") for name in TABLES})
        _require(db.execute("SELECT profile,instance FROM launcher_fixture_marker").fetchall()
                 == [(PROFILE, marker["instance"])])
        grants = db.execute("SELECT subject,project,queue,role,epoch,revoked "
                            "FROM service_grants").fetchall()
        _require(len(grants) == len(ROLES) and
                 {row[0] for row in grants} == set(ROLES))
        _require(all(row[1:4] == (SCOPE["project"], SCOPE["queue"], ROLES[row[0]])
                     and type(row[4]) is int and row[4] > 0 and row[5] in (0, 1)
                     for row in grants))
        _require(db.execute("SELECT task,project,queue,worker,observer,reviewer,adapter,"
                            "approval_id,digest FROM service_assignments").fetchall() ==
                 [(TASK, SCOPE["project"], SCOPE["queue"], "worker-a", "observer",
                   "reviewer", "adapter", APPROVAL, DIGEST)])
        _require(db.execute("SELECT task_id FROM tasks").fetchall() == [(TASK,)]
                 and db.execute("SELECT approval_id,task_id,recipient,digest FROM approvals").fetchall()
                 == [(APPROVAL, TASK, "worker-a", DIGEST)])
    _require(_signature(root, path, marker["instance"]) == marker)
    _no_sidecars(path)
    return path, marker


def initialize(root):
    """Only explicit init, only new private directory; never adopt/overwrite."""
    root = _root(os.fspath(root))
    root.mkdir(mode=0o700, exist_ok=False)
    _directory(root)
    path = root / DB_NAME
    service = FixtureService(path)
    ResultLedger(service._store)
    for subject, role in ROLES.items():
        service.configure_grant(Grant(subject, SCOPE["project"],
                                       SCOPE["queue"], role, 1))
    service.seed_fixture(
        Assignment(SCOPE["project"], SCOPE["queue"], TASK, "worker-a",
                   "observer", "reviewer", "adapter"), APPROVAL, DIGEST)
    route = {"v": 1, "method": "submit", **SCOPE, "key": "fixture-seed", "version": 0}
    service.handle(json.dumps(route).encode("ascii"),
                   {"approval_id": APPROVAL, "task_id": TASK,
                    "recipient": "worker-a", "digest": DIGEST}, HostIdentity("coord", 1))
    instance = uuid.uuid4().hex  # marker instance ID, not an auth secret
    with service._store._tx() as db:
        db.execute("CREATE TABLE launcher_fixture_marker "
                   "(profile TEXT NOT NULL PRIMARY KEY,instance TEXT NOT NULL UNIQUE)")
        db.execute("INSERT INTO launcher_fixture_marker VALUES(?,?)", (PROFILE, instance))
    marker = _signature(root, path, instance)
    _no_sidecars(path)
    # Write marker last: incomplete setup has no usable ready marker.
    with (root / MARKER_NAME).open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(marker, stream, sort_keys=True, separators=(",", ":"))
        stream.write("\n")
    _preflight(root)


def serve(root, member, reader, writer):
    root = _root(os.fspath(root))
    _require(type(member) is str and member in MEMBERS)
    path, marker = _preflight(root)
    # Trusted local caller must exclude concurrent unlink or replacement.
    # Current Store constructor has create-capable startup; the read-only
    # preflight is required, and a second check detects ordinary drift.
    service = FixtureService(path)
    results = ResultLedger(service._store)
    _require(_preflight(root) == (path, marker))
    facade = FixtureMCP(service, results=results, extended=True)
    ReadOnlyStdio(facade, identity=HostIdentity(member, 1)).serve(reader, writer)


def main(argv=None):
    """Fixed CLI: init PROFILE ROOT; serve PROFILE ROOT MEMBER. No stdout logs."""
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        _require(len(args) in (3, 4) and args[1] == PROFILE)
        mode = args[0]
        if mode == "init" and len(args) == 3:
            initialize(_root(args[2]))
        elif mode == "serve" and len(args) == 4:
            serve(_root(args[2]), args[3], sys.stdin.buffer, sys.stdout.buffer)
        else:
            raise FixtureLaunchError("fixture unavailable")
        return 0
    except Exception:
        # Fixed diagnostic: no raw exception, path, profile or member value.
        # Startup failure is not an MCP reply, no bad request is consumed.
        sys.stderr.write(ERROR)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
