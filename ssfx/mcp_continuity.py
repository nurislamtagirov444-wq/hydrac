"""Local read-only MCP compatibility profile; one serial session per trusted host.

Separate narrow 2025-11-25 initialization-based and 2026-07-28 stateless
profiles. The host chooses the profile explicitly; no automatic downgrade. No runner, socket, file access, provider, credentials or remote
connection. Caller owns framing, client authentication, authorization, snapshot
provenance and loader runtime bounds. Never share sessions between principals.
Official references checked 2026-12-23:
https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle
https://modelcontextprotocol.io/specification/2025-11-25/server/tools
https://modelcontextprotocol.io/specification/2026-07-28/changelog
"""

import json
import math
import re
from datetime import datetime
from threading import Lock

from .continuity_audit import project_audit


PROTOCOL_VERSION = "2025-11-25"
MAX_FRAME = 65536
MAX_IDS = 1024
_TOOL_NAME = "continuity_status"
_SAFE_ID = re.compile(r"[A-Za-z0-9._:-]{1,96}", re.ASCII)
_REVISION = re.compile(r"[0-9a-f]{40}", re.ASCII)
_STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", re.ASCII)
_EVIDENCE = ("host_verified", "reported_unverified", "blocked", "unknown", "stale",
             "reported_only")
_RECOVERY = ("hold_unknown", "hold_blocked", "hold_stale", "review_only")
_COUNTS = ("task_count", "reported_count", "distinct_checks", "evidence_occurrences",
           "stale_evidence_occurrences", "stale_recoveries", "recovery_conflicts")
_MESSAGES = {
    -32700: "Parse error", -32600: "Invalid request", -32601: "Method not found",
    -32602: "Invalid params", -32603: "Internal error", -32001: "Invalid lifecycle state",
    -32002: "Read access not authorized", -32003: "Session request limit reached",
    -32004: "Unsupported protocol version: this profile accepts 2025-11-25 only",
}


class _Fault(Exception):
    def __init__(self, code):
        self.code = code


def _check(condition, code=-32602):
    if not condition:
        raise _Fault(code)


def _require(condition):
    if not condition:
        raise ValueError("invalid_host_snapshot")


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        _check(key not in result, -32600)
        result[key] = value
    return result


def _reject_constant(_):
    raise ValueError("invalid_number")


