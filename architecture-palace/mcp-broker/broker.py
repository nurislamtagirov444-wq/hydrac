"""P02: fixture-only, single-attempt tools/call adapter. No network transports."""
import hashlib
import json
import multiprocessing as mp
import re
import threading
import time

ID = re.compile(r"[a-z0-9][a-z0-9_.-]{0,47}", re.ASCII)
REQUEST_LIMIT = 1024
REPLY_LIMIT = 1024
RECEIPT_LIMIT = 512
# Local, pinned contracts. Server advertisements cannot add capabilities.
TOOLS = {
    ("catalog", "read"): ("item", ("manual", "status")),
    ("build", "inspect"): ("target", ("debug", "release")),
}
DEFAULT_GRANTS = frozenset({
    ("fixture-a", "catalog", "read"), ("fixture-a", "build", "inspect"),
    ("fixture-b", "catalog", "read"),
})


def encode(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"),
                      sort_keys=True, allow_nan=False).encode("ascii")


def _unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def _object(raw, limit):
    if type(raw) is not bytes or not 1 <= len(raw) <= limit:
        raise ValueError("length/type")
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if type(obj) is not dict:
        raise ValueError("not an object")
    return obj


def _keys(obj, *keys):
    return type(obj) is dict and obj.keys() == set(keys)


def _identifier(s):
    return type(s) is str and len(s) <= 48 and ID.fullmatch(s) is not None


def _validate(profile, server, req):
    if not (_identifier(profile) and _identifier(server)
            and _keys(req, "jsonrpc", "id", "method", "params")
            and req["jsonrpc"] == "2.0" and _identifier(req["id"])
            and req["method"] == "tools/call"):
        return None
    p = req["params"]
    if not _keys(p, "name", "arguments") or not _identifier(p["name"]):
        return None
    tool = p["name"]
    schema = TOOLS.get((server, tool))
    if schema is None:
        return None
    key, choices = schema
    args = p["arguments"]
    if not _keys(args, key) or args[key] not in choices:
        return None
    return tool


def _fixture(reply, server, raw, scenario):
    """Fixed in-package handlers only, started via spawn. Never load a plugin."""
    try:
        req = _object(raw, REQUEST_LIMIT)
        if scenario == "timeout":
            time.sleep(60)
            return
        if scenario == "close":
            return
        if scenario == "oversize":
            reply.send_bytes(b"x" * (REPLY_LIMIT + 1))
            return
        p = req["params"]
        if server == "catalog" and p["name"] == "read":
            value = "catalog:" + p["arguments"]["item"]
        elif server == "build" and p["name"] == "inspect":
            value = "build:" + p["arguments"]["target"]
        else:
            return
        msg = {"id": req["id"] if scenario != "wrong-id" else "",
               "jsonrpc": "2.0", "result": {"isError": False, "content": [
                   {"type": "text", "text": value}]}}
        reply.send_bytes(encode(msg))
    finally:
        reply.close()


def _result(raw, req, server, tool):
    obj = _object(raw, REPLY_LIMIT)
    if not (_keys(obj, "jsonrpc", "id", "result") and obj["jsonrpc"] == "2.0"
            and obj["id"] == req["id"] and _keys(obj["result"], "isError", "content")
            and obj["result"]["isError"] is False):
        raise ValueError("unexpected envelope")
    content = obj["result"]["content"]
    if type(content) is not list or len(content) != 1 or not _keys(content[0], "type", "text"):
        raise ValueError("unexpected content")
    key, _ = TOOLS[server, tool]
    if content[0] != {"type": "text", "text": server + ":" + req["params"]["arguments"][key]}:
        raise ValueError("wrong fixture output")


def _receipt(stage, reason, revision, request_id="", digest=""):
    data = {"stage": stage, "reason": reason, "policy_revision": revision,
            "request_id": request_id, "fixture_reply_sha256": digest}
    assert len(encode(data)) <= RECEIPT_LIMIT
    return data


