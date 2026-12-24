"""Stateless 2026-07-28 MCP fixture facade; no server or external execution.

The test host supplies a fictional HostIdentity obtained outside the frame.
This narrow parser is not transport, OAuth, account connection, entitlement,
event subscription, dispatch or proof of a real model run. Only the local
FixtureService's three default public operations remain reachable. A distinct
opt-in profile exposes four additional local fixture methods, and uses the
same Store object for statements and tasks. No other methods are reachable.
Authorization, idempotency and state predicates stay in their transactions.
"""
import json
import math
import re

from .security import HostIdentity, SecurityError
from .service import FixtureService
from .results import ResultLedger


PROTOCOL_VERSION = "2026-07-28"
MAX_FRAME = 65536
_MAX_INTEGER = 2**53 - 1
_PREFIX = "io.modelcontextprotocol/"
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", re.ASCII)
_RPC_ID = re.compile(r"[A-Za-z0-9._:-]{1,96}", re.ASCII)
_SHA = re.compile(r"[0-9a-f]{64}", re.ASCII)
_CURSOR = re.compile(r"[0-9a-f]{32}", re.ASCII)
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
_FLAGS = {"fixture_only":True, "external_execution_verified":False}
_RESULT_FIELDS = ("approval_id","approval_digest","epoch","result_version",
                  "artifact_sha256","criteria_sha256")
