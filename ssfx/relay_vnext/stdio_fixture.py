"""Read-only local STDIO fixture over the exact modern Relay-vnext facade.

The trusted test host supplies a preconfigured extended FixtureMCP sharing one
synthetic Store, one fixed fictional member identity and binary streams. No
path, command, credential, network endpoint, or identity comes from a request.
This is not a deployed MCP server, an OAuth boundary, real account access,
capability attestation, event delivery or agent wakeup.

Only modern server/discover, tools/list and tools/call for whoami/status are
reachable. In particular inbox (which updates cursor state) is excluded.
Oversized or unterminated input records fail-stop rather than interpreting a
tail as another request. Stream ownership and lifetime belong to the host.
"""
import json

from . import mcp
from .security import HostIdentity
from .service import FixtureService
from .results import ResultLedger


_ALLOWED = {
    "relay_status": mcp._TOOLS["relay_status"],
    "relay_whoami": mcp._EXT_TOOLS["relay_whoami"],
}
_METHODS = frozenset({"server/discover", "tools/list", "tools/call"})


def _profile_valid(facade):
    # No generic callback or replacement service/ledger may stand in for the
    # tested exact-type fixture facade and identical Store object.
    return (type(facade) is mcp.FixtureMCP and facade._extended is True
            and type(facade._service) is FixtureService
            and type(facade._results) is ResultLedger
            and facade._service._store is facade._results._store
            and type(facade._tools) is dict
            and all(facade._tools.get(name) == spec for name, spec in _ALLOWED.items()))


def _fixed_member(identity):
    return (type(identity) is HostIdentity and type(identity.channel) is str
            and identity.channel == "member" and mcp._identifier(identity.subject)
            and mcp._int(identity.epoch, 1))


def _parse(frame):
    return json.loads(frame.decode("utf-8"), object_pairs_hook=mcp._pairs,
                      parse_constant=mcp._nonfinite, parse_float=mcp._float)


def _filter_list(response, rid):
    """Expose exactly two complete existing read-only schemas, or fail closed."""
    value = _parse(response)
    mcp._check(type(value) is dict and value.get("jsonrpc") == "2.0"
               and type(value.get("id")) is type(rid) and value["id"] == rid, -32603)
    if "error" in value and "result" not in value:
        return response
    mcp._check(type(value.get("result")) is dict and "error" not in value, -32603)
    body = value["result"]
    descriptors = body.get("tools")
    mcp._check(type(descriptors) is list, -32603)
    filtered = []
    found = set()
    for descriptor in descriptors:
        mcp._check(type(descriptor) is dict and type(descriptor.get("name")) is str, -32603)
        name = descriptor["name"]
        if name in _ALLOWED:
            mcp._check(name not in found and descriptor == mcp._descriptor(name, _ALLOWED[name]),
                       -32603)
            filtered.append(descriptor)
            found.add(name)
    mcp._check(found == set(_ALLOWED), -32603)
    body["tools"] = filtered
    return mcp._encode(value)


def _version_error_data(response, request):
    """Complete only the pinned facade's known unsupported-version error.

    The modern schema requires both supported and requested. Echo only the
    validated bounded YYYY-MM-DD token, never arbitrary request metadata.
    Preserve every other response, including malformed version errors.
    """
    value = _parse(response)
    error = value.get("error") if type(value) is dict else None
    if (type(error) is not dict or error.get("code") != -32022
            or error.get("data") != {"supported": [mcp.PROTOCOL_VERSION]}):
        return response
    params = request.get("params")
    meta = params.get("_meta") if type(params) is dict else None
    requested = meta.get(mcp._PREFIX + "protocolVersion") if type(meta) is dict else None
    if (type(requested) is not str or mcp._DATE.fullmatch(requested) is None
            or requested == mcp.PROTOCOL_VERSION):
        return response
    error["data"]["requested"] = requested
    return mcp._encode(value)


class ReadOnlyStdio:
    """Fixed host identity; only scoped read methods may enter the pure facade."""

    def __init__(self, facade, *, identity):
        if not _profile_valid(facade) or not _fixed_member(identity):
            raise ValueError("invalid read-only synthetic fixture")
        self._facade = facade
        self._identity = identity

    def handle(self, frame):
        """One bounded UTF-8 JSON frame, excluding the LF delimiter."""
        if (type(frame) is not bytes or not 1 <= len(frame) <= mcp.MAX_FRAME
                or b"\n" in frame or b"\r" in frame):
            return mcp._error(None, -32600)
        try:
            request = _parse(frame)
        except mcp._Fault as error:
            return mcp._error(None, error.code)
        except (ValueError, RecursionError, UnicodeError, OverflowError):
            return mcp._error(None, -32700)
        if (type(request) is not dict or request.get("jsonrpc") != "2.0"
                or type(request.get("method")) is not str or not request["method"]
                or not request.keys() <= {"jsonrpc","id","method","params"}):
            return mcp._error(None, -32600)
        # Notifications, even if they name a prohibited tool, cannot reach the
        # inner handler. No notification reads, changes or replies.
        if "id" not in request:
            return None
        rid = request["id"]
        if not mcp._rpc_id(rid):
            return mcp._error(None, -32600)
        try:
            method = request["method"]
            mcp._check(method in _METHODS, -32601)
            mcp._check(_profile_valid(self._facade) and _fixed_member(self._identity), -32002)
            if method == "tools/call":
                params = request.get("params")
                mcp._check(type(params) is dict and type(params.get("name")) is str
                           and params["name"] in _ALLOWED)
            # Original exact bytes, pinned profile, fixed host identity.
            # The pure facade owns protocol metadata, argument schemas,
            # authorization, projections and safe error mapping.
            response = self._facade.handle(frame, identity=self._identity)
            mcp._check(type(response) is bytes and 1 <= len(response) <= mcp.MAX_FRAME
                       and b"\n" not in response and b"\r" not in response, -32603)
            if method == "tools/list":
                response = _filter_list(response, rid)
            response = _version_error_data(response, request)
            mcp._check(1 <= len(response) <= mcp.MAX_FRAME, -32603)
            return response
        except mcp._Fault as error:
            return mcp._error(rid, error.code)
        except Exception:
            # No exception, DB path, or hidden host data belongs on the wire.
            return mcp._error(rid, -32603)

    @staticmethod
    def _emit(writer, response):
        if response is None:
            return
        data = response + b"\n"
        while data:
            written = writer.write(data)
            if type(written) is not int or not 0 < written <= len(data):
                raise OSError("fixture reply write failed")
            data = data[written:]
        writer.flush()

    def serve(self, reader, writer):
        """Serve host-supplied blocking binary streams; print/log nothing.

        This function does not bind or open any resource. A bounded readline
        prevents unbounded allocation. Oversized/truncated data cannot be
        reinterpreted as a new record; send a fixed error and stop.
        """
        while True:
            line = reader.readline(mcp.MAX_FRAME + 2)
            if type(line) is not bytes:
                raise TypeError("binary fixture input required")
            if line == b"":
                return
            if len(line) > mcp.MAX_FRAME + 1 or not line.endswith(b"\n"):
                self._emit(writer, mcp._error(None, -32600))
                return
            self._emit(writer, self.handle(line[:-1]))
