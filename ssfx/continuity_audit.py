"""Read-only continuity projection; host assertions are not independent verification.

No execution or tests were performed while preparing this module.
A revision binds the supplied journal snapshot, not an operation spec_rev.
Trusted exporters must independently reconcile original task, operation,
route and specification before supplying sanitized recovery rows.
"""

from datetime import datetime
import re

from .hq_cli import journal_rows, source
from .team_policy import PLANNED_SLOTS


_CHECK_KEYS = frozenset(("task", "ref", "revision", "checked_at", "status"))
_RECOVERY_KEYS = frozenset((
    "task", "operation_id", "revision", "checked_at", "relay_state", "watchdog_state",
))
_CHECK_CLASS = {
    "verified": "host_verified",
    "unverified": "reported_unverified",
    "blocked": "blocked",
    "unknown": "unknown",
}
_RELAY = ("claimed", "delivered", "observed", "unknown", "definitive_non_execution")
_WATCHDOG = ("pending", "authorized", "reported", "observed", "blocked", "unknown")
_OPERATION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", re.ASCII)


def _records(value, keys, limit):
    if value is None:
        return ()
    if type(value) is not list or len(value) > limit:
        raise ValueError("invalid_record_list")
    for record in value:
        if type(record) is not dict or len(record) != len(keys) or record.keys() != keys:
            raise ValueError("invalid_record_fields")
    return value


def _snapshot(revision, stamp):
    if type(revision) is not str or len(revision) != 40:
        raise ValueError("invalid_revision")
    if type(stamp) is not str or len(stamp) != 20:
        raise ValueError("invalid_utc_timestamp")
    try:
        metadata = source(revision, stamp)
        instant = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, KeyError, TypeError, OverflowError):
        raise ValueError("invalid_revision_or_utc_timestamp") from None
    return metadata, instant


def _stale(record, revision, now, max_age_s):
    _, checked = _snapshot(record["revision"], record["checked_at"])
    if checked > now:
        raise ValueError("future_checked_at")
    return record["revision"] != revision or (now - checked).total_seconds() > max_age_s


def _task(record, known):
    number = record["task"]
    if type(number) is not int or number not in known:
        raise ValueError("unknown_or_invalid_task")
    return number


def _state(value, allowed):
    if value is not None and (type(value) is not str or value not in allowed):
        raise ValueError("invalid_recovery_state")
    return value


def project_audit(journal, *, revision, observed_at, evidence_checks=None,
                  recoveries=None, max_age_s=86400):
    """Project one supplied journal revision; never dispatch, retry, or read a store."""
    if type(max_age_s) is not int or not 0 <= max_age_s <= 31536000:
        raise ValueError("invalid_max_age_s")
    metadata, now = _snapshot(revision, observed_at)
    try:
        tasks, next_unreported = journal_rows(journal)
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError,
            RecursionError, UnicodeError):
        raise ValueError("invalid_journal") from None

    known = {row["number"] for row in tasks}
    occurrences = []
    owners = {}
    for row in tasks:
        for ref in row["evidence"]:
            occurrences.append((row["number"], ref))
            owners.setdefault(ref, []).append(row["number"])
    valid_pairs = set(occurrences)

    supplied = {}
    for check in _records(evidence_checks, _CHECK_KEYS, len(valid_pairs)):
        number = _task(check, known)
        ref, status = check["ref"], check["status"]
        if type(ref) is not str or len(ref) > 2048 or (number, ref) not in valid_pairs:
            raise ValueError("unbound_evidence_ref")
        if type(status) is not str or status not in _CHECK_CLASS:
            raise ValueError("invalid_evidence_status")
        pair = number, ref
        if pair in supplied:
            raise ValueError("duplicate_evidence_check")
        stale = _stale(check, revision, now, max_age_s)
        classification = _CHECK_CLASS[status]
        if stale and status not in ("unknown", "blocked"):
            classification = "stale"
        supplied[pair] = {
            "task": number, "ref": ref, "revision": check["revision"],
            "checked_at": check["checked_at"], "status": status, "stale": stale,
            "classification": classification,
        }

    evidence_rows = []
    for pair in occurrences:
        if pair in supplied:
            evidence_rows.append(supplied[pair].copy())
        else:
            evidence_rows.append({
                "task": pair[0], "ref": pair[1], "revision": None, "checked_at": None,
                "status": None, "stale": False, "classification": "reported_only",
            })

    operations = set()
    recovery_rows = []
    for recovery in _records(recoveries, _RECOVERY_KEYS, 4096):
        number = _task(recovery, known)
        op = recovery["operation_id"]
        if type(op) is not str or not _OPERATION.fullmatch(op):
            raise ValueError("invalid_operation_id")
        if op in operations:
            raise ValueError("duplicate_operation_id")
        operations.add(op)
        stale = _stale(recovery, revision, now, max_age_s)
        relay = _state(recovery["relay_state"], _RELAY)
        watchdog = _state(recovery["watchdog_state"], _WATCHDOG)
        # A missing receipt is not evidence of non-execution. A conflicting
        # terminal claim also needs original-operation reconciliation.
        conflict = relay == "definitive_non_execution" and watchdog == "observed"
        if relay in ("unknown", "claimed") or watchdog == "unknown" or conflict:
            recommendation = "hold_unknown"
        elif watchdog == "blocked":
            recommendation = "hold_blocked"
        elif relay not in ("observed", "definitive_non_execution") and watchdog != "observed":
            # A delivered transport receipt alone is not a terminal outcome.
            # Missing records and pending, authorized or reported states
            # remain unresolved, even if the snapshot is also stale.
            recommendation = "hold_unknown"
        elif stale:
            recommendation = "hold_stale"
        else:
            recommendation = "review_only"
        recovery_rows.append({
            "task": number, "operation_id": op, "revision": recovery["revision"],
            "checked_at": recovery["checked_at"], "relay_state": relay,
            "watchdog_state": watchdog, "stale": stale, "conflict": conflict,
            "recommendation": recommendation, "retry_allowed": False,
        })

    evidence_counts = dict.fromkeys((*_CHECK_CLASS.values(), "stale", "reported_only"), 0)
    recovery_counts = dict.fromkeys(("hold_unknown", "hold_blocked", "hold_stale", "review_only"), 0)
    for row in evidence_rows:
        evidence_counts[row["classification"]] += 1
    for row in recovery_rows:
        recovery_counts[row["recommendation"]] += 1
    return {
        "schema": "ssfx.continuity.audit.v1",
        "source": metadata,
        "summary": {
            "task_count": len(tasks), "reported_count": sum(row["reported"] for row in tasks),
            "next_unreported": next_unreported, "distinct_checks": len(supplied),
            "evidence_occurrences": len(evidence_rows), "evidence_by_class": evidence_counts,
            "stale_evidence_occurrences": sum(row["stale"] for row in evidence_rows),
            "recoveries_by_recommendation": recovery_counts,
            "stale_recoveries": sum(row["stale"] for row in recovery_rows),
            "recovery_conflicts": sum(row["conflict"] for row in recovery_rows),
        },
        "tasks": tasks, "evidence_checks": evidence_rows, "recoveries": recovery_rows,
        "duplicate_evidence_refs": {ref: ids for ref, ids in owners.items() if len(ids) > 1},
        "planned_workers": len(PLANNED_SLOTS), "verified_live_workers": None,
        "dispatch": False, "authority_granted": False, "retry_allowed": False,
    }
