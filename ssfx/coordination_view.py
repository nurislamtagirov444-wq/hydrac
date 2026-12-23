"""Read-only COORD-01 projection for an explicitly host-validated manifest.

The caller owns manifest validation, provenance, permission and observation
timestamps. This projection neither establishes authority nor independently
verifies the manifest, a channel, an identity, a wake, or a worker launch.
Strings are inert data; downstream HTML renderers must escape them.
"""

from datetime import datetime
import re
import unicodedata


_SCHEMA = "ssfx.coordination.view.v1"
_PROJECT = "nurislamtagirov444-wq/hydrac"
_ROUND = "COORD-01"
_TOP = {
    "schema", "round", "project", "base", "policy",
    "participants", "assignments", "gate",
}
_ROW = {"id", "kind", "mailbox", "role", "weight", "transport", "schedule"}
# Pinned presentation roster, not executable assignments or worker slots.
_ROSTER = {
    "D1": ("dot", 4, 20),
    "D2": ("dot", 3, 40),
    "D3": ("dot", 2, 20),
    "D4": ("dot", 9, 20),
    "G1": ("gemini_agent", 10, None),
    "G2": ("gemini_agent", 11, None),
    "G3": ("gemini_agent", 14, None),
    "G4": ("gemini_agent", 13, None),
    "G5": ("gemini_agent", 12, None),
}
_TRANSPORT = (
    "historical_roundtrip", "awaiting_ack", "correlated_ack", "blocked",
)
_SCHEDULE = (
    "reported_event", "unknown", "reported_created",
    "reported_available", "reported_manual_only", "observed_wake",
)
_SHA = re.compile(r"[0-9a-f]{40}", re.ASCII)
_UTC = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", re.ASCII,
)


def _require(condition):
    if not condition:
        raise ValueError("invalid_coordination_projection_input")


def _timestamp(value):
    if value is None:
        return None
    _require(type(value) is str and _UTC.fullmatch(value) is not None)
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OverflowError):
        raise ValueError("invalid_coordination_projection_input") from None


def _freshness(observed_at, as_of, max_age_s):
    _require(type(max_age_s) is int and 0 <= max_age_s <= 31536000)
    observed = _timestamp(observed_at)
    now = _timestamp(as_of)
    if observed is None or now is None or observed > now:
        return "unknown"
    if (now - observed).total_seconds() > max_age_s:
        return "stale"
    return "fresh"


def _role(value):
    # The host must already have approved the public role text. Do not copy
    # arbitrary participant fields or reproduce invalid values in errors.
    _require(type(value) is str and 0 < len(value) <= 256 and value.strip())
    try:
        _require(len(value.encode("utf-8")) <= 256)
    except UnicodeError:
        raise ValueError("invalid_coordination_projection_input") from None
    _require(all(unicodedata.category(ch) not in ("Cc", "Cf", "Cs")
                 for ch in value))
    return value


def _ack_status(transport, freshness):
    if transport == "local":
        return "local"
    if transport == "historical_roundtrip":
        return "historical_roundtrip"
    if freshness != "fresh":
        return "unknown"
    if transport == "correlated_ack":
        # A manifest assertion about this round, not an independently verified
        # receipt and not proof of account, model, execution or availability.
        return "reported_current_ack"
    if transport == "awaiting_ack":
        return "pending"
    return "unknown"


def _disposition(transport, schedule, freshness):
    if transport == "blocked":
        return "blocked"
    if schedule == "reported_manual_only":
        return "manual_only"
    if transport == "awaiting_ack":
        return "pending"
    if transport == "correlated_ack" and freshness != "fresh":
        return "pending"
    return "review_only"


