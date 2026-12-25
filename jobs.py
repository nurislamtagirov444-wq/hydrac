"""Local OfficialCLI job journal; no provider credentials, prompt or response bodies.

The caller, not this journal, is responsible for provider login/authorization and
for classifying a process result. Claim is committed before returning; a job ID
is never reclaimable. A running/unknown record also blocks a fresh ID for the
same canonical workspace and prompt digest, irrespective of provider or alias. The
database is a local bookkeeping store, not an authenticated provider receipt.
Unresolved records also reserve the provider/profile and exclude overlapping
workspace access when either mode can write. No timestamp releases a reservation.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import sqlite3
import stat
import unicodedata


_APP_ID = 0x4D4A4F42  # MJOB
_VERSION = 1
_SCHEMA = """CREATE TABLE jobs(
 job_id TEXT PRIMARY KEY NOT NULL,
 provider TEXT NOT NULL,
 profile_label TEXT NOT NULL,
 workspace TEXT NOT NULL,
 prompt_sha256 TEXT NOT NULL,
 model TEXT NOT NULL,
 effort TEXT NOT NULL,
 mode TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('running','completed','known_failure','unknown')),
 exit_code INTEGER,
 result_path TEXT,
 created_at TEXT NOT NULL,
 finished_at TEXT,
 CHECK((state='running' AND exit_code IS NULL AND result_path IS NULL AND finished_at IS NULL)
 OR (state='completed' AND exit_code IS NOT NULL AND exit_code=0 AND finished_at IS NOT NULL)
 OR (state='known_failure' AND exit_code IS NOT NULL AND exit_code<>0 AND finished_at IS NOT NULL)
 OR (state='unknown' AND finished_at IS NOT NULL))
) WITHOUT ROWID"""
_EXPECTED = [("table", "jobs", "jobs", _SCHEMA)]
_JOB_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
_PROVIDER = re.compile(r"[a-z][a-z0-9._-]{0,31}")
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}")
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_SHA = re.compile(r"[0-9a-f]{64}")
_WIN_ABS = re.compile(r"[A-Za-z]:[/\\].*")
_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", re.I)
# Deliberate heuristics; not a data-loss-prevention guarantee. Never echo values.
_SENSITIVE = re.compile(
    r"(?i)(?:\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b|"
    r"\b(?:password|passwd|secret|access[_ -]?token|refresh[_ -]?token|token|"
    r"api[_ -]?key|cookie|authorization|пароль|токен|секрет)\s*[:=]\s*\S|"
    r"\bBearer\s+[A-Za-z0-9._~+/-]+|"
    r"(?:gh[pousr]_|github_pat_|glpat-|sk-(?:proj-)?)[A-Za-z0-9_-]{12,}|"
    r"AKIA[A-Z0-9]{16}|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)"
)
_TERMINAL = {"completed", "known_failure", "unknown"}
_NON_WRITING = {"plan", "read-only"}
_KNOWN_MODES = _NON_WRITING | {"workspace-write"}


def _require(ok, label):
    if not ok:
        raise ValueError("Invalid job journal: " + label)


def _token(v, pattern, label):
    _require(type(v) is str and pattern.fullmatch(v) and not _SENSITIVE.search(v)
             and "://" not in v, label)
    return v


def _local_path(v, label):
    _require(type(v) is str and 0 < len(v) <= 1024 and v == v.strip(), label)
    _require(not any(unicodedata.category(c) in {"Cc", "Cf", "Cs"} for c in v)
             and len(v.encode("utf-8")) <= 2048 and not _SENSITIVE.search(v), label)
    if _WIN_ABS.fullmatch(v):
        tail = v[3:]
        parts = re.split(r"[/\\]", tail) if tail else []
        for part in parts:
            _require(part not in ("", ".", "..") and not part.endswith((".", " "))
                     and not _DEVICE.fullmatch(part)
                     and not any(c in part for c in '<>:"|?*'), label)
    elif v.startswith("/") and not v.startswith("//") and "\\" not in v:
        parts = v[1:].split("/") if v != "/" else []
        _require(all(part not in ("", ".", "..") for part in parts), label)
    else:
        raise ValueError("Invalid job journal: " + label)
    return v


def _workspace_key(workspace):
    """Compare already canonical caller paths; no account or model in the key.

    The production CLI resolves the existing workspace before claiming. Windows
    slash/case and canonical Unicode aliases are deliberately treated as one
    scope; POSIX paths retain case. This is a conservative lock, not a file
    identity proof against a malicious same-user filesystem change.
    """
    workspace = _local_path(workspace, "workspace path")
    if _WIN_ABS.fullmatch(workspace):
        return "windows:" + unicodedata.normalize("NFC", workspace.replace("\\", "/")).casefold()
    return "posix:" + workspace


def _overlaps(a, b):
    """Canonical path keys overlap at whole-component boundaries only."""
    return a == b or a.startswith(b.rstrip("/") + "/") or b.startswith(a.rstrip("/") + "/")


def _intent(job_id, provider, profile_label, workspace, prompt_sha256, model, effort, mode):
    _require(type(prompt_sha256) is str and _SHA.fullmatch(prompt_sha256), "prompt digest")
    return dict(job_id=_token(job_id, _JOB_ID, "job ID"),
                provider=_token(provider, _PROVIDER, "provider alias"),
                profile_label=_token(profile_label, _LABEL, "profile alias"),
                workspace=_local_path(workspace, "workspace path"),
                prompt_sha256=prompt_sha256,
                model=_token(model, _MODEL, "model"),
                effort=_token(effort, _TOKEN, "effort"),
                mode=_token(mode, _TOKEN, "mode"))


def _finish_fields(state, exit_code, result_path):
    _require(type(state) is str and state in _TERMINAL, "terminal state")
    _require(exit_code is None or
             (type(exit_code) is int and -(2**31) <= exit_code <= 2**32-1), "exit code")
    if state == "completed":
        _require(exit_code == 0, "completed exit code")
    elif state == "known_failure":
        _require(exit_code is not None and exit_code != 0, "failure exit code")
    if result_path is not None:
        _local_path(result_path, "result path")
    return state, exit_code, result_path


def _now():
    # Informational timestamp, not a TTL, ordering guarantee or proof of elapsed time.
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _timestamp(s):
    _require(type(s) is str and len(s) == 32, "timestamp")
    try:
        dt = datetime.fromisoformat(s)
        _require(dt.tzinfo is not None and dt.utcoffset() == timezone.utc.utcoffset(None), "timestamp")
        _require(dt.isoformat(timespec="microseconds") == s, "timestamp")
    except (ValueError, TypeError):
        raise ValueError("Invalid job journal: timestamp") from None


def _checked_row(row):
    if row is None:
        return None
    d = dict(row)
    _intent(*(d[k] for k in ("job_id","provider","profile_label","workspace","prompt_sha256","model","effort","mode")))
    _timestamp(d["created_at"])
    if d["state"] == "running":
        _require(d["exit_code"] is None and d["result_path"] is None and d["finished_at"] is None, "running record")
    else:
        _finish_fields(d["state"], d["exit_code"], d["result_path"])
        _timestamp(d["finished_at"])
    return d


def _path_no_links(p, require_file):
    # Avoid accidental writes through links and Windows junctions. This local
    # store is not a defense against a malicious same-user rename race.
    for q in (p, *p.parents):
        try:
            st = q.lstat()
        except FileNotFoundError:
            if q == p and not require_file:
                continue
            raise ValueError("Invalid job journal: missing local path") from None
        except OSError:
            raise ValueError("Invalid job journal: unavailable local path") from None
        _require(not stat.S_ISLNK(st.st_mode)
                 and not (getattr(st,"st_file_attributes",0) & getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0)),
                 "linked local path")
        _require(stat.S_ISREG(st.st_mode) if q == p else stat.S_ISDIR(st.st_mode),
                 "local path type")


def _db_path(path):
    try:
        p = Path(path).absolute()
    except (TypeError, ValueError, OSError):
        raise ValueError("Invalid job journal: database path") from None
    _local_path(str(p), "database path")
    _path_no_links(p, False)
    return p


class JobStore:
    """One exact-schema SQLite journal. Terminal records never return to running."""

    def __init__(self, path):
        self.path = _db_path(path)
        # Creation is exclusive. Never adopt an existing empty or foreign DB.
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            new = False
        except OSError:
            raise ValueError("Invalid job journal: unable to create database") from None
        else:
            os.close(fd)
            new = True
        if new:
            with self._transaction(write=True, initialize=True) as conn:
                # The exclusively created file must still be empty logically.
                _require(conn.execute("PRAGMA application_id").fetchone()[0] == 0
                         and conn.execute("PRAGMA user_version").fetchone()[0] == 0
                         and not conn.execute("SELECT name FROM sqlite_master").fetchall(),
                         "database initialization")
                conn.execute(_SCHEMA)
                conn.execute("PRAGMA application_id = %d" % _APP_ID)
                conn.execute("PRAGMA user_version = %d" % _VERSION)
                self._schema(conn)
        else:
            # Read-only validation before any writable connection is made.
            with self._transaction(write=False):
                pass

    @staticmethod
    def _schema(conn):
        _require(conn.execute("PRAGMA application_id").fetchone()[0] == _APP_ID
                 and conn.execute("PRAGMA user_version").fetchone()[0] == _VERSION,
                 "unrecognized database")
        actual = [tuple(row) for row in conn.execute(
            "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name")]
        _require(actual == _EXPECTED, "schema mismatch")

    @contextmanager
    def _transaction(self, *, write, initialize=False):
        _path_no_links(self.path, True)
        # mode=rw is intentional: a disappeared database must not be recreated.
        uri = self.path.as_uri() + ("?mode=rw" if write else "?mode=ro")
        conn = None
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=8, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA trusted_schema=OFF")
            if write:
                conn.execute("PRAGMA synchronous=FULL")
            else:
                conn.execute("PRAGMA query_only=ON")
            # Check schema before starting a writer, and again under the lock.
            if not initialize:
                self._schema(conn)
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if not initialize:
                self._schema(conn)
            yield conn
            conn.execute("COMMIT")
        except sqlite3.Error:
            if conn is not None and conn.in_transaction:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise ValueError("Invalid job journal: database unavailable") from None
        except BaseException:
            if conn is not None and conn.in_transaction:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise
        finally:
            if conn is not None:
                conn.close()

    def claim(self, job_id:str, provider:str, profile_label:str, workspace:str,
              prompt_sha256:str, model:str, effort:str, mode:str, *, legacy_prompt_sha256=None)->dict:
        intent = _intent(job_id,provider,profile_label,workspace,prompt_sha256,model,effort,mode)
        _require(mode in _KNOWN_MODES, "unsupported claim mode")
        digests = {prompt_sha256}
        if legacy_prompt_sha256 is not None:
            _require(type(legacy_prompt_sha256) is str and _SHA.fullmatch(legacy_prompt_sha256),
                     "legacy prompt digest")
            digests.add(legacy_prompt_sha256)
        with self._transaction(write=True) as conn:
            _require(conn.execute("SELECT 1 FROM jobs WHERE job_id=?", (job_id,)).fetchone() is None,
                     "job ID already claimed")
            scope = _workspace_key(workspace)
            # All reservation checks share the same BEGIN IMMEDIATE transaction
            # with INSERT. Old rows keep their original, immutable schema and
            # digest. Alternate request IDs, modes and aliases cannot make
            # an unknown attempt safe to repeat.
            for raw in conn.execute("""SELECT * FROM jobs
                    WHERE state IN ('running','unknown')"""):
                previous = _checked_row(raw)
                old_scope = _workspace_key(previous["workspace"])
                _require(not (old_scope == scope and previous["prompt_sha256"] in digests),
                         "unresolved job for workspace and prompt")
                _require(not (previous["provider"] == provider and
                              previous["profile_label"].casefold() == profile_label.casefold()),
                         "unresolved job for provider and profile")
                # Unknown legacy mode is conservatively considered writing.
                _require(not (_overlaps(old_scope, scope) and
                              (mode not in _NON_WRITING or previous["mode"] not in _NON_WRITING)),
                         "unresolved overlapping workspace access")
            conn.execute("""INSERT INTO jobs
                (job_id,provider,profile_label,workspace,prompt_sha256,model,effort,mode,state,created_at)
                VALUES(:job_id,:provider,:profile_label,:workspace,:prompt_sha256,:model,:effort,:mode,'running',:created_at)""",
                         dict(intent, created_at=_now()))
            result = _checked_row(conn.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone())
        # Transaction has committed before any caller receives the running record.
        return result

    def finish(self, job_id, state, exit_code, result_path):
        _token(job_id,_JOB_ID,"job ID")
        _finish_fields(state,exit_code,result_path)
        with self._transaction(write=True) as conn:
            current = _checked_row(conn.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone())
            _require(current is not None and current["state"] == "running", "job not running")
            cur = conn.execute("""UPDATE jobs SET state=?,exit_code=?,result_path=?,finished_at=?
                WHERE job_id=? AND state='running'""", (state,exit_code,result_path,_now(),job_id))
            _require(cur.rowcount == 1, "job transition")
            result = _checked_row(conn.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone())
        return result

    def get(self, job_id):
        _token(job_id,_JOB_ID,"job ID")
        with self._transaction(write=False) as conn:
            return _checked_row(conn.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone())

    def list(self, limit=30):
        _require(type(limit) is int and 1 <= limit <= 1000, "list limit")
        with self._transaction(write=False) as conn:
            return [_checked_row(r) for r in conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC,job_id DESC LIMIT ?",(limit,))]
