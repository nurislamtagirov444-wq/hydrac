"""Read-only view of a standalone copied synthetic fixture ledger.

A copy is NEVER an admission authority. Even a coherent copy with matching
schema and task revisions has unknown freshness. This module cannot detect
an undisclosed rewind of the authoritative Store, recover an omitted WAL,
prove cessation, reconcile independent receipts, or authorize resumption.

The caller supplies a trusted, stationary local backup file in a trusted
directory. Path and sidecar checks are conservative checks, not a filesystem
sandbox or protection against a hostile concurrent file replacement.
"""
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
import stat

from .store import _APP, _ID, _HELD, _SPENT


class RecoveryError(ValueError):
    """The supplied copy is not readable as the supported fixture format."""


_MODE = "RECONCILIATION_ONLY"
_FRESHNESS = "UNKNOWN"
_MAX_PAGE = 100
_STATES = _HELD | _SPENT | {"QUEUED"}
# A compatible marker is not a signature; verify the required local schema too.
_TABLES = frozenset(("control", "approvals", "tasks", "outbox", "facts"))
_COLUMNS = (
    "SELECT singleton,paused FROM control LIMIT 0",
    "SELECT approval_id,task_id,recipient,digest FROM approvals LIMIT 0",
    "SELECT task_id,state,epoch,revision FROM tasks LIMIT 0",
    "SELECT event_id,task_id FROM outbox LIMIT 0",
    "SELECT task_id,fact,evidence_sha256 FROM facts LIMIT 0",
)


def _require(ok, reason):
    if not ok:
        raise RecoveryError(reason)


def _fixture_path(path):
    try:
        p = Path(path).absolute()
        _require(".." not in p.parts, "ambiguous fixture backup path")
        for candidate in (*reversed(p.parents), p):
            _require(not candidate.is_symlink(), "symlink fixture path unsupported")
        _require(stat.S_ISREG(p.lstat().st_mode), "regular local backup required")
        for suffix in ("-journal", "-wal", "-shm"):
            sidecar = Path(str(p) + suffix)
            _require(not sidecar.exists() and not sidecar.is_symlink(),
                     "standalone fixture backup required; sidecar found")
        with p.open("rb") as f:
            header = f.read(100)
        # Store uses ordinary rollback-journal SQLite. Reject WAL-format
        # files even without sidecars; an omitted WAL is not a recovery proof.
        _require(len(header) == 100 and header[:16] == b"SQLite format 3\x00"
                 and header[18:20] == b"\x01\x01",
                 "standalone rollback-journal SQLite backup required")
        return p
    except (OSError, TypeError, ValueError) as exc:
        if isinstance(exc, RecoveryError):
            raise
        raise RecoveryError("unreadable fixture backup path") from exc


class RecoveryView:
    """No mutation, no create/migrate, no admission or resume capability."""

    def __init__(self, path):
        self._path = _fixture_path(path)
        # Fail at open, not only on the first status request.
        with self._read():
            pass

    @staticmethod
    def _check(db):
        app = db.execute("PRAGMA application_id").fetchone()[0]
        version = db.execute("PRAGMA user_version").fetchone()[0]
        _require(app == _APP and version == 1, "unsupported fixture backup version")
        tables = {r[0] for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        _require(_TABLES <= tables, "missing fixture tables")
        for query in _COLUMNS:
            db.execute(query)
        row = db.execute("SELECT paused FROM control WHERE singleton=1").fetchone()
        _require(row is not None and row[0] in (0, 1), "missing fixture control row")

    @contextmanager
    def _read(self):
        # Recheck on each open. Missing files must never be recreated.
        path = _fixture_path(self._path)
        uri = path.as_uri() + "?mode=ro"
        try:
            with closing(sqlite3.connect(uri, uri=True, isolation_level=None,
                                         timeout=10)) as db, db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA query_only = ON")
                db.execute("BEGIN")
                self._check(db)
                yield db
        except sqlite3.DatabaseError as exc:
            raise RecoveryError("unreadable or invalid fixture backup") from exc

    def manifest(self):
        """Read a format manifest. Unknown freshness is unconditional."""
        with self._read() as db:
            return {
                "mode": _MODE,
                "fresh": False,
                "freshness": _FRESHNESS,
                "application_id": db.execute("PRAGMA application_id").fetchone()[0],
                "schema_version": db.execute("PRAGMA user_version").fetchone()[0],
            }

    def status(self, limit=100, after=None):
        """Return at most limit historical task rows, not current resource state."""
        _require(type(limit) is int and 1 <= limit <= _MAX_PAGE,
                 "fixture backup page limit must be 1..100")
        _require(after is None or (type(after) is str and _ID.fullmatch(after)),
                 "invalid fixture backup cursor")
        with self._read() as db:
            rows = db.execute("""
                SELECT t.task_id,a.approval_id,a.recipient,t.state,t.epoch,t.revision
                FROM tasks t JOIN approvals a ON a.task_id=t.task_id
                WHERE (? IS NULL OR t.task_id > ?)
                ORDER BY t.task_id LIMIT ?
                """, (after, after, limit + 1)).fetchall()
            tasks = []
            for row in rows[:limit]:
                _require(row["state"] in _STATES and
                         type(row["epoch"]) is int and row["epoch"] >= 0 and
                         type(row["revision"]) is int and row["revision"] > 0,
                         "invalid historical task state")
                entry = dict(row)
                entry["held"] = row["state"] in _HELD
                entry["spent"] = row["state"] in _SPENT
                tasks.append(entry)
            return {
                "mode": _MODE,
                "fresh": False,
                "freshness": _FRESHNESS,
                "tasks": tasks,
                "next_after": tasks[-1]["task_id"] if len(rows) > limit else None,
            }