class Broker:
    """Trusted owner supplies grants. A caller cannot set grants or scenarios via JSON."""

    def __init__(self, grants=(), *, timeout_ms=3000, scenario="normal"):
        if type(timeout_ms) is not int or not 10 <= timeout_ms <= 10000:
            raise ValueError("invalid deadline")
        if scenario not in ("normal", "timeout", "close", "oversize", "wrong-id"):
            raise ValueError("unknown scenario")
        self._grants = set()
        for row in grants:
            if (type(row) is not tuple or len(row) != 3 or not all(_identifier(v) for v in row)
                    or row[1:] not in TOOLS):
                raise ValueError("invalid fixture grant")
            self._grants.add(row)
        self._ms, self._scenario = timeout_ms, scenario
        self._rev = 1
        self._lock = threading.Lock()
        self._slot = threading.Lock()
        self._ctx = mp.get_context("spawn")

    def revoke(self, profile, server, tool):
        """Trusted control plane only; affects future starts, not a call already started."""
        with self._lock:
            key = (profile, server, tool)
            if key in self._grants:
                self._grants.remove(key)
                self._rev += 1
            return self._rev

    def call(self, profile, server, raw, *, policy_revision):
        """profile/server are independently bound by the caller, not selected from raw."""
        try:
            req = _object(raw, REQUEST_LIMIT)
            tool = _validate(profile, server, req)
        except (ValueError, RecursionError):
            tool = None
        with self._lock:
            rev = self._rev
            if type(policy_revision) is not int or policy_revision != rev:
                return _receipt("denied", "stale-policy", rev)
            if tool is None:
                return _receipt("denied", "invalid-contract", rev)
            rid = req["id"]
            if (profile, server, tool) not in self._grants:
                return _receipt("denied", "not-granted", rev, rid)
        if not self._slot.acquire(blocking=False):
            return _receipt("denied", "busy", rev, rid)
        rx = tx = worker = None
        try:
            with self._lock:  # authorization and handing request to child form one boundary
                rev = self._rev
                if policy_revision != rev:
                    return _receipt("denied", "stale-policy", rev, rid)
                if (profile, server, tool) not in self._grants:
                    return _receipt("denied", "not-granted", rev, rid)
                rx, tx = self._ctx.Pipe(duplex=False)
                worker = self._ctx.Process(target=_fixture,
                                           args=(tx, server, raw, self._scenario), daemon=True)
                deadline = time.monotonic() + self._ms / 1000
                worker.start()
                tx.close()
            if not rx.poll(max(0, deadline - time.monotonic())):
                return _receipt("unknown", "timeout", rev, rid)
            reply = rx.recv_bytes(REPLY_LIMIT)
            _result(reply, req, server, tool)
            if time.monotonic() >= deadline:
                return _receipt("unknown", "timeout", rev, rid)
            return _receipt("completed", "fixture-result", rev, rid, hashlib.sha256(reply).hexdigest())
        except (OSError, EOFError, ValueError, RuntimeError, RecursionError):
            # A local delivery fault or unusable result cannot establish non-execution.
            return _receipt("unknown", "no-valid-receipt", rev, rid)
        finally:
            try:
                if tx is not None:
                    tx.close()
                if rx is not None:
                    rx.close()
                if worker is not None and worker.pid is not None:
                    if worker.is_alive():
                        worker.kill()
                    worker.join(timeout=1)
                    if not worker.is_alive():
                        worker.close()
            finally:
                self._slot.release()


def request(request_id, tool, arguments):
    return encode({"jsonrpc": "2.0", "method": "tools/call", "id": request_id,
                   "params": {"name": tool, "arguments": arguments}})

if __name__ == "__main__":
    # Offline smoke: public fixture constants only. No shell/network calls.
    sample = Broker(DEFAULT_GRANTS, timeout_ms=10000)
    for profile, server, raw in (
        ("fixture-a", "catalog", request("demo-1", "read", {"item": "manual"})),
        ("fixture-b", "build", request("demo-2", "inspect", {"target": "debug"})),
        ("fixture-a", "build", request("demo-3", "inspect", {"target": "debug"})),
    ):
        print(encode(sample.call(profile, server, raw, policy_revision=1)).decode("ascii"))
