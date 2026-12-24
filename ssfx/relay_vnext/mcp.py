"""Stateless 2026-07-28 MCP fixture facade; no server or external execution.

The test host supplies a fictional HostIdentity obtained outside the frame.
This narrow parser is not transport, OAuth, account connection, entitlement,
event subscription, dispatch or proof of a real model run. Only the local
FixtureService's three public fixture operations are reachable. Authorization,
idempotency and state predicates remain in the service's transaction.
"""
import json
import math
import re

from .security import HostIdentity, SecurityError


PROTOCOL_VERSION = "2026-07-28"
MAX_FRAME = 65536
_MAX_INTEGER = 2**53 - 1
_PREFIX = "io.modelcontextprotocol/"
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", re.ASCII)
_RPC_ID = re.compile(r"[A-Za-z0-9._:-]{1,96}", re.ASCII)
_SHA = re.compile(r"[0-9a-f]{64}", re.ASCII)
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", re.ASCII)
_STATES = ("QUEUED", "CLAIMED", "UNKNOWN", "RELEASED", "CONFLICT")
_HELD = frozenset(("CLAIMED", "UNKNOWN", "CONFLICT"))
_SPENT = frozenset(("UNKNOWN", "RELEASED", "CONFLICT"))
_SCOPE = ("project", "queue")
_WRITE = ("key", "version")
_SUBMIT_PAYLOAD = ("approval_id", "task_id", "recipient", "digest")
_TOOLS = {
    "relay_submit": ("submit", _SCOPE + _WRITE + _SUBMIT_PAYLOAD,
                     "Queue an already seeded synthetic fixture intent. Does not launch anything."),
    "relay_claim": ("claim", _SCOPE + ("task",) + _WRITE,
                    "Reserve your assigned local fixture slot. No external start."),
    "relay_status": ("status", _SCOPE + ("task",),
                     "Read an authorized local fixture task snapshot. Not a real run status."),
}
_RPC_ERRORS = {
    -32700: "Parse error",
    -32600: "Invalid request",
    -32601: "Method not found",
    -32602: "Invalid params",
    -32603: "Internal error",
    -32002: "Access unavailable",
    -32022: "Unsupported protocol version",
}
_TOOL_ERRORS = {
    "denied": "Access denied or object unavailable.",
    "idempotency_conflict": "Request key already used with different data.",
    "version_conflict": "Fixture revision conflict.",
    "state_conflict": "Fixture state conflict.",
    "invalid_payload": "Invalid fixture input.",
    "invalid_request": "Invalid fixture input.",
    "unsupported": "Fixture operation unsupported.",
}


class _Fault(Exception):
    def __init__(self, code):
        self.code = code


def _check(condition, code=-32602):
    if not condition:
        raise _Fault(code)


def _identifier(value):
    return type(value) is str and _ID.fullmatch(value) is not None


def _int(value, minimum=0):
    return type(value) is int and minimum <= value <= _MAX_INTEGER


def _rpc_id(value):
    return ((type(value) is int and -_MAX_INTEGER <= value <= _MAX_INTEGER)
            or (type(value) is str and _RPC_ID.fullmatch(value) is not None))


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        _check(key not in result, -32600)
        result[key] = value
    return result


def _nonfinite(_):
    raise _Fault(-32700)


def _float(token):
    number = float(token)
    _check(math.isfinite(number), -32700)
    return number


