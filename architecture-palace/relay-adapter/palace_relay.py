"""P03: one read-only operation against an existing, trusted Relay fixture.

The operator supplies the fixture root and pins the upstream package in the
runtime. This module never initializes a fixture, submits a task or retries.
"""
import io
import json
import re
import sys


class Unavailable(ValueError):
    """The snapshot is absent, denied, malformed or unavailable."""


def require(value):
    if not value:
        raise Unavailable("fixture status unavailable")


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result)
        result[key] = value
    return result


UPSTREAM = "9a1bf6aa1ee90c5205038c740fab435abc6b9288"
PREFIX = "io.modelcontextprotocol/"
MAX_INT = 2 ** 53 - 1
# Wire semantics from the pinned Relay facade. A state is never a permission.
STATES = {"QUEUED": (False, False), "CLAIMED": (True, False),
          "UNKNOWN": (True, True), "RELEASED": (False, True),
          "CONFLICT": (True, True)}


def request(task):
    require(type(task) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", task))
    params = {"name": "relay_status", "arguments": {
        "project": "relay-demo", "queue": "local", "task": task},
        "_meta": {PREFIX + "protocolVersion": "2026-07-28",
                  PREFIX + "clientCapabilities": {}}}
    # Exactly one request per in-memory stream: the id needs no global meaning.
    return (json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                        "params": params}, separators=(",", ":")) + "\n").encode("ascii")


def project(raw, task):
    """Accept only the expected complete, single-frame fixture response."""
    require(type(raw) is bytes and 1 < len(raw) <= 65537 and raw.endswith(b"\n")
            and raw.count(b"\n") == 1 and b"\r" not in raw)
    msg = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    require(type(msg) is dict and msg.keys() == {"jsonrpc", "id", "result"}
            and msg["jsonrpc"] == "2.0" and type(msg["id"]) is int and msg["id"] == 1)
    body = msg["result"]
    require(type(body) is dict and body.keys() == {
        "resultType", "_meta", "content", "isError", "structuredContent"}
        and body["resultType"] == "complete" and body["isError"] is False
        and body["_meta"] == {PREFIX + "serverInfo": {
            "name": "relay-vnext-fixture", "version": "0.2.0"}})
    row = body["structuredContent"]
    require(type(row) is dict and row.keys() == {"task_id", "state", "held",
            "spent", "epoch", "revision", "fixture_only", "external_execution_verified"}
            and row["task_id"] == task and row["fixture_only"] is True
            and row["external_execution_verified"] is False and type(row["state"]) is str
            and row["state"] in STATES)
    held, spent = STATES[row["state"]]
    require(row["held"] is held and row["spent"] is spent
            and type(row["revision"]) is int and 1 <= row["revision"] <= MAX_INT
            and type(row["epoch"]) is int
            and (0 if row["state"] == "QUEUED" else 1) <= row["epoch"] <= MAX_INT)
    mirror = json.dumps(row, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    require(body["content"] == [{"type": "text", "text": mirror}])
    return row


def status(root, task="fixture-task"):
    frame = request(task)
    try:
        # Trusted host stages the exact upstream checkout; no auto-download,
        # profile discovery, arbitrary server command, or alternate backend.
        from ssfx.relay_vnext.stdio_fixture_launcher import serve
        writer = io.BytesIO()
        serve(root, "worker-a", io.BytesIO(frame), writer)
        return project(writer.getvalue(), task)
    except Exception:
        raise Unavailable("fixture status unavailable") from None


def main(args):
    if len(args) not in (2, 3) or args[0] != "status":
        print("usage: palace_relay.py status ABSOLUTE_FIXTURE_ROOT [TASK]", file=sys.stderr)
        return 2
    try:
        row = status(*args[1:])
    except Unavailable:
        print("fixture status unavailable", file=sys.stderr)
        return 2
    print(json.dumps(row, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
