"""SS-FX/1 local continuity adapter. No dispatch, provider access, or task execution.

Host inputs are a *current trusted* journal loader, a manifest-bound RelayStore,
and explicit approvals for exact DeliveryIntents (including the approved payload
digest, scope embodied by spec_rev, recipient, route and nonce). These are not
learned from incoming requests. Use independent random runtime keys per source.
Envelopes are metadata references, never scripts, credentials or raw prompts.

A task records a delivery claim. ACK and health record transport evidence only,
not independently observed context or provider execution. They deliberately do
not synthesize a strict execution/observed receipt from the sender's assertions.

GitHub remains the primary channel. Local send_once performs at most one POST
per invocation; the caller must reserve the original attempt before calling and
must not call again or switch channels after an ambiguous outcome. Persist that
hold in the existing sender RelayStore/Watchdog; this adapter is not a scheduler.
Socket timeouts are idle I/O bounds, not a hard end-to-end deadline. This local
prototype is not a hardened public service or a confirmed cross-account route.
"""
import hashlib
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import math
import re
from socketserver import TCPServer
from types import MappingProxyType

from .coordination import InvalidEvent
from .delivery_contract import DeliveryIntent, validate_intent
from .relay_protocol import RelayStore


MAX_WIRE = 8192
_MAX_REPLY = 1024
_PATH = "/v1/envelope"
_HOST = "127.0.0.1"
_FIELDS = {"schema", "kind", "source", "message_id", "intent", "evidence_sha256"}
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}\Z", re.ASCII)
_MESSAGE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z", re.ASCII)
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_REQ = b"ssfx.continuity/v1/request\0"
_RESP = b"ssfx.continuity/v1/response\0"


