"""Offline v1 routing/authorization envelope for Relay fixtures. No authentication or I/O.

The trusted host supplies stable account subjects (not aliases), its current exact
grant and its current assignment. Re-read and evaluate them inside the transaction
that reads or mutates the protected object. This module is NOT an OAuth verifier,
MCP transport, method payload validator, receipt verifier or idempotency ledger.
Authorization for inbox permits asking for a scoped listing, not reading every
row in a queue. The caller must filter rows by subject/role before pagination.
"""
import json
import math
from dataclasses import dataclass

from ..task_protocol import ID

_FRAME_LIMIT = 65536
_MAX_INTEGER = 2**53 - 1
# A schema describes a flat routing envelope only. Revision on a write is an
# opaque precondition; the store decides whether it denotes create or update.
_READ = frozenset({"whoami", "inbox", "status"})
_QUEUE = frozenset({"whoami", "enroll", "inbox", "submit"})
_WORK = frozenset({"claim", "report.heartbeat", "report.fail", "report.result"})
_TASK_ROLES = {
    **dict.fromkeys(_WORK, "worker"),
    "report.verify": "reviewer", "report.receipt": "observer", "report.arm": "adapter",
}
_METHODS = _READ | _QUEUE | _TASK_ROLES.keys()
_ROLES = frozenset({"owner", "coordinator", "worker", "reviewer", "observer", "adapter"})


class SecurityError(ValueError):
    """Stable public code only; never echoes object IDs or supplied request data."""
    def __init__(self, code):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class HostIdentity:
    subject: str
    epoch: int
    channel: str = "member"


@dataclass(frozen=True)
class Grant:
    subject: str
    project: str
    queue: str
    role: str
    epoch: int
    revoked: bool = False


@dataclass(frozen=True)
class Assignment:
    project: str
    queue: str
    task: str
    worker: str
    observer: str
    reviewer: str
    adapter: str | None = None


def _identifier(value):
    return type(value) is str and ID.fullmatch(value) is not None


def _integer(value, floor):
    return type(value) is int and floor <= value <= _MAX_INTEGER


def _require(ok, code):
    if not ok:
        raise SecurityError(code)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, "duplicate_key")
        result[key] = value
    return result


def _bad_number(_):
    raise SecurityError("invalid_number")


def _float(token):
    number = float(token)
    _require(math.isfinite(number), "invalid_number")
    return number


def _validate(request):
    _require(type(request) is dict, "invalid_request")
    method = request.get("method")
    _require(_identifier(method) and method in _METHODS, "invalid_request")
    fields = {"v", "method", "project", "queue"}
    if method not in _QUEUE:
        fields.add("task")
    if method not in _READ:
        fields.update(("key", "version"))
    _require(request.keys() == fields, "invalid_request")
    _require(type(request["v"]) is int and request["v"] == 1, "invalid_request")
    _require(all(_identifier(request[k]) for k in fields - {"v","version"}), "invalid_request")
    if "version" in fields:
        _require(_integer(request["version"], 0), "invalid_request")


def decode_request(raw: bytes) -> dict:
    """Parse one exact UTF-8 frame and validate its versioned selectors."""
    _require(type(raw) is bytes, "invalid_frame")
    _require(len(raw) <= _FRAME_LIMIT, "frame_size")
    try:
        request = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                             parse_constant=_bad_number, parse_float=_float)
    except SecurityError:
        raise
    except (ValueError, RecursionError):
        raise SecurityError("invalid_frame") from None
    _validate(request)
    return request


def authorize(request, *, identity, grant, assignment=None) -> None:
    """Permit one operation or raise. Foreign/missing/invalid grants and objects all deny."""
    _validate(request)
    _require(type(identity) is HostIdentity and type(grant) is Grant, "denied")
    _require(_identifier(identity.subject) and identity.subject == grant.subject
             and _integer(identity.epoch, 1) and _integer(grant.epoch, 1)
             and identity.epoch == grant.epoch and grant.revoked is False
             and grant.project == request["project"] and grant.queue == request["queue"]
             and _identifier(grant.role) and grant.role in _ROLES
             and type(identity.channel) is str and identity.channel in ("member", "internal"),
             "denied")
    method, subject, role = request["method"], identity.subject, grant.role
    if method in _QUEUE:
        allowed = {"whoami": _ROLES - {"adapter"}, "enroll": ("owner",),
                   "submit": ("coordinator",), "inbox": ("coordinator","worker","reviewer")}
        _require(role in allowed[method], "denied")
        return

    a = assignment
    _require(type(a) is Assignment and
             (a.project,a.queue,a.task) == (request["project"],request["queue"],request["task"]),
             "denied")
    independent = (a.worker,a.observer,a.reviewer)
    _require(all(_identifier(s) for s in independent) and len(set(independent)) == 3, "denied")
    bindings = {"worker": a.worker, "observer": a.observer, "reviewer": a.reviewer,
                "adapter": a.adapter}
    if method == "status":
        # Owner enrollment/limit visibility is not an implicit right to see task data.
        _require(role == "coordinator" or
                 (role in ("worker","observer","reviewer") and bindings[role] == subject),
                 "denied")
        return
    _require(role == _TASK_ROLES[method] and bindings[role] == subject, "denied")
    if method in ("report.arm", "report.receipt"):
        _require(identity.channel == "internal", "denied")
    if method == "report.arm":
        _require(subject not in independent, "denied")
