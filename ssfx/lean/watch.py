"""Pure event/deadline advice. No clock reads, sends, retries or stored receipts.

The caller supplies observed times and previously inspected IDs. Repeating an
identical snapshot intentionally repeats identical advice: deduplication needs
a receipt in the *next* snapshot. A due deadline has priority and does not
consume a pending event. An inspection never implies completion or permission.
"""

_FIELDS = frozenset(("now", "last_health", "active_count", "event_id",
                     "seen_event_ids", "deadline", "stop", "unknown"))
_LAST_EPOCH = 253402300799  # 9999-12-31 23:59:59 UTC
_MAX_ACTIVE = 1_000_000
_MAX_HISTORY = 4096
_MAX_ID_BYTES = 256
_IDLE_SECONDS = 7200


def _integer(value, maximum, field):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError(f"invalid {field}")


def _event(value):
    # Reject huge strings before encoding and reject control/surrogate characters.
    if (type(value) is not str or not 1 <= len(value) <= _MAX_ID_BYTES
            or not value.isprintable() or not value.strip()
            or len(value.encode("utf-8")) > _MAX_ID_BYTES):
        raise ValueError("invalid event identifier")


def _advice(action, reason):
    return {"action": action, "reason": reason, "dispatch": False, "retry": False}


def decide(snapshot: dict) -> dict:
    """Return one advisory decision. Malformed/unbounded snapshots raise ValueError."""
    if type(snapshot) is not dict or len(snapshot) != len(_FIELDS) or snapshot.keys() != _FIELDS:
        raise ValueError("invalid watch snapshot fields")

    now, last, deadline = (snapshot[k] for k in ("now", "last_health", "deadline"))
    active, event, seen = (snapshot[k] for k in ("active_count", "event_id", "seen_event_ids"))
    _integer(now, _LAST_EPOCH, "now")
    for value, name in ((last, "last_health"), (deadline, "deadline")):
        if value is not None:
            _integer(value, _LAST_EPOCH, name)
    _integer(active, _MAX_ACTIVE, "active_count")
    if type(snapshot["stop"]) is not bool or type(snapshot["unknown"]) is not bool:
        raise ValueError("invalid stop or unknown flag")
    if type(seen) is not list or len(seen) > _MAX_HISTORY:
        raise ValueError("invalid seen event history")
    if event is not None:
        _event(event)
    for value in seen:
        _event(value)

    if snapshot["stop"]:
        return _advice("hold", "stop_requested")
    if snapshot["unknown"]:
        return _advice("hold", "unknown_state")
    if last is not None and last > now:
        return _advice("hold", "clock_rollback")
    if active and deadline is None:
        return _advice("hold", "missing_active_deadline")
    if active and now >= deadline:
        return _advice("check_deadline", "active_deadline_due")
    if event is not None and event not in seen:
        return _advice("inspect_event", "unseen_event")
    if active:
        return _advice("wait", "awaiting_active_deadline")
    if last is None or now - last >= _IDLE_SECONDS:
        return _advice("health_check", "idle_health_due")
    return _advice("wait", "idle_health_recent")