def _encode(obj):
    return json.dumps(obj, ensure_ascii=True, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("ascii")


def _error(rid, code):
    error = {"code": code, "message": _RPC_ERRORS[code]}
    if code == -32022:
        error["data"] = {"supported": [PROTOCOL_VERSION]}
    return _encode({"jsonrpc": "2.0", "id": rid, "error": error})


def _result(rid, value):
    body = dict(value, resultType="complete", _meta={
        _PREFIX + "serverInfo": {"name": "relay-vnext-fixture", "version": "0.1.0"}
    })
    raw = _encode({"jsonrpc": "2.0", "id": rid, "result": body})
    return raw if len(raw) <= MAX_FRAME else _error(rid, -32603)


def _id_schema():
    return {"type":"string", "minLength":1, "maxLength":96, "pattern":"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$"}


def _rev_schema(minimum=0):
    return {"type":"integer", "minimum":minimum, "maximum":_MAX_INTEGER}


def _object_schema(properties):
    return {"type":"object", "properties":properties,
            "required":list(properties), "additionalProperties":False}


def _descriptor(name, spec):
    method, fields, description = spec
    inputs = {}
    for field in fields:
        if field == "version":
            inputs[field] = ({"type":"integer","const":0} if method == "submit"
                             else _rev_schema(1))
        elif field == "digest":
            inputs[field] = {"type":"string","minLength":64,"maxLength":64,
                             "pattern":"^[0-9a-f]{64}$"}
        else:
            inputs[field] = _id_schema()
    output = _object_schema({
        "fixture_only":{"type":"boolean","const":True},
        "external_execution_verified":{"type":"boolean","const":False},
        "task_id":_id_schema(),
        "state":{"type":"string","enum":list(_STATES)},
        "epoch":_rev_schema(), "revision":_rev_schema(1),
        "held":{"type":"boolean"}, "spent":{"type":"boolean"},
    })
    return {"name":name, "description":description, "inputSchema":_object_schema(inputs),
            "outputSchema":output,
            "annotations":{"readOnlyHint":method == "status", "openWorldHint":False}}


def _translate(name, args):
    method, fields, _ = _TOOLS[name]
    _check(type(args) is dict and args.keys() == set(fields))
    for field in fields:
        value = args[field]
        if field == "version":
            _check(_int(value) and (value == 0 if method == "submit" else value > 0))
        elif field == "digest":
            _check(type(value) is str and _SHA.fullmatch(value) is not None)
        else:
            _check(_identifier(value))
    payload = {field:args[field] for field in _SUBMIT_PAYLOAD} if method == "submit" else {}
    request = {"v":1, "method":method, "project":args["project"], "queue":args["queue"]}
    if method != "submit":
        request["task"] = args["task"]
    if method != "status":
        request.update(key=args["key"], version=args["version"])
    return _encode(request), payload, args["task_id"] if method == "submit" else args["task"]


def _project(view, task):
    # Fixed public projection only. Neither observer evidence nor the seeded
    # intent binding is exported. Validate host result, fail closed on drift.
    _check(type(view) is dict and type(task) is str and view.get("task_id") == task, -32603)
    state = view.get("state")
    _check(type(state) is str and state in _STATES, -32603)
    epoch, revision = view.get("epoch"), view.get("revision")
    _check(_int(epoch, 0 if state == "QUEUED" else 1) and _int(revision, 1)
           and view.get("held") is (state in _HELD)
           and view.get("spent") is (state in _SPENT), -32603)
    return {"fixture_only":True, "external_execution_verified":False,
            "task_id":task, "state":state, "epoch":epoch, "revision":revision,
            "held":view["held"], "spent":view["spent"]}


def _tool_error(message):
    return {"isError":True, "content":[{"type":"text","text":message}]}


class FixtureMCP:
    """Trusted test-host boundary around one local FixtureService, not a network listener."""
    def __init__(self, service):
        self._service = service

    def handle(self, frame: bytes, *, identity: HostIdentity) -> bytes | None:
        if type(frame) is not bytes or not 1 <= len(frame) <= MAX_FRAME:
            return _error(None, -32600)
        try:
            request = json.loads(frame.decode("utf-8"), object_pairs_hook=_pairs,
                                 parse_constant=_nonfinite, parse_float=_float)
        except _Fault as error:
            return _error(None, error.code)
        except (ValueError, RecursionError, UnicodeError, OverflowError):
            return _error(None, -32700)
        if (type(request) is not dict or request.get("jsonrpc") != "2.0"
                or type(request.get("method")) is not str or not request["method"]
                or not request.keys() <= {"jsonrpc","id","method","params"}):
            return _error(None, -32600)
        # Notifications cannot trigger any read or mutation in this profile.
        if "id" not in request:
            return None
        rid = request["id"]
        if not _rpc_id(rid):
            return _error(None, -32600)
        try:
            _check(type(identity) is HostIdentity and type(identity.channel) is str and identity.channel == "member"
                   and _identifier(identity.subject) and _int(identity.epoch, 1), -32002)
            raw = request.get("params")
            _check(type(raw) is dict and type(raw.get("_meta")) is dict)
            meta = raw["_meta"]
            version = meta.get(_PREFIX + "protocolVersion")
            _check(type(version) is str and _DATE.fullmatch(version) is not None
                   and type(meta.get(_PREFIX + "clientCapabilities")) is dict)
            _check(version == PROTOCOL_VERSION, -32022)
            if _PREFIX + "clientInfo" in meta:
                info = meta[_PREFIX + "clientInfo"]
                _check(type(info) is dict and all(type(info.get(k)) is str and
                       0 < len(info[k]) <= 256 for k in ("name", "version")))
            # All other metadata is opaque, never used for identity or routing.
            params = {k:v for k,v in raw.items() if k != "_meta"}
            method = request["method"]
            cache = {"ttlMs":0, "cacheScope":"private"}
            if method == "server/discover":
                _check(not params)
                return _result(rid, {"supportedVersions":[PROTOCOL_VERSION],
                                     "capabilities":{"tools":{}}, **cache})
            if method == "tools/list":
                _check(not params)
                return _result(rid, {"tools":[_descriptor(k,v) for k,v in _TOOLS.items()], **cache})
            _check(method == "tools/call", -32601)
            _check(params.keys() == {"name","arguments"})
            name = params["name"]
            _check(type(name) is str and name in _TOOLS)
            route, payload, task = _translate(name, params["arguments"])
            try:
                view = self._service.handle(route, payload, identity)
                value = _project(view, task)
            except SecurityError as error:
                return _result(rid, _tool_error(_TOOL_ERRORS.get(error.code,
                                                               "Fixture operation unavailable.")))
            except Exception:
                # The service owns rollback. Never expose database paths,
                # exception strings, or hidden data from failed host results.
                return _result(rid, _tool_error("Fixture operation unavailable; check current status."))
            return _result(rid, {"isError":False, "structuredContent":value,
                                 "content":[{"type":"text","text":_encode(value).decode("ascii")}]})
        except _Fault as error:
            return _error(rid, error.code)
        except Exception:
            return _error(rid, -32603)