def project_coordination(manifest, *, host_validated=False, observed_at=None,
                         as_of=None, max_age_s=86400):
    """Project a validated COORD-01 manifest without I/O or side effects.

    host_validated=True is an explicit host assertion, not a permission
    grant. Observed/as-of timestamps are host-supplied UTC strings; none is
    generated internally. Freshness describes observation age only.
    """

    _require(host_validated is True)
    freshness = _freshness(observed_at, as_of, max_age_s)

    # Defend the presentation boundary. The separate manifest validator owns
    # assignment, event, transport authorization and source-binding semantics.
    _require(type(manifest) is dict and manifest.keys() == _TOP)
    _require(type(manifest["schema"]) is int and manifest["schema"] == 1)
    _require(manifest["round"] == _ROUND and manifest["project"] == _PROJECT)
    base = manifest["base"]
    _require(type(base) is str and _SHA.fullmatch(base) is not None)
    # The view never executes or displays assignment instructions; only bound
    # the outer shape. The host validator is responsible for their semantics.
    _require(type(manifest["assignments"]) is list and len(manifest["assignments"]) <= 16
             and type(manifest["gate"]) is str and 0 < len(manifest["gate"]) <= 1024)

    policy = manifest["policy"]
    _require(type(policy) is dict and len(policy) <= 32)
    _require(policy.get("g6") == "reserved_not_active"
             and policy.get("dispatch") is False
             and policy.get("ack_is_identity") is False
             and policy.get("unknown") == "hold_no_retry")

    participants = manifest["participants"]
    _require(type(participants) is list and len(participants) == len(_ROSTER))
    projected = {}
    for entry in participants:
        _require(type(entry) is dict and entry.keys() == _ROW)
        pid = entry["id"]
        _require(type(pid) is str and pid in _ROSTER and pid not in projected)
        kind, mailbox, weight = _ROSTER[pid]
        _require(entry["kind"] == kind
                 and type(entry["mailbox"]) is int
                 and entry["mailbox"] == mailbox)
        if weight is None:
            _require(entry["weight"] is None)
        else:
            _require(type(entry["weight"]) is int and entry["weight"] == weight)
        transport, schedule = entry["transport"], entry["schedule"]
        _require(type(transport) is str and type(schedule) is str)
        if pid == "D1":
            _require(transport == "local" and schedule == "event")
        else:
            _require(transport in _TRANSPORT and schedule in _SCHEDULE)
        projected[pid] = {
            "id": pid,
            "kind": kind,
            "mailbox": mailbox,
            "role": _role(entry["role"]),
            "planned_weight": weight,
            "transport": transport,
            "schedule": schedule,
            "ack_status": _ack_status(transport, freshness),
            # Even an event schedule and correlated ACK do not establish an
            # observed unattended wake. No such receipt is in this schema.
            "wake_status": "unknown",
            "disposition": _disposition(transport, schedule, freshness),
        }

    # Stable presentation order regardless of the input row ordering.
    rows = [projected[pid] for pid in _ROSTER]
    dots = [row for row in rows if row["kind"] == "dot"]
    summary = {
        "participant_count": len(rows),
        "dot_count": len(dots),
        "gemini_count": len(rows) - len(dots),
        # Sum of planned workload weights, not measured allocation, progress,
        # time, usage, quota, availability or active workers.
        "dot_planned_weight_total": sum(row["planned_weight"] for row in dots),
        "reported_current_ack_count": sum(
            row["ack_status"] == "reported_current_ack" for row in rows
        ),
        "historical_roundtrip_count": sum(
            row["ack_status"] == "historical_roundtrip" for row in rows
        ),
        "pending_count": sum(row["disposition"] == "pending" for row in rows),
        "blocked_count": sum(row["disposition"] == "blocked" for row in rows),
        "manual_only_count": sum(
            row["disposition"] == "manual_only" for row in rows
        ),
        # Null means not evidenced, rather than a measured zero.
        "observed_wake_count": None,
        "verified_worker_count": None,
    }
    return {
        "schema": _SCHEMA,
        "round": _ROUND,
        "project": _PROJECT,
        "source_base": base,
        "observed_at": observed_at,
        "as_of": as_of,
        "freshness": freshness,
        "rows": rows,
        "summary": summary,
        "g6": "reserved_not_active",
        "identity_verified": False,
        "actual_spawned_workers": None,
        "runtime_model": None,
        "runtime_effort": None,
        "dispatch": False,
        "authority_granted": False,
        "retry_allowed": False,
    }
