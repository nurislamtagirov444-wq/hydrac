"""Pure validation of a pinned GitHub assignment, READY and RESULT chain.

The host supplies authoritative, immutable observations and retains responsibility
for immediate reads, STOP checks, durable claims, tombstones and atomic CAS.
Successful validation grants no authority, identity, dispatch or retry rights.

Local bounds and format assumptions:
- Source is a Git commit pin. Git pins use 40 lowercase hexadecimal characters.
- SHA-256 digests use 64 lowercase hexadecimal characters.
- Tokens contain 1-128 ASCII characters, starting with an alphanumeric.
- Repository owner and name lengths are bounded at 39 and 100 characters.
- IDs, PR numbers and Unix timestamps fit signed 64-bit nonnegative integers.
- Each occupied namespace contains at most 4096 unique entries.
"""

import re


_MAX_INTEGER = (1 << 63) - 1
_MAX_OCCUPIED = 4096

_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_REPO = re.compile(
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?"
    r"/[A-Za-z0-9_.-]{1,100}"
)
_GIT = re.compile(r"[0-9a-f]{40}")
_DIGEST = re.compile(r"[0-9a-f]{64}")

_JOURNAL = ("journal_commit", "journal_blob", "active_record_blob")
_SHARED = (
    "repo",
    "intent",
    "actor",
    "source",
    "manifest_commit",
    "manifest_blob",
    "scope_sha256",
)
_EVENTS = ("assignment_event", "early_event", "result_event")
_CHALLENGES = (
    "assignment_challenge",
    "early_challenge",
    "result_challenge",
)
_AUTH = _SHARED + _EVENTS + _CHALLENGES + (
    "mailbox_pr",
    "reply_pr",
    "expires_at",
)
_PLAN = ("auth",) + _JOURNAL
_OBSERVED = _PLAN + (
    "repo",
    "ref",
    "head_before",
    "head_after",
    "observed_at",
    "stopped",
    "revoked",
)
_COMMENT = _SHARED + _JOURNAL + (
    "pr",
    "id",
    "created_at",
    "updated_at",
    "phase",
    "event",
    "challenge",
    "early_id",
    "body_sha256",
)
_PREFLIGHTS = ("assignment", "ready", "start")
_OCCUPIED = ("intents", "events", "challenges", "comment_ids")

_PHASES = {
    "ASSIGN": ("assignment", "mailbox_pr"),
    "READY": ("early", "reply_pr"),
    "RESULT": ("result", "reply_pr"),
}


def _shape(value, fields, code):
    """Check keys before any lookup or comparison of nested values."""
    if type(value) is not dict or len(value) != len(fields):
        raise ValueError(code)
    for key in value:
        if type(key) is not str or key not in fields:
            raise ValueError(code)


def _text(value, pattern, code):
    if type(value) is not str or pattern.fullmatch(value) is None:
        raise ValueError(code)


def _number(value, code, minimum=0):
    if type(value) is not int or not minimum <= value <= _MAX_INTEGER:
        raise ValueError(code)
    return value


def _same(actual, expected, code):
    """Expected values must already be validated built-in scalars."""
    if type(actual) is not type(expected) or actual != expected:
        raise ValueError(code)


def _bind(actual, expected, fields):
    for field in fields:
        _same(actual[field], expected[field], "mismatch_" + field)


def _context(plan, as_of, high_water):
    _shape(plan, _PLAN, "invalid_plan_shape")
    auth = plan["auth"]
    _shape(auth, _AUTH, "invalid_auth_shape")

    for field in _JOURNAL:
        _text(plan[field], _GIT, "invalid_" + field)

    _text(auth["repo"], _REPO, "invalid_repo")
    owner, name = auth["repo"].split("/")
    if "--" in owner or name in (".", ".."):
        raise ValueError("invalid_repo")

    for field in ("intent", "actor") + _EVENTS + _CHALLENGES:
        _text(auth[field], _TOKEN, "invalid_" + field)

    for field in ("source", "manifest_commit", "manifest_blob"):
        _text(auth[field], _GIT, "invalid_" + field)

    _text(auth["scope_sha256"], _DIGEST, "invalid_scope_sha256")
    _number(auth["mailbox_pr"], "invalid_mailbox_pr", 1)
    _number(auth["reply_pr"], "invalid_reply_pr", 1)
    _number(auth["expires_at"], "invalid_expires_at")

    if len({auth[field] for field in _EVENTS}) != len(_EVENTS):
        raise ValueError("duplicate_event")
    if len({auth[field] for field in _CHALLENGES}) != len(_CHALLENGES):
        raise ValueError("duplicate_challenge")

    _number(as_of, "invalid_as_of")
    _number(high_water, "invalid_high_water")
    if as_of < high_water:
        raise ValueError("clock_rollback")
    if as_of >= auth["expires_at"]:
        raise ValueError("expired")

    return auth


