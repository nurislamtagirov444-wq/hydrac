"""Offline Lean metrics. Bytes are not tokens or subscription usage.

Summaries count all reported activity; they cannot attest completeness, timing,
acceptance, identity or billing. The caller supplies authoritative observations.
"""
from math import isfinite

_DOTS = ("D1", "D2", "D3", "D4")
_KINDS = ("work", "handoff", "read", "review", "watchdog", "retry")
_EVENT = frozenset(("id", "task_id", "dot", "kind", "bytes", "result_accepted"))
_CONTEXT = ("dot", "account_ref", "poll_window", "unit", "reset_id")
_READING = frozenset((*_CONTEXT, "clean", "used"))


def _label(x):
    return type(x) is str and bool(x.strip()) and x == x.strip()


def _counts():
    return dict(events=0, accepted=0, known_bytes=0, unknown_bytes=0, total_bytes=0)


def _count(c, size, accepted):
    c["events"] += 1
    c["accepted"] += int(accepted)
    if size is None:
        c["unknown_bytes"] += 1  # counts observations, not missing bytes
    else:
        c["known_bytes"] += size
    c["total_bytes"] = None if c["unknown_bytes"] else c["known_bytes"]


def summarize(records: list[dict]) -> dict:
    """Count every unique event; reject ambiguous inputs instead of deduplicating."""
    if type(records) is not list:
        raise ValueError("records must be a list")
    totals, dots = _counts(), {}
    kinds = dict.fromkeys(_KINDS, 0)
    seen, accepted_tasks = set(), set()
    for r in records:
        if type(r) is not dict or set(r) != _EVENT:
            raise ValueError("invalid event schema")
        eid, task, dot, kind = (r[k] for k in ("id", "task_id", "dot", "kind"))
        size, accepted = r["bytes"], r["result_accepted"]
        if not (_label(eid) and _label(task) and dot in _DOTS and kind in _KINDS):
            raise ValueError("invalid event identity or category")
        if type(accepted) is not bool or not (size is None or type(size) is int and size >= 0):
            raise ValueError("invalid acceptance flag or byte count")
        if eid in seen:
            raise ValueError("duplicate event ID")
        seen.add(eid)
        if accepted:
            if kind != "work" or task in accepted_tasks:
                raise ValueError("acceptance requires one work event per task")
            accepted_tasks.add(task)
        if dot not in dots:
            dots[dot] = _counts()
        _count(totals, size, accepted)
        _count(dots[dot], size, accepted)
        kinds[kind] += 1
    return dict(**totals, by_dot={d:dots[d] for d in _DOTS if d in dots},
                by_kind=kinds, quota_known=False,
                units=dict(events="events", accepted="tasks", known_bytes="bytes",
                           unknown_bytes="events", total_bytes="bytes"))


def _valid_reading(r):
    if type(r) is not dict or set(r) != _READING:
        return False
    if (r["dot"] not in _DOTS or type(r["clean"]) is not bool
            or not all(_label(r[k]) for k in ("account_ref", "poll_window", "reset_id"))):
        return False
    n = r["used"]
    if r["unit"] == "tokens":
        return type(n) is int and n >= 0
    if r["unit"] == "percent":
        return (type(n) is int or (type(n) is float and isfinite(n))) and 0 <= n <= 100
    return False


def _unknown(reason):
    return dict(known=False, delta=None, unit=None, reason=reason)


def usage_delta(before: dict, after: dict) -> dict:
    """Compare two clean snapshots only. A percent difference is percentage points.

    Never convert bytes/planning points to tokens or add provider readings.
    A known difference is not evidence that the Lean system caused savings.
    """
    if not (_valid_reading(before) and _valid_reading(after)):
        return _unknown("invalid_reading")
    if not (before["clean"] and after["clean"]):
        return _unknown("dirty_window")
    for field in _CONTEXT:
        if before[field] != after[field]:
            return _unknown("different_" + field)
    if after["used"] < before["used"]:
        return _unknown("counter_decreased")
    return dict(known=True, delta=after["used"] - before["used"],
                unit=before["unit"], reason=None)
