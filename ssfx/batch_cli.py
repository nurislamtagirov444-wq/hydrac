"""Machine CLI for the offline synthetic batch runner. It never selects a live adapter."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys

from .batch import Store


class Usage(ValueError):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Usage(message)


def parser():
    p = Parser(prog="python3 -m ssfx.batch_cli", allow_abbrev=False,
               description="Local synthetic fixtures only. No provider calls, API keys, or billing.")
    subs = p.add_subparsers(dest="action", required=True)
    for cmd, desc in (
        ("run", "Queue and execute local fixtures; wait for completion."),
        ("submit", "Queue local fixtures without running them."),
        ("status", "Print the snapshot for all runs or one request."),
        ("work", "Execute an existing queued request."),
        ("cancel", "Cancel pending work for one request."),
        ("results", "Print per-job results, optionally as JSON Lines."),
        ("serve", "Serve the local dashboard on loopback only."),
    ):
        q = subs.add_parser(cmd, help=desc, allow_abbrev=False)
        q.add_argument("--db", required=True, metavar="PATH",
                       help="SQLite file in a private directory (Linux: owned by you and mode 0700)")
        if cmd in ("run", "submit"):
            q.add_argument("--group", required=True, help="Local fixture group, e.g. fixture-3")
            q.add_argument("--jobs", required=True, type=int)
            q.add_argument("--concurrency", type=int, default=4, help="Maximum simultaneous local jobs")
            q.add_argument("--prompt", required=True, help="Literal UTF-8 prompt, never a shell command")
        if cmd not in ("serve",):
            q.add_argument("--request-id", required=cmd != "status", metavar="ID")
        if cmd == "results":
            q.add_argument("--jsonl", action="store_true", help="One JSON object per task; no envelope")
        if cmd == "serve":
            q.add_argument("--port", type=int, default=8789)
    return p


def check_db(value):
    if not value or value == ":memory:" or value.startswith("file:"):
        raise Usage("--db requires a private local file path")
    path = Path(os.path.abspath(os.path.expanduser(value)))
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    posix = os.name == "posix"
    parent = path.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or (posix and
            (parent.st_uid != os.getuid() or stat.S_IMODE(parent.st_mode) & 0o077)):
        raise Usage("DB directory must be a real private directory owned by you (chmod 700 on Linux)")

    def ordinary(s):
        return stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and (not posix or
                (s.st_uid == os.getuid() and not (stat.S_IMODE(s.st_mode) & 0o077)))

    # Avoid opening FIFOs, symlinks, pre-existing shared state or linked sidecars.
    for suffix in ("", "-journal", "-wal", "-shm"):
        entry = Path(str(path) + suffix)
        try:
            s = entry.lstat()
        except FileNotFoundError:
            continue
        if not ordinary(s):
            raise Usage("Unsafe DB file or SQLite sidecar; choose a fresh private directory")
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags, 0o600)
    try:
        if not ordinary(os.fstat(fd)):
            raise Usage("Unsafe DB file")
    finally:
        os.close(fd)
    return str(path)


def tagged(obj):
    if not isinstance(obj, dict):
        raise RuntimeError("Unexpected batch engine response")
    return dict(obj, mode="synthetic")


def emit(obj, stream=None):
    if stream is None:
        stream = sys.stdout
    print(json.dumps(obj, ensure_ascii=True, separators=(",", ":"), allow_nan=False),
          file=stream, flush=True)


def main(argv=None):
    try:
        a = parser().parse_args(argv)
        if a.action == "serve" and not 1 <= a.port <= 65535:
            raise Usage("--port must be 1..65535")
        # Never route a typo to a provider. The engine is the allowlist authority.
        if a.action in ("run", "submit"):
            if not a.group.startswith("fixture-"):
                raise Usage("Only synthetic fixture groups are allowed")
            if a.jobs < 1 or a.concurrency < 1 or not a.prompt.strip():
                raise Usage("Positive jobs and concurrency and a non-empty prompt are required")
        if hasattr(a,"request_id") and a.request_id is not None and not a.request_id.strip():
            raise Usage("A non-empty --request-id is required")

        old = os.umask(0o077)
        try:
            db = Store(check_db(a.db))
            if a.action == "serve":
                from .batch_web import serve
                serve(db, a.port)
                return 0
            if a.action in ("run", "submit"):
                run = db.create(a.request_id, a.group, a.prompt, a.jobs, concurrency=a.concurrency)
                if a.action == "run":
                    run = db.run(a.request_id)
                emit(tagged(run))
            elif a.action == "work":
                emit(tagged(db.run(a.request_id)))
            elif a.action == "status":
                emit(tagged(db.snapshot(a.request_id)))
            elif a.action == "cancel":
                emit(tagged(db.cancel(a.request_id)))
            elif a.action == "results":
                rows = db.results(a.request_id)
                if a.jsonl:
                    for row in rows:
                        emit(tagged(row))
                else:
                    rows = list(rows)
                    emit({"mode":"synthetic","request_id":a.request_id,"results":rows,"count":len(rows)})
            return 0
        finally:
            os.umask(old)
    except (Usage, ValueError, KeyError) as err:
        emit({"mode":"synthetic","error":"invalid_request","message":str(err)[:384]},sys.stderr)
    except (OSError, sqlite3.Error):
        emit({"mode":"synthetic","error":"storage_or_listener_error",
              "message":"Local DB or loopback listener unavailable; check path, permissions and port."},sys.stderr)
    except KeyboardInterrupt:
        emit({"mode":"synthetic","error":"interrupted","message":"Inspect status before resuming."},sys.stderr)
    except Exception as err:
        # Never emit a traceback, credentials, or an arbitrary fixture payload.
        emit({"mode":"synthetic","error":"batch_error","type":type(err).__name__},sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
