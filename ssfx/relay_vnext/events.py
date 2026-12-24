"""Notification-only fixture policy. No sockets, callbacks to providers, or task actions.

Binding is the caller's *current trusted ledger projection* at the decision
point, including a live subscription, matching assignment/filter, and effective
rights. An earlier Binding is not authority to dispatch. The caller must supply
its endpoint-specific raw HMAC key; this module neither creates nor stores keys.

The bounded wire profile uses the Standard Webhooks v1 symmetric byte framing
and only a canonical four-field fixture pointer. No endpoint challenge, OAuth,
subscription service, ACK, task execution, or agent wakeup is implemented.
"""
import base64
from dataclasses import dataclass
import hmac
import json
import re


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_:-]{0,95}", re.ASCII)
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}", re.ASCII)
_DIGEST = re.compile(r"[0-9a-f]{64}", re.ASCII)
_STAMP = re.compile(r"(?:0|[1-9][0-9]{0,11})", re.ASCII)
_TAG = re.compile(r"v1,[A-Za-z0-9+/]{43}=", re.ASCII)
_HEADERS = frozenset({"webhook-id", "webhook-timestamp", "webhook-signature"})
_MAX_BODY = 1024
_MAX_TIME = 999_999_999_999
_MAX_SKEW = 300
_MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class Pointer:
    task_id: str
    revision: int
    digest: str
    event_id: str


@dataclass(frozen=True)
class Binding:
    pointer: Pointer
    recipient: str
    created_at: int
    expires_at: int
    active: bool = True


def _check(condition, reason):
    if not condition:
        raise ValueError(reason)


def _matches(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


def _clock(value):
    return type(value) is int and 0 <= value <= _MAX_TIME


def encode_pointer(pointer):
    """The signed payload contains no prompt, route, recipient, or authority."""
    _check(type(pointer) is Pointer and _matches(_ID, pointer.event_id)
           and _matches(_LABEL, pointer.task_id) and _matches(_DIGEST, pointer.digest)
           and type(pointer.revision) is int and 1 <= pointer.revision <= 2**53 - 1,
           "invalid_pointer")
    return json.dumps({"task_id": pointer.task_id, "revision": pointer.revision,
                       "digest": pointer.digest, "event_id": pointer.event_id},
                      separators=(",", ":"), sort_keys=True).encode("ascii")


def _live(binding, now):
    _check(type(binding) is Binding and binding.active is True
           and _matches(_LABEL, binding.recipient) and _clock(now)
           and _clock(binding.created_at) and _clock(binding.expires_at)
           and binding.created_at <= now < binding.expires_at, "inactive_binding")
    return encode_pointer(binding.pointer)


def _wire(raw, key):
    _check(type(raw) is bytes and 0 < len(raw) <= _MAX_BODY, "invalid_body")
    _check(type(key) is bytes and 32 <= len(key) <= 64, "invalid_fixture_key")


def _tag(raw, key, event_id, stamp):
    message = event_id.encode("ascii") + b"." + stamp.encode("ascii") + b"." + raw
    return "v1," + base64.b64encode(hmac.digest(key, message, "sha256")).decode("ascii")


def sign_event(binding, raw, key, *, now):
    """Re-sign the same authorized bytes/ID for a new attempt timestamp."""
    expected = _live(binding, now)
    _wire(raw, key)
    _check(raw == expected, "pointer_mismatch")
    eid, stamp = binding.pointer.event_id, str(now)
    return {"webhook-id": eid, "webhook-timestamp": stamp,
            "webhook-signature": _tag(raw, key, eid, stamp)}


def _header_view(headers):
    # Caller extracts these three fields without folding duplicate wire headers.
    _check(type(headers) is dict and len(headers) == 3, "invalid_headers")
    out = {}
    for k, v in headers.items():
        _check(type(k) is str and len(k) <= 24 and k.isascii()
               and type(v) is str and 0 < len(v) <= 512 and v.isascii(), "invalid_headers")
        k = k.lower()
        _check(k in _HEADERS and k not in out, "invalid_headers")
        out[k] = v
    return out


def verify_event(binding, raw, headers, key, *, now, reserve_seen):
    """Return only an inert pointer. Atomic reserve_seen(event_id) must return True.

    The caller owns its single ledger: reserve once in the current subscription
    scope, with a durable unique event ID and a fresh authority check; duplicates,
    unavailable state, and unknown outcomes never authorize work.
    """
    expected = _live(binding, now)
    _wire(raw, key)
    meta = _header_view(headers)
    eid, stamp = meta["webhook-id"], meta["webhook-timestamp"]
    _check(eid == binding.pointer.event_id and _matches(_STAMP, stamp), "invalid_metadata")
    issued = int(stamp)
    _check(binding.created_at <= issued < binding.expires_at
           and abs(now - issued) <= _MAX_SKEW, "invalid_timestamp")
    tags = meta["webhook-signature"].split(" ")
    _check(1 <= len(tags) <= 8 and all(_matches(_TAG, tag) for tag in tags), "invalid_signature")
    correct = _tag(raw, key, eid, stamp)
    _check(any(hmac.compare_digest(correct, tag) for tag in tags), "invalid_signature")
    # Match the entire authorized wire representation: extra, duplicate, malformed
    # or oversized fields and alternate encodings cannot enter replay bookkeeping.
    _check(raw == expected, "pointer_mismatch")
    _check(callable(reserve_seen), "replay_store_unavailable")
    try:
        inserted = reserve_seen(eid)
    except Exception:
        raise ValueError("replay_store_unavailable") from None
    _check(inserted is True, "duplicate_or_unconfirmed")
    return binding.pointer


def delivery_outcome(status, attempt):
    """Classify a completed fixture notification attempt, not an execution.

    attempt is the trusted ledger's 1-based send ordinal, never reset on retry.
    A retry decision requires reloading the same active binding before signing.
    No redirect following, waiting, sending, or ACK mutation takes place here.
    """
    _check(type(attempt) is int and 1 <= attempt <= _MAX_ATTEMPTS, "invalid_attempt")
    _check(status is None or (type(status) is int and 100 <= status <= 599), "invalid_status")
    if status is not None and 200 <= status <= 299:
        return "http_received"
    transient = status is None or status in (408, 429) or 500 <= status <= 599
    if transient and attempt < _MAX_ATTEMPTS:
        return "retry_same_event"
    return "stop"


def fallback_decision(binding, candidate, recipient, *, now, ledger_pending, approved,
                      previously_sent):
    """No mutation or send. Authorize only the same notification between +60/+300s.

    Caller's outbox must atomically recheck current rights, pause, absence of ACK
    and the fallback reservation before acting; approved refers to this exact
    fallback route, recipient, and event. A deadline miss is not a new task.
    """
    try:
        expected = _live(binding, now)
        match = encode_pointer(candidate) == expected
    except ValueError:
        return "stop"
    if (not match or not _matches(_LABEL, recipient) or recipient != binding.recipient
            or ledger_pending is not True or previously_sent is not False):
        return "stop"
    age = now - binding.created_at
    if age < 60:
        return "wait"
    if age > 300:
        return "deadline_missed"
    if approved is not True:
        return "no_approved_fallback"
    return "notify_same_event"