class ChannelError(ValueError):
    """Stable public code only; never includes source text, keys, or file paths."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _need(condition, code):
    if not condition:
        raise ChannelError(code)


def _matches(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


def _dump(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, allow_nan=False,
                      separators=(",", ":")).encode("ascii")


def _pairs(pairs):
    out = {}
    for key, value in pairs:
        _need(key not in out, "duplicate_field")
        out[key] = value
    return out


def _constant(_):
    raise ChannelError("invalid_number")


def _parse(raw, limit):
    _need(type(raw) is bytes and 0 < len(raw) <= limit, "invalid_size")
    try:
        return json.loads(raw.decode("ascii"), object_pairs_hook=_pairs,
                          parse_constant=_constant)
    except ChannelError:
        raise
    except (UnicodeError, ValueError, RecursionError):
        raise ChannelError("invalid_json") from None


def _validated(envelope):
    _need(type(envelope) is dict and set(envelope) == _FIELDS, "invalid_fields")
    _need(type(envelope["schema"]) is int and envelope["schema"] == 1, "invalid_schema")
    kind = envelope["kind"]
    _need(type(kind) is str and kind in ("task", "ack", "health"), "invalid_kind")
    _need(_matches(_LABEL, envelope["source"]) and _matches(_MESSAGE, envelope["message_id"]),
          "invalid_identifier")
    _need(type(envelope["intent"]) is dict, "invalid_intent")
    try:
        intent = DeliveryIntent(**envelope["intent"])
    except (TypeError, ValueError, RecursionError):
        raise ChannelError("invalid_intent") from None
    _need(intent.transport in ("fixture", "dot_mailbox"), "unsupported_transport")
    if kind == "task":
        _need(envelope["message_id"] == "task:" + intent.operation_id, "task_id_mismatch")
        _need(envelope["evidence_sha256"] is None, "invalid_evidence")
    else:
        _need(_matches(_HASH, envelope["evidence_sha256"]), "invalid_evidence")
    return intent


def make_envelope(kind, source, message_id, intent, evidence_sha256=None):
    """Create an unsigned inert envelope; canonical_envelope obtains its bytes."""
    _need(type(intent) is DeliveryIntent, "validated_intent_required")
    result = {"schema": 1, "kind": kind, "source": source, "message_id": message_id,
              "intent": intent.as_dict(), "evidence_sha256": evidence_sha256}
    canonical_envelope(result)
    return result


def canonical_envelope(envelope):
    _validated(envelope)
    wire = _dump(envelope)
    _need(0 < len(wire) <= MAX_WIRE, "invalid_size")
    return wire


def _key_ok(key):
    return type(key) is bytes and 32 <= len(key) <= 128


def sign(wire, key):
    """Authenticate canonical request bytes. The local key is never transmitted."""
    _need(type(wire) is bytes and 0 < len(wire) <= MAX_WIRE, "invalid_size")
    _need(_key_ok(key), "invalid_key")
    return hmac.new(key, _REQ + wire, hashlib.sha256).hexdigest()


def _reply_mac(wire, raw, key):
    return hmac.new(key, _RESP + hashlib.sha256(wire).digest() + raw,
                    hashlib.sha256).hexdigest()


def _receipt(status, envelope, intent):
    return {"status": status, "kind": envelope["kind"], "message_id": envelope["message_id"],
            "operation_id": intent.operation_id, "intent_sha256": intent.sha256,
            "execution_verified": False, "retry_allowed": False}


def _unknown():
    return {"status": "unknown", "execution_verified": False, "retry_allowed": False}


class ChannelReceiver:
    """Transport endpoint, explicitly configured by its trusted local host."""

    def __init__(self, store, journal_loader, approved, keys):
        _need(isinstance(store, RelayStore) and callable(journal_loader), "invalid_config")
        _need(type(keys) is dict and 1 <= len(keys) <= 256, "invalid_keys")
        for source, key in keys.items():
            _need(_matches(_LABEL, source) and source in store.roster and _key_ok(key),
                  "invalid_keys")
        _need(len(set(keys.values())) == len(keys), "shared_source_key")
        _need(type(approved) is dict and len(approved) <= 10000, "invalid_approvals")
        policy = {}
        for op, row in approved.items():
            _need(type(row) in (tuple, list) and len(row) == 2, "invalid_approval")
            intent, coordinator = row
            _need(type(intent) is DeliveryIntent and op == intent.operation_id and
                  intent.transport in ("fixture", "dot_mailbox"), "invalid_approval")
            _need(_matches(_LABEL, coordinator) and coordinator in keys and
                  store.roster[coordinator][2] == "coordinator", "invalid_coordinator")
            host = store.roster.get(intent.host_id)
            _need(intent.host_id in keys and host is not None and
                  host[0] == intent.recipient and host[2] in ("lead", "worker"),
                  "invalid_recipient")
            policy[op] = (intent, coordinator)
        self._store = store
        self._journal = journal_loader
        self._approved = MappingProxyType(policy)
        self._keys = MappingProxyType(dict(keys))

    def _accept(self, wire, mac):
        envelope = _parse(wire, MAX_WIRE)
        _need(type(envelope) is dict and _matches(_LABEL, envelope.get("source")),
              "invalid_source")
        source = envelope["source"]
        key = self._keys.get(source)
        _need(key is not None and _matches(_HASH, mac) and
              hmac.compare_digest(sign(wire, key), mac), "authentication_failed")
        intent = _validated(envelope)
        _need(_dump(envelope) == wire, "noncanonical_wire")
        policy = self._approved.get(intent.operation_id)
        _need(policy is not None and policy[0] == intent, "intent_not_approved")
        coordinator = policy[1]
        kind = envelope["kind"]
        _need(source == (coordinator if kind == "task" else intent.host_id),
              "wrong_source")
        try:
            journal = self._journal()
            validate_intent(intent.as_dict(), journal)
        except Exception:
            raise ChannelError("current_journal_not_confirmed") from None
        try:
            if kind == "task":
                new = self._store.claim_delivery(intent.as_dict(), journal,
                                                 trusted_source=coordinator)
            else:
                # The public delivery_state projection has no original intent
                # digest. Read the immutable reservation from the existing
                # manifest-bound store on this pinned schema, without creating
                # a claim from an ACK or impersonating the coordinator. No
                # supported RelayStore operation deletes or rebinds a claim.
                with self._store._tx() as db:
                    self._store._check_manifest(db)
                    row = db.execute(
                        "SELECT intent_digest,claim_source,receipt_source FROM "
                        "ssfx_relay_deliveries WHERE operation=?",
                        (intent.operation_id,)).fetchone()
                    _need(row == (intent.sha256, coordinator, intent.host_id),
                          "prior_claim_not_confirmed")
                # Even a late ACK/health for an UNKNOWN operation is only
                # advisory metadata; it never alters the delivery state.
                new = self._store.record_untrusted(
                    envelope["message_id"], hashlib.sha256(wire).hexdigest(), source)
        except ChannelError:
            raise
        except (InvalidEvent, ValueError):
            raise ChannelError("relay_rejected") from None
        except Exception:
            # Missing/uncertain storage result does not authorize another send.
            raise ChannelError("outcome_unknown") from None
        return _receipt("recorded" if new else "duplicate", envelope, intent), key

    def receive(self, wire, mac):
        """Return transport-only metadata. No handler executes the referenced task."""
        result, _ = self._accept(wire, mac)
        return result


def _one(headers, name):
    values = headers.get_all(name, [])
    _need(len(values) == 1, "invalid_headers")
    return values[0]


def _length(headers, maximum):
    _need(not headers.get_all("Transfer-Encoding") and not headers.get_all("Content-Encoding"),
          "invalid_headers")
    length = _one(headers, "Content-Length")
    _need(re.fullmatch(r"[1-9][0-9]{0,4}", length, re.ASCII) is not None,
          "invalid_length")
    n = int(length)
    _need(n <= maximum, "invalid_size")
    return n


class _LoopServer(HTTPServer):
    def server_bind(self):
        # HTTPServer's default getfqdn() is not needed for a literal local socket.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request, client_address):
        pass  # No requests, keys, private addresses or exceptions in logs.


def make_server(receiver, port=0):
    """Return a bound IPv4 loopback server. Caller owns serving and closing it."""
    _need(isinstance(receiver, ChannelReceiver), "invalid_receiver")
    _need(type(port) is int and 0 <= port <= 65535, "invalid_port")

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"
        timeout = 2.0

        def log_message(self, fmt, *args):
            pass

        def _reply(self, code, raw, tag=None):
            self.close_connection = True
            self.send_response_only(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.send_header("Cache-Control", "no-store")
            if tag is not None:
                self.send_header("X-SSFX-MAC", tag)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(raw)

        def send_error(self, code, message=None, explain=None):
            self._reply(code, b'{"status":"rejected"}')

        def do_POST(self):
            if self.path != _PATH:
                self.send_error(404)
                return
            try:
                _need(self.client_address[0] == _HOST and
                      _one(self.headers, "Host") in (_HOST, f"{_HOST}:{self.server.server_port}"),
                      "invalid_host")
                _need(not self.headers.get_all("Expect") and not self.headers.get_all("Origin"),
                      "invalid_headers")
                _need(_one(self.headers, "Content-Type") == "application/json", "invalid_headers")
                tag = _one(self.headers, "X-SSFX-MAC")
                n = _length(self.headers, MAX_WIRE)
                wire = self.rfile.read(n)
                _need(len(wire) == n, "invalid_size")
                result, key = receiver._accept(wire, tag)
                raw = _dump(result)
                _need(len(raw) <= _MAX_REPLY, "invalid_size")
            except ChannelError as err:
                code = (413 if err.code == "invalid_size" else
                        403 if err.code in ("authentication_failed", "wrong_source",
                                            "intent_not_approved") else
                        409 if err.code in ("relay_rejected", "prior_claim_not_confirmed") else
                        503 if err.code == "outcome_unknown" else 400)
                self.send_error(code)
                return
            except (OSError, EOFError):
                self.close_connection = True
                return
            self._reply(200, raw, _reply_mac(wire, raw, key))

    return _LoopServer((_HOST, port), Handler)


def send_once(port, envelope, key, timeout=1.0):
    """One local POST, no redirect, proxy, retry, or fallback on any outcome.

    A reply authenticates only receipt by this local prototype. An error/timeout
    does not establish non-execution. Reconcile the original operation offline.
    """
    connection = None
    try:
        _need(type(port) is int and 1 <= port <= 65535, "invalid_port")
        _need(type(timeout) in (int, float) and math.isfinite(timeout) and 0 < timeout <= 30,
              "invalid_timeout")
        wire = canonical_envelope(envelope)
        # Bind correlation to the exact submitted bytes, not a mutable caller dict.
        sent = _parse(wire, MAX_WIRE)
        intent = _validated(sent)
        tag = sign(wire, key)
        connection = http.client.HTTPConnection(_HOST, port, timeout=timeout)
        connection.request("POST", _PATH, body=wire, headers={
            "Content-Type": "application/json", "X-SSFX-MAC": tag, "Connection": "close"})
        response = connection.getresponse()
        _need(response.status == 200 and
              _one(response.headers, "Content-Type") == "application/json", "unverified_reply")
        n = _length(response.headers, _MAX_REPLY)
        tag = _one(response.headers, "X-SSFX-MAC")
        raw = response.read(n)
        _need(len(raw) == n and _matches(_HASH, tag) and
              hmac.compare_digest(tag, _reply_mac(wire, raw, key)), "unverified_reply")
        for status in ("recorded", "duplicate"):
            expected = _receipt(status, sent, intent)
            if raw == _dump(expected):
                return expected
        return _unknown()
    except (ChannelError, OSError, EOFError, http.client.HTTPException, OverflowError):
        return _unknown()
    finally:
        if connection is not None:
            connection.close()