_SHA_FIELDS = frozenset(("digest","approval_digest","artifact_sha256","criteria_sha256"))
_READ = frozenset(("status","whoami","inbox"))
_RESULT_METHODS = frozenset(("report.result","report.verify"))
_ROLES = ("owner","coordinator","worker","observer","reviewer")
_EXT_TOOLS = {
    "relay_whoami": ("whoami", _SCOPE,
                     "Read only your current fictional identity and scoped role."),
    "relay_inbox": ("inbox", _SCOPE + ("limit","cursor"),
                    "Read authorized fixture task statuses; optional one-use local cursor."),
    "relay_report_result": ("report.result", _SCOPE + ("task",) + _WRITE + _RESULT_FIELDS,
                            "Record a fictional worker result declaration, not verified evidence."),
    "relay_report_verify": ("report.verify", _SCOPE + ("task",) + _WRITE + _RESULT_FIELDS + ("verdict",),
                            "Record an independent fictional review declaration; does not release a hold."),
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


def _result(rid, value, extended=False):
    body = dict(value, resultType="complete", _meta={
        _PREFIX + "serverInfo": {"name": "relay-vnext-fixture",
                                  "version": "0.2.0" if extended else "0.1.0"}
    })
    raw = _encode({"jsonrpc": "2.0", "id": rid, "result": body})
    return raw if len(raw) <= MAX_FRAME else _error(rid, -32603)


def _id_schema():
    return {"type":"string", "minLength":1, "maxLength":96, "pattern":"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$"}


def _rev_schema(minimum=0):
    return {"type":"integer", "minimum":minimum, "maximum":_MAX_INTEGER}


def _object_schema(properties, optional=()):
    return {"type":"object", "properties":properties,
            "required":[k for k in properties if k not in optional],
            "additionalProperties":False}


def _sha_schema():
    return {"type":"string","minLength":64,"maxLength":64,"pattern":"^[0-9a-f]{64}$"}


def _cursor_schema():
    return {"type":"string","minLength":32,"maxLength":32,"pattern":"^[0-9a-f]{32}$"}


def _flags_schema():
    return {"fixture_only":{"type":"boolean","const":True},
            "external_execution_verified":{"type":"boolean","const":False}}


def _task_schema():
    return {"task_id":_id_schema(),
            "state":{"type":"string","enum":list(_STATES)},
            "epoch":_rev_schema(), "revision":_rev_schema(1),
            "held":{"type":"boolean"}, "spent":{"type":"boolean"}}


def _descriptor(name, spec):
    method, fields, description = spec
    inputs = {}
    for field in fields:
        if field == "version":
            inputs[field] = ({"type":"integer","const":0} if method == "submit"
                             else _rev_schema(1))
        elif field == "result_version":
            inputs[field] = {"type":"integer","const":1}
        elif field == "epoch":
            inputs[field] = _rev_schema(1)
        elif field == "limit":
            inputs[field] = {"type":"integer","minimum":1,"maximum":50}
        elif field == "cursor":
            inputs[field] = _cursor_schema()
        elif field == "verdict":
            inputs[field] = {"type":"string","enum":["accept","reject"]}
        elif field in _SHA_FIELDS:
            inputs[field] = _sha_schema()
        else:
            inputs[field] = _id_schema()
    output = _flags_schema()
    if method == "whoami":
        output.update(subject=_id_schema(), project=_id_schema(), queue=_id_schema(),
                      role={"type":"string","enum":list(_ROLES)}, epoch=_rev_schema(1))
    elif method == "inbox":
        output.update(items={"type":"array","maxItems":50,"items":_object_schema(_task_schema())},
                      cursor={"anyOf":[_cursor_schema(),{"type":"null"}]})
    elif method in _RESULT_METHODS:
        output.update(task_id=_id_schema(), epoch=_rev_schema(1),
                      result_version={"type":"integer","const":1},
                      artifact_verified={"type":"boolean","const":False},
                      execution_verified={"type":"boolean","const":False},
                      state={"type":"string","enum":(["RESULT_REPORTED"] if method == "report.result"
                                                     else ["FIXTURE_ACCEPTED","FIXTURE_REJECTED"])})
        if method == "report.verify":
            output["verdict"] = {"type":"string","enum":["accept","reject"]}
    else:
        output.update(_task_schema())
    return {"name":name, "description":description,
            "inputSchema":_object_schema(inputs, optional=("cursor",)),
            "outputSchema":_object_schema(output),
            "annotations":{"readOnlyHint":method in _READ, "openWorldHint":False}}


def _translate(spec, args):
    method, fields, _ = spec
    allowed = set(fields)
    _check(type(args) is dict and allowed-{"cursor"} <= args.keys() <= allowed)
    for field, value in args.items():
        if field == "version":
            _check(_int(value) and (value == 0 if method == "submit" else value > 0))
        elif field == "result_version":
            _check(type(value) is int and value == 1)
        elif field == "epoch":
            _check(_int(value, 1))
        elif field == "limit":
            _check(type(value) is int and 1 <= value <= 50)
        elif field == "cursor":
            _check(type(value) is str and _CURSOR.fullmatch(value) is not None)
        elif field == "verdict":
            _check(type(value) is str and value in ("accept","reject"))
        elif field in _SHA_FIELDS:
            _check(type(value) is str and _SHA.fullmatch(value) is not None)
        else:
            _check(_identifier(value))
    payload = {}
    if method == "submit":
        payload = {field:args[field] for field in _SUBMIT_PAYLOAD}
    elif method == "inbox":
        payload = {k:args[k] for k in ("limit","cursor") if k in args}
    elif method in _RESULT_METHODS:
        payload = {field:args[field] for field in _RESULT_FIELDS}
        if method == "report.verify":
            payload["verdict"] = args["verdict"]
    request = {"v":1, "method":method, "project":args["project"], "queue":args["queue"]}
    if method not in ("submit","whoami","inbox"):
        request["task"] = args["task"]
    if method not in _READ:
        request.update(key=args["key"], version=args["version"])
    return _encode(request), payload, args.get("task_id", args.get("task"))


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


def _project_extended(method, view, task, args, identity):
    # The service/ledger performs all authorization. Projection restricts the
    # shape and keeps evidence bindings and unrelated identities out of output.
    if method not in ("whoami","inbox") and method not in _RESULT_METHODS:
        return _project(view, task)
    _check(type(view) is dict, -32603)
    if method == "whoami":
        _check(view.keys()=={"subject","project","queue","role","epoch"} and
               view["subject"]==identity.subject and view["project"]==args["project"] and
               view["queue"]==args["queue"] and type(view["role"]) is str and
               view["role"] in _ROLES and _int(view["epoch"],1) and
               view["epoch"]==identity.epoch, -32603)
        return dict(_FLAGS, **view)
    if method == "inbox":
        _check(view.keys()=={"items","cursor"} and type(view["items"]) is list and
               len(view["items"])<=args["limit"], -32603)
        cursor = view["cursor"]
        _check(cursor is None or (type(cursor) is str and _CURSOR.fullmatch(cursor) is not None
                                  and len(view["items"])==args["limit"]), -32603)
        items = []
        last = ""
        for row in view["items"]:
            _check(type(row) is dict and _identifier(row.get("task_id")) and
                   row["task_id"]>last, -32603)
            last = row["task_id"]
            item = _project(row,last)
            items.append({k:v for k,v in item.items() if k not in _FLAGS})
        return dict(_FLAGS, items=items, cursor=cursor)
    _check(view.get("task_id")==task and _int(view.get("epoch"),1) and
           view["epoch"]==args["epoch"] and type(view.get("result_version")) is int and
           view["result_version"]==1 and view.get("artifact_verified") is False and
           view.get("execution_verified") is False and
           all(view.get(k)==args[k] for k in _RESULT_FIELDS), -32603)
    state = view.get("state")
    value = dict(_FLAGS, task_id=task, epoch=view["epoch"], result_version=1,
                 artifact_verified=False, execution_verified=False, state=state)
    if method == "report.result":
        _check(state=="RESULT_REPORTED" and view.get("worker")==identity.subject, -32603)
    else:
        verdict = args["verdict"]
        _check(view.get("verdict")==verdict and view.get("reviewer")==identity.subject and
               _identifier(view.get("worker")) and view["worker"]!=identity.subject and
               state==("FIXTURE_ACCEPTED" if verdict=="accept" else "FIXTURE_REJECTED"), -32603)
        value["verdict"] = verdict
    return value


def _tool_error(message):
    return {"isError":True, "content":[{"type":"text","text":message}]}


class FixtureMCP:
    """Trusted test-host boundary around one local FixtureService, not a network listener."""
    def __init__(self, service, *, results=None, extended=False):
        if type(extended) is not bool:
            raise ValueError("invalid fixture profile")
        # Host-only opt-in. Match object identity without using Store methods or
        # opening a database here; exclude accidental split-authority wiring.
        if extended:
            if (type(service) is not FixtureService or type(results) is not ResultLedger
                    or results._store is not service._store):
                raise ValueError("extended profile requires one shared fixture Store")
        elif results is not None:
            raise ValueError("fixture result ledger requires explicit extended profile")
        self._service = service
        self._results = results
        self._extended = extended
        self._tools = {**_TOOLS, **(_EXT_TOOLS if extended else {})}

    def _reply(self, rid, value):
        return _result(rid, value, self._extended)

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
                return self._reply(rid, {"supportedVersions":[PROTOCOL_VERSION],
                                     "capabilities":{"tools":{}}, **cache})
            if method == "tools/list":
                _check(not params)
                return self._reply(rid, {"tools":[_descriptor(k,v) for k,v in self._tools.items()], **cache})
            _check(method == "tools/call", -32601)
            _check(params.keys() == {"name","arguments"})
            name = params["name"]
            _check(type(name) is str and name in self._tools)
            spec = self._tools[name]
            operation = spec[0]
            args = params["arguments"]
            route, payload, task = _translate(spec, args)
            try:
                if operation == "report.result":
                    view = self._results.submit(route, payload, identity)
                elif operation == "report.verify":
                    view = self._results.verify(route, payload, identity)
                else:
                    view = self._service.handle(route, payload, identity)
                value = _project_extended(operation, view, task, args, identity)
            except SecurityError as error:
                return self._reply(rid, _tool_error(_TOOL_ERRORS.get(error.code,
                                                               "Fixture operation unavailable.")))
            except Exception:
                # The service owns rollback. Never expose database paths,
                # exception strings, or hidden data from failed host results.
                return self._reply(rid, _tool_error("Fixture operation unavailable; check current status."))
            return self._reply(rid, {"isError":False, "structuredContent":value,
                                 "content":[{"type":"text","text":_encode(value).decode("ascii")}]})
        except _Fault as error:
            return _error(rid, error.code)
        except Exception:
            return _error(rid, -32603)
