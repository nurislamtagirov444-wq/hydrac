"""COORD-01 v1: validate public transport metadata, without I/O or dispatch.

Inputs are plain JSON values. If starting with bytes/text, use parse_document
to reject duplicate object keys before validation. SOURCE_BASE names the
source recorded by the pinned manifest. WORK_BASE pins the separate commit
containing the manifest. A source-only historical receipt is not a strict ACK.

D3: validate_manifest returns a description, not a gate verdict. Each
participant's transport/schedule is a *declaration*, not an observed wake.
validate_ack returns a prospective correlated/hold result, or raises RoundError.
The caller supplies its previously issued expectation, externally observed
repository/PR and time, explicit prior outcome, and durable ledger; do not copy these
from an ACK.
Before counting a correlated result, atomically recheck pending state/deadline
and reserve BOTH event and receipt ID in the same transaction that changes the
prior state. Store seen[event] = {"id": receipt_id, "fingerprint": fingerprint}.
Persist terminal holds in the same authoritative state store. Two readers of
the same snapshot can both validate; no exactly-once service is provided here.
An ACK id is a protocol receipt ID, not attested GitHub identity or authorship.
"""

import hashlib
import json
import math
import re


PROJECT = "nurislamtagirov444-wq/hydrac"
ROUND = "COORD-01"
SOURCE_BASE = "f1af3cd587b5f124a3b012029c7eca3a2ed49e14"
WORK_BASE = "744da1fc19370901cefb7403883159bba12ab926"

_POLICY = {
    "purpose": "transport-only evidence; no executable authority",
    "coordinator": "D1",
    "ss": "Dots, native subagents and G1–G5",
    "sk": "AI Studio only; separate authorization and quotas",
    "gemini_ordinary": "excluded",
    "g6": "reserved_not_active",
    "ack_is_identity": False,
    "unknown": "hold_no_retry",
    "dispatch": False,
}
_GATE = (
    "all 8 external logical channels correlated or explicitly blocked; "
    "observed wake or manual-only reported; no overlapping paths; "
    "exact event/base evidence; no claim unavailable participants active"
)

# ID -> (input mailbox PR, planned work weight only, descriptive role).
_ROSTER = {
    "D1": (4, 20, "coordinator, integration and CI"),
    "D2": (3, 40, "business, receipt validation and test gates"),
    "D3": (2, 20, "HQ read-only status projection"),
    "D4": (9, 20, "independent KR and evidence/monitor audit"),
    "G1": (10, None, "owner-authorized visual QA only"),
    "G2": (11, None, "public CI QA"),
    "G3": (14, None, "public evidence QA"),
    "G4": (13, None, "public architecture KR"),
    "G5": (12, None, "public official docs QA"),
}
# Exact work ownership from the manifest. No event is invented for any G seat.
_ASSIGN = {
    "D2": ("D2-COORD01", "a-D2-COORD01-20261223-2029",
           ("ssfx/coordination_round.py", "tests/test_ssfx_coordination_round.py")),
    "D3": ("D3-COORD01", "a-D3-COORD01-20261223-2029",
           ("ssfx/coordination_view.py", "tests/test_ssfx_coordination_view.py")),
    "D4": ("D4-COORD01", "a-D4-COORD01-20261223-2029",
           ("research/COORD_01_ACCEPTANCE.md",)),
}

_EXTERNAL_TRANSPORT = {"historical_roundtrip", "awaiting_ack", "correlated_ack", "blocked"}
_EXTERNAL_SCHEDULE = {"reported_event", "reported_created", "reported_available",
                      "unknown", "reported_manual_only", "observed_wake"}
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,255}\Z", re.ASCII)
_DIGEST = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)


