"""Read-only, advisory status for the existing OfficialCLI job journal.

Never creates a journal, dispatches work, changes a receipt, or interprets a
timestamp as permission to retry. Unknown and running remain holds. This is
local bookkeeping evidence, not provider attestation or release acceptance.
"""
from pathlib import Path
import stat

from jobs import (JobStore, _JOB_ID, _checked_row, _local_path, _require,
                  _token, _workspace_key)


_STATES = ("running", "completed", "known_failure", "unknown")
_ACTIONS = {
    "running": "wait_or_reconcile_original_without_retry",
    "unknown": "reconcile_original_without_retry",
    "completed": "review_recorded_result",
    "known_failure": "inspect_failure_before_new_authorized_task",
}


def _existing_path(path):
    """Distinguish no journal from invalid or inaccessible local path.

    Check every existing component, including ancestors of missing paths.
    As with JobStore, this is not protection against same-user rename races.
    """
    p = Path(path).absolute()
    _local_path(str(p), "database path")
    missing = False
    for i, part in enumerate((p, *p.parents)):
        try:
            s = part.lstat()
        except FileNotFoundError:
            _require(i == 0 or missing, "database path vanished")
            missing = True
            continue
        _require(not stat.S_ISLNK(s.st_mode)
                 and not (getattr(s, "st_file_attributes", 0)
                          & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)),
                 "linked local path")
        _require(stat.S_ISREG(s.st_mode) if i == 0 else stat.S_ISDIR(s.st_mode),
                 "local path type")
    if missing:
        return None
    # SQLite's WAL format can require creation of shared-memory sidecar files,
    # even with mode=ro. Existing OfficialCLI journals use rollback mode.
    # Refuse WAL or malformed headers before connecting; never force immutable.
    with p.open("rb") as f:
        header = f.read(20)
    _require(header[:16] == b"SQLite format 3\x00"
             and header[18:20] == b"\x01\x01",
             "unsupported journal header or mode")
    return p


class _Reader(JobStore):
    """Reuse the exact existing schema/row checks without constructor writes."""

    def __init__(self, path):
        self.path = path

    def _transaction(self, *, write, initialize=False):
        if write or initialize:
            raise ValueError("Read-only queue status")
        return super()._transaction(write=False)


def _public_row(row):
    return {**{k: row[k] for k in ("job_id", "provider", "state",
                                   "created_at", "finished_at", "exit_code")},
            "action": _ACTIONS[row["state"]], "dispatch": False}


def _status(state, reason, action):
    return {"state": state, "reason": reason, "action": action,
            "dispatch": False}


def _missing():
    return _status("absent", "no_matching_persisted_record",
                   "absence_is_not_proof_of_no_external_execution")


def _bad_args():
    return _status("blocked", "invalid_status_arguments", "correct_status_arguments")


def _blocked():
    return _status("blocked", "journal_unavailable_invalid_or_unsupported",
                   "inspect_existing_journal_without_retry_or_replacement")


def _empty_summary(result):
    # A missing or unreadable journal is not a verified empty journal.
    return {**result, "counts": None, "total": None, "unresolved": None,
            "recent": [], "holds": [], "truncated": None,
            "holds_truncated": None}


def _scope(workspace):
    return None if workspace is None else _workspace_key(workspace)


def _matches(row, scope):
    return scope is None or _workspace_key(row["workspace"]) == scope


def job_status(path, job_id, *, workspace=None):
    """Read one persisted local job, optionally narrowed to a canonical scope.

    Not found and found in another scope deliberately return the same response.
    Callers must enforce scope enrollment rather than trust client-supplied paths.
    """
    try:
        _token(job_id, _JOB_ID, "job ID")
        scope = _scope(workspace)
    except (ValueError, TypeError, OSError):
        return _bad_args()
    try:
        p = _existing_path(path)
        if p is None:
            return _missing()
        row = _Reader(p).get(job_id)
        return _missing() if row is None or not _matches(row, scope) else _public_row(row)
    except (ValueError, TypeError, OSError):
        return _blocked()


def queue_summary(path, limit=30, *, workspace=None):
    """One read transaction: exact scoped counts, recent rows and held rows.

    The output limit applies to lists, not to the underlying count. Running and
    unknown work remains held even when older than the newest completed rows.
    No path, prompt digest, profile, response body or secret is returned.
    """
    try:
        _require(type(limit) is int and 1 <= limit <= 1000, "list limit")
        scope = _scope(workspace)
    except (ValueError, TypeError, OSError):
        return _empty_summary(_bad_args())
    try:
        p = _existing_path(path)
        if p is None:
            return _empty_summary(_missing())
        counts = dict.fromkeys(_STATES, 0)
        recent, holds = [], []
        with _Reader(p)._transaction(write=False) as conn:
            for raw in conn.execute(
                    "SELECT * FROM jobs ORDER BY created_at DESC,job_id DESC"):
                row = _checked_row(raw)
                if not _matches(row, scope):
                    continue
                state = row["state"]
                counts[state] += 1
                if len(recent) < limit:
                    recent.append(_public_row(row))
                if state in ("running", "unknown") and len(holds) < limit:
                    holds.append(_public_row(row))
        total = sum(counts.values())
        unresolved = counts["running"] + counts["unknown"]
        return {"state": "ok", "dispatch": False, "counts": counts,
                "total": total, "unresolved": unresolved, "recent": recent,
                "holds": holds, "truncated": total > limit,
                "holds_truncated": unresolved > limit,
                "action": ("reconcile_holds_without_retry" if unresolved
                           else "no_unresolved_record_not_dispatch_authority")}
    except (ValueError, TypeError, OSError):
        return _empty_summary(_blocked())