def _read(plan, observed, earliest, latest):
    """Validate a host observation within its own historical phase window."""
    _shape(observed, _OBSERVED, "invalid_observation_shape")
    _shape(observed["auth"], _AUTH, "invalid_observed_auth_shape")

    _same(observed["repo"], plan["auth"]["repo"], "mismatch_repo")
    _same(observed["ref"], "ssfx-current", "mismatch_ref")
    _same(observed["head_before"], plan["journal_commit"], "head_before_changed")
    _same(observed["head_after"], plan["journal_commit"], "head_after_changed")
    _bind(observed, plan, _JOURNAL)
    _bind(observed["auth"], plan["auth"], _AUTH)

    if observed["stopped"] is not False:
        raise ValueError("stopped_or_invalid")
    if observed["revoked"] is not False:
        raise ValueError("revoked_or_invalid")

    timestamp = _number(observed["observed_at"], "invalid_observed_at")
    if not earliest <= timestamp <= latest:
        raise ValueError("observation_out_of_window")


def _comment(plan, comment, phase, early_id=None):
    _shape(comment, _COMMENT, "invalid_comment_shape")
    auth = plan["auth"]
    slot, pr_field = _PHASES[phase]

    _bind(comment, auth, _SHARED)
    _bind(comment, plan, _JOURNAL)
    _same(comment["phase"], phase, "mismatch_phase")
    _same(comment["pr"], auth[pr_field], "mismatch_pr")
    _same(comment["event"], auth[slot + "_event"], "mismatch_event")
    _same(
        comment["challenge"],
        auth[slot + "_challenge"],
        "mismatch_challenge",
    )
    _same(comment["early_id"], early_id, "mismatch_early_id")

    _number(comment["id"], "invalid_comment_id", 1)
    created = _number(comment["created_at"], "invalid_created_at")
    _same(comment["updated_at"], created, "edited_or_invalid_timestamp")
    _text(comment["body_sha256"], _DIGEST, "invalid_body_sha256")
    return created


def _check_occupied(auth, comment_ids, occupied):
    _shape(occupied, _OCCUPIED, "invalid_occupied_shape")
    candidates = {
        "intents": (auth["intent"],),
        "events": tuple(auth[field] for field in _EVENTS),
        "challenges": tuple(auth[field] for field in _CHALLENGES),
        "comment_ids": comment_ids,
    }

    for category in _OCCUPIED:
        entries = occupied[category]
        if type(entries) is not list and type(entries) is not tuple:
            raise ValueError("invalid_occupied_sequence")
        if len(entries) > _MAX_OCCUPIED:
            raise ValueError("occupied_limit_exceeded")

        seen = set()
        for entry in entries:
            if category == "comment_ids":
                _number(entry, "invalid_occupied_comment_id", 1)
            else:
                _text(entry, _TOKEN, "invalid_occupied_token")

            if entry in seen:
                raise ValueError("duplicate_occupied_" + category)
            if entry in candidates[category]:
                raise ValueError("occupied_" + category)
            seen.add(entry)


def _decision(status):
    return {
        "status": status,
        "authority_granted": False,
        "dispatch": False,
        "independent_identity": False,
        "retry_allowed": False,
    }


def validate_preflight(plan, observed, *, as_of, high_water):
    """Validate the current pinned authorization record and host observation."""
    _context(plan, as_of, high_water)
    _read(plan, observed, 0, as_of)
    return _decision("ready")


def validate_chain(
    plan,
    original,
    early,
    result,
    *,
    preflights,
    started_at,
    as_of,
    high_water,
    prior_outcome,
    occupied,
):
    """Correlate three immutable receipts against a pending, pinned intent.

    Historical observations are checked at their respective phase boundaries.
    The trusted global high-water mark applies to the final evaluation clock.
    A caller must preserve prior outcomes and rejected observations durably.
    """
    auth = _context(plan, as_of, high_water)
    _same(prior_outcome, "pending", "prior_outcome_not_pending")
    _shape(preflights, _PREFLIGHTS, "invalid_preflights_shape")
    _number(started_at, "invalid_started_at")

    assigned = _comment(plan, original, "ASSIGN")
    ready = _comment(plan, early, "READY")
    finished = _comment(plan, result, "RESULT", early["id"])

    comment_ids = (original["id"], early["id"], result["id"])
    if len(set(comment_ids)) != 3:
        raise ValueError("duplicate_comment_id")

    if not assigned < ready < finished:
        raise ValueError("invalid_comment_order")
    if not ready <= started_at <= finished <= as_of:
        raise ValueError("invalid_execution_window")

    _read(plan, preflights["assignment"], 0, assigned)
    _read(plan, preflights["ready"], assigned, ready)
    _read(plan, preflights["start"], ready, started_at)

    _check_occupied(auth, comment_ids, occupied)
    return _decision("correlated")