class RoundError(ValueError):
    """Rejected input. code is a stable machine-readable reason."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _need(condition, code):
    if not condition:
        raise RoundError(code)


def parse_document(raw):
    """Decode JSON with duplicate-member and non-finite-literal rejection."""
    def object_pairs(pairs):
        obj = {}
        for key, value in pairs:
            _need(key not in obj, "duplicate_key")
            obj[key] = value
        return obj

    def bad_number(_):
        raise RoundError("bad_json")

    def finite_float(value):
        number = float(value)
        _need(math.isfinite(number), "bad_json")
        return number

    _need(type(raw) in (str, bytes), "bad_json")
    try:
        return json.loads(raw, object_pairs_hook=object_pairs, parse_constant=bad_number,
                          parse_float=finite_float)
    except RoundError:
        raise
    except (ValueError, RecursionError):
        raise RoundError("bad_json") from None


def _keys(obj, fields, code):
    _need(type(obj) is dict and obj.keys() == set(fields), code)


def _token(value, code):
    _need(type(value) is str and _TOKEN.fullmatch(value) is not None, code)


def _one(value, members, code):
    _need(type(value) is str and value in members, code)


def _same(actual, expected, code):
    # In Python 0 == False and True == 1, but these have different JSON types.
    _need(type(actual) is type(expected) and actual == expected, code)


def _flags():
    return {"dispatch": False, "authority": False, "identity_attested": False,
            "wake_verified": False, "retry_allowed": False}


def validate_manifest(manifest, *, expected_base):
    """Validate this pinned round, returning a fresh, non-authorizing summary."""
    _keys(manifest, ("schema", "round", "project", "base", "policy",
                     "participants", "assignments", "gate"), "manifest_schema")
    for field, literal in (("schema", 1), ("round", ROUND), ("project", PROJECT),
                           ("base", SOURCE_BASE), ("gate", _GATE)):
        _same(manifest[field], literal, "manifest_" + field)
    _same(expected_base, SOURCE_BASE, "expected_base")
    policy = manifest["policy"]
    _keys(policy, _POLICY, "policy_schema")
    for key, literal in _POLICY.items():
        _same(policy[key], literal, "policy_value")

    rows = manifest["participants"]
    _need(type(rows) is list and len(rows) == len(_ROSTER), "roster_size")
    participants = {}
    weights = {}
    mailboxes = set()
    for row in rows:
        _keys(row, ("id", "kind", "role", "mailbox", "weight", "transport",
                    "schedule"), "participant_schema")
        seat = row["id"]
        _one(seat, _ROSTER, "participant_id")
        _need(seat not in participants, "duplicate_participant")
        mailbox, weight, role = _ROSTER[seat]
        _same(row["kind"], "dot" if weight is not None else "gemini_agent", "kind")
        _same(row["role"], role, "role")
        _same(row["mailbox"], mailbox, "mailbox")
        _same(row["weight"], weight, "weight")
        _need(mailbox not in mailboxes, "duplicate_mailbox")
        mailboxes.add(mailbox)
        if weight is not None:
            weights[seat] = weight
        if seat == "D1":
            _same(row["transport"], "local", "transport")
            _same(row["schedule"], "event", "schedule")
        else:
            _one(row["transport"], _EXTERNAL_TRANSPORT, "transport")
            _one(row["schedule"], _EXTERNAL_SCHEDULE, "schedule")
        participants[seat] = {"mailbox": mailbox, "declared_transport": row["transport"],
                              "declared_schedule": row["schedule"]}

    rows = manifest["assignments"]
    _need(type(rows) is list and len(rows) == len(_ASSIGN), "assignment_count")
    assignees, ids, events, occupied = set(), set(), set(), set()
    for row in rows:
        _keys(row, ("id", "assignee", "event", "owned_paths"), "assignment_schema")
        seat = row["assignee"]
        _one(seat, _ASSIGN, "assignee")
        aid, event, owned = _ASSIGN[seat]
        _same(row["id"], aid, "assignment_id")
        _same(row["event"], event, "assignment_event")
        _need(seat not in assignees and aid not in ids and event not in events,
              "duplicate_assignment")
        assignees.add(seat)
        ids.add(aid)
        events.add(event)
        paths = row["owned_paths"]
        # Exact filename membership precedes any case folding or interpretation.
        # This also rules out absolute paths, traversal, globbing and aliases.
        _need(type(paths) is list and len(paths) == len(owned), "owned_paths")
        for path in paths:
            _one(path, owned, "owned_path")
            parts = tuple(path.casefold().split("/"))
            _need(not any(parts[:len(other)] == other or other[:len(parts)] == parts
                          for other in occupied), "overlapping_paths")
            occupied.add(parts)

    return {"round": ROUND, "project": PROJECT, "base": SOURCE_BASE,
            "participant_count": len(participants), "assignment_count": len(assignees),
            "participants": participants, "weights": weights, **_flags()}


def _check_seen(seen, event, receipt_id, fingerprint):
    """Caller ledger is per project/round, with a unique event and receipt ID."""
    _need(type(seen) is dict, "seen_schema")
    ids = set()
    for key, record in seen.items():
        _token(key, "seen_event")
        _keys(record, ("id", "fingerprint"), "seen_record")
        rid, fp = record["id"], record["fingerprint"]
        _token(rid, "seen_id")
        _need(type(fp) is str and _DIGEST.fullmatch(fp) is not None, "seen_fingerprint")
        _need(rid not in ids, "seen_conflict")
        ids.add(rid)
    if event in seen:
        saved = seen[event]
        if saved["id"] == receipt_id and saved["fingerprint"] == fingerprint:
            raise RoundError("duplicate")
        raise RoundError("conflict")
    _need(receipt_id not in ids, "conflict")


def validate_ack(manifest, ack, *, expected_base, expected_work_base,
                 expected_event, expected_challenge, participant, observed_project,
                 observed_pr, deadline, now, seen, prior_outcome):
    """Match one structured transport receipt against independently supplied facts.

    For D2-D4 the expected event must also match its pinned assignment. No G
    seat has such an assignment: a G probe requires a separately issued event
    and challenge. Neither a roster entry nor a historical ACK creates one.
    Both source and work bases must be exact and present; historical receipts
    missing work_base cannot satisfy strict correlation. prior_outcome is the
    current caller-authoritative state, not an optional default. Times are
    nonnegative Unix seconds; the deadline is exclusive. The return
    contains no challenge, raw body, author or instructions for side effects.
    """
    validate_manifest(manifest, expected_base=expected_base)
    _same(expected_work_base, WORK_BASE, "expected_work_base")
    _one(participant, _ROSTER, "expected_participant")
    _need(participant != "D1", "expected_participant")
    _same(observed_project, PROJECT, "observed_project")
    reply_pr = _ROSTER["D1"][0]
    _same(observed_pr, reply_pr, "observed_pr")
    _token(expected_event, "expected_event")
    _token(expected_challenge, "expected_challenge")
    if participant in _ASSIGN:
        _same(expected_event, _ASSIGN[participant][1], "expected_event")
    else:
        _need(all(expected_event != spec[1] for spec in _ASSIGN.values()), "expected_event")
    _need(type(now) is int and now >= 0 and type(deadline) is int and deadline >= 0,
          "clock")
    _one(prior_outcome, ("pending", "unknown", "expired", "blocked", "cancelled",
                         "revoked", "correlated"), "prior_outcome")

    _keys(ack, ("id", "event", "challenge", "base", "work_base", "participant",
                "mailbox", "reply_pr", "outcome"), "ack_schema")
    _token(ack["id"], "receipt_id")
    for field, expected in (("event", expected_event), ("challenge", expected_challenge),
                            ("base", expected_base), ("work_base", expected_work_base),
                            ("participant", participant),
                            ("mailbox", _ROSTER[participant][0]), ("reply_pr", reply_pr)):
        _same(ack[field], expected, "ack_" + field)
    _one(ack["outcome"], ("ack", "unknown"), "ack_outcome")
    canonical = json.dumps(ack, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    fp = hashlib.sha256(canonical.encode("ascii")).hexdigest()
    _check_seen(seen, expected_event, ack["id"], fp)
    _need(prior_outcome != "correlated", "duplicate")
    if prior_outcome != "pending":
        status, reason = "hold", prior_outcome
    elif now >= deadline:
        status, reason = "hold", "expired"
    elif ack["outcome"] == "unknown":
        status, reason = "hold", "unknown"
    else:
        status, reason = "correlated", "matched"
    return {"round": ROUND, "project": PROJECT, "base": SOURCE_BASE,
            "work_base": WORK_BASE, "event": expected_event, "participant": participant,
            "mailbox": _ROSTER[participant][0], "reply_pr": observed_pr,
            "status": status, "reason": reason, "evidence_kind": "transport_only",
            "receipt_id": ack["id"], "fingerprint": fp, **_flags()}