def _finite(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("invalid_number")
    return number


def _encoded(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def _error(rid, code):
    return _encoded({"jsonrpc": "2.0", "id": rid,
                     "error": {"code": code, "message": _MESSAGES[code]}})


def _id_ok(value):
    return ((type(value) is int and -(2**53 - 1) <= value <= 2**53 - 1)
            or (type(value) is str and _SAFE_ID.fullmatch(value) is not None))


def _instant(value):
    _require(type(value) is str and _STAMP.fullmatch(value) is not None)
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")


def _number(value):
    _require(type(value) is int and 0 <= value <= 2**53 - 1)
    return value


def _summary(snapshot):
    required = {"journal", "revision", "observed_at"}
    optional = {"as_of", "max_age_s", "evidence_checks", "recoveries"}
    _require(type(snapshot) is dict and required <= snapshot.keys() <= required | optional)
    rev, captured = snapshot["revision"], snapshot["observed_at"]
    _require(type(rev) is str and _REVISION.fullmatch(rev) is not None)
    observation = _instant(captured)
    max_age = snapshot.get("max_age_s", 86400)
    _require(type(max_age) is int and 0 <= max_age <= 31536000)
    freshness, as_of = "UNKNOWN", None
    if "as_of" in snapshot:
        as_of = snapshot["as_of"]
        age = (_instant(as_of) - observation).total_seconds()
        if age >= 0:
            freshness = "STALE" if age > max_age else "FRESH"

    # Evidence is classified at capture time, not retimestamped. Snapshot
    # age is a separate axis; neither freshness nor counts prove live status.
    journal = snapshot["journal"]
    _require(type(journal) is dict and type(journal.get("tasks")) is list
             and len(journal["tasks"]) <= 128)
    checks, recoveries = snapshot.get("evidence_checks"), snapshot.get("recoveries")
    _require(all(v is None or (type(v) is list and len(v) <= 4096)
                 for v in (checks, recoveries)))
    occurrences = 0
    for task in journal["tasks"]:
        _require(type(task) is dict and type(task.get("evidence")) is list)
        occurrences += len(task["evidence"])
        _require(occurrences <= 16384)

    audit = project_audit(journal, revision=rev, observed_at=captured,
                          evidence_checks=checks, recoveries=recoveries, max_age_s=max_age)
    s = audit["summary"]
    safe = {k: _number(s[k]) for k in _COUNTS}
    safe["evidence_by_class"] = {k: _number(s["evidence_by_class"][k]) for k in _EVIDENCE}
    safe["recoveries_by_recommendation"] = {
        k: _number(s["recoveries_by_recommendation"][k]) for k in _RECOVERY}
    # Allowlist the projection. No titles, task text, refs, operations,
    # account identifiers, hosts, raw inputs, or producer-defined output keys.
    return {"source_revision": rev, "observed_at": captured, "as_of": as_of,
            "snapshot_freshness": freshness, "live_status": "UNKNOWN",
            "dispatch": False, "authority_granted": False, "retry_allowed": False,
            "summary": safe}


def _descriptor():
    return {"name": _TOOL_NAME, "description": "Read aggregate continuity snapshot counts.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True, "openWorldHint": False}}


def _params(msg):
    p = msg.get("params", {})
    _check(type(p) is dict)
    if "_meta" in p:
        _check(type(p["_meta"]) is dict)
        # Metadata is never forwarded to the snapshot provider or used as authority.
        p = {k: v for k, v in p.items() if k != "_meta"}
    return p


class ContinuityMCP:
    """One bounded local client session, denied unless explicitly host-authorized."""

    def __init__(self, snapshot_loader, authorized=False):
        if not callable(snapshot_loader) or type(authorized) is not bool:
            raise ValueError("invalid_local_configuration")
        self._load = snapshot_loader
        self._allowed = authorized
        self._phase = "new"
        self._seen = set()
        self._lock = Lock()

    def handle(self, frame):
        """One UTF-8 JSON object, no batches; notifications produce no bytes."""
        if type(frame) is not bytes or not 0 < len(frame) <= MAX_FRAME:
            return _error(None, -32600)
        try:
            msg = json.loads(frame.decode("utf-8"), object_pairs_hook=_pairs,
                             parse_constant=_reject_constant, parse_float=_finite)
        except _Fault as error:
            return _error(None, error.code)
        except (ValueError, RecursionError, UnicodeError, OverflowError):
            return _error(None, -32700)

        if (type(msg) is not dict or msg.get("jsonrpc") != "2.0"
                or type(msg.get("method")) is not str or not msg["method"]):
            return _error(None, -32600)
        notice = "id" not in msg
        rid = msg.get("id")
        if not notice and not _id_ok(rid):
            return _error(None, -32600)

        with self._lock:
            try:
                if not notice:
                    _check(rid not in self._seen, -32600)
                    _check(len(self._seen) < MAX_IDS, -32003)
                    self._seen.add(rid)
                _check(msg.keys() <= {"jsonrpc", "method", "id", "params"}, -32600)
                method, p = msg["method"], _params(msg)
                # The host-selected legacy lane must not interpret a modern
                # request under old session semantics.
                raw_meta = msg.get("params", {}).get("_meta", {})
                _check(not any(k in raw_meta for k in (
                    "io.modelcontextprotocol/protocolVersion",
                    "io.modelcontextprotocol/clientCapabilities",
                )))
                if notice:
                    if method == "notifications/initialized" and self._phase == "announced" and not p:
                        self._phase = "ready"
                    return None
                result = self._request(method, p)
                wire = _encoded({"jsonrpc": "2.0", "id": rid, "result": result})
                return wire if len(wire) <= MAX_FRAME else _error(rid, -32603)
            except _Fault as error:
                return None if notice else _error(rid, error.code)
            except Exception:
                return None if notice else _error(rid, -32603)

    def _request(self, method, p):
        if method == "initialize":
            _check(self._phase == "new", -32001)
            _check(p.keys() == {"protocolVersion", "capabilities", "clientInfo"}
                   and type(p["protocolVersion"]) is str and type(p["capabilities"]) is dict)
            # Strict subset: explicitly reject rather than silently adopt another version.
            _check(p["protocolVersion"] == PROTOCOL_VERSION, -32004)
            info = p["clientInfo"]
            _check(type(info) is dict and all(type(info.get(k)) is str and
                     0 < len(info[k]) <= 256 for k in ("name", "version")))
            self._phase = "announced"
            return {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {}},
                    "serverInfo": {"name": "ssfx-continuity", "version": "1.0"}}
        if method == "ping":
            _check(not p)
            return {}
        if method == "notifications/initialized":
            raise _Fault(-32600)
        _check(method in ("tools/list", "tools/call"), -32601)
        _check(self._phase == "ready", -32001)
        _check(self._allowed, -32002)
        if method == "tools/list":
            _check(not p)
            return {"tools": [_descriptor()]}
        _check("name" in p and p.keys() <= {"name", "arguments"} and p["name"] == _TOOL_NAME
               and type(p.get("arguments", {})) is dict and not p.get("arguments"))
        try:
            value = _summary(self._load())
        except Exception:
            return {"isError": True, "content": [{"type": "text",
                    "text": "Authorized snapshot unavailable or invalid; status UNKNOWN."}]}
        return {"isError": False, "structuredContent": value,
                "content": [{"type": "text", "text": _encoded(value).decode("ascii")}]}


# Modern mode is deliberately separate from ContinuityMCP. It shares only the
# bounded parsing primitives and sanitized projection, not legacy session state.
MODERN_PROTOCOL_VERSION = "2026-07-28"
_MODERN_PREFIX = "io.modelcontextprotocol/"
_VERSION_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", re.ASCII)


def _modern_version_error(rid, requested):
    return _encoded({"jsonrpc": "2.0", "id": rid, "error": {
        "code": -32022, "message": "Unsupported protocol version",
        "data": {"supported": [MODERN_PROTOCOL_VERSION], "requested": requested},
    }})


def _modern_result(rid, result):
    result = dict(result, resultType="complete", _meta={
        _MODERN_PREFIX + "serverInfo": {"name": "ssfx-continuity", "version": "1.1"},
    })
    wire = _encoded({"jsonrpc": "2.0", "id": rid, "result": result})
    return wire if len(wire) <= MAX_FRAME else _error(rid, -32603)


class ModernContinuityMCP:
    """Pure stateless 2026-07-28 subset; host supplies permission per invocation.

    The host must authenticate and authorize the request, provide the exact
    scoped snapshot loader, and impose transport/concurrency/time limits.
    Client metadata never establishes identity or permissions. RPC IDs only
    correlate this exchange: no global ID cache crosses independent callers.
    There is no shared session, persistent state, or automatic retry.
    """

    def handle(self, frame, *, snapshot_loader=None, authorized=False):
        if type(frame) is not bytes or not 0 < len(frame) <= MAX_FRAME:
            return _error(None, -32600)
        try:
            msg = json.loads(frame.decode("utf-8"), object_pairs_hook=_pairs,
                             parse_constant=_reject_constant, parse_float=_finite)
        except _Fault as error:
            return _error(None, error.code)
        except (ValueError, RecursionError, UnicodeError, OverflowError):
            return _error(None, -32700)
        if (type(msg) is not dict or msg.get("jsonrpc") != "2.0"
                or type(msg.get("method")) is not str or not msg["method"]):
            return _error(None, -32600)
        if "id" not in msg:
            return None  # No notification can read or mutate anything.
        rid = msg["id"]
        if not _id_ok(rid):
            return _error(None, -32600)
        try:
            _check(msg.keys() <= {"jsonrpc", "method", "id", "params"}, -32600)
            raw = msg.get("params")
            _check(type(raw) is dict and type(raw.get("_meta")) is dict)
            meta = raw["_meta"]
            version = meta.get(_MODERN_PREFIX + "protocolVersion")
            _check(type(version) is str and _VERSION_DATE.fullmatch(version) is not None
                   and type(meta.get(_MODERN_PREFIX + "clientCapabilities")) is dict)
            if version != MODERN_PROTOCOL_VERSION:
                return _modern_version_error(rid, version)
            info = meta.get(_MODERN_PREFIX + "clientInfo")
            if _MODERN_PREFIX + "clientInfo" in meta:
                _check(type(info) is dict and all(type(info.get(k)) is str and
                      0 < len(info[k]) <= 256 for k in ("name", "version")))
            p = _params(msg)
            method = msg["method"]
            allowed = authorized is True and callable(snapshot_loader)
            cache = {"ttlMs": 0, "cacheScope": "private"}
            if method == "server/discover":
                _check(not p)
                result = {"supportedVersions": [MODERN_PROTOCOL_VERSION],
                          "capabilities": {"tools": {}}, **cache}
            elif method == "tools/list":
                _check(not p)  # There is only one page; no cursor is issued.
                result = {"tools": [_descriptor()] if allowed else [], **cache}
            elif method == "tools/call":
                _check(allowed, -32002)
                _check("name" in p and p.keys() <= {"name", "arguments"} and
                       p["name"] == _TOOL_NAME and
                       type(p.get("arguments", {})) is dict and not p.get("arguments"))
                try:
                    value = _summary(snapshot_loader())
                except Exception:
                    result = {"isError": True, "content": [{"type": "text",
                              "text": "Authorized snapshot unavailable or invalid; status UNKNOWN."}]}
                else:
                    result = {"isError": False, "structuredContent": value,
                              "content": [{"type": "text", "text": _encoded(value).decode("ascii")}]}
            else:
                raise _Fault(-32601)
            return _modern_result(rid, result)
        except _Fault as error:
            return _error(rid, error.code)
        except Exception:
            return _error(rid, -32603)
