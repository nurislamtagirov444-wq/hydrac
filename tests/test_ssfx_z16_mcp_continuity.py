"""Pure MCP request/response round trips. No transport, filesystem, or provider."""
import json
import unittest

from ssfx.mcp_continuity import ContinuityMCP, MAX_FRAME, MAX_IDS, PROTOCOL_VERSION


REV = "a" * 40
OTHER = "b" * 40
STAMP = "2026-12-23T12:00:00Z"
REF = (
    "https://github.com/nurislamtagirov444-wq/hydrac/"
    "blob/" + REV + "/research/private-evidence-marker.md"
)
TITLE = "private-title-marker"
NOTE = "private-remaining-marker"
OP = "private-operation-marker"
EXCEPTION_TEXT = "private-loader-error-marker"


def fixture():
    return {
        "journal": {
            "schema": 1,
            "scope": "SS-FX numbered task sequence",
            "tasks": [{
                "number": 1,
                "title": TITLE,
                "reported": False,
                "implementation": "in_progress",
                "acceptance": "pending",
                "evidence": [REF],
                "remaining": NOTE,
            }],
        },
        "revision": REV,
        "observed_at": STAMP,
        "as_of": STAMP,
        "max_age_s": 60,
    }


def encode(obj):
    return json.dumps(obj, separators=(",", ":"), allow_nan=False).encode("utf-8")


class MCPContinuityTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = fixture()
        self.loads = 0
        self.seq = 0
        self.session = ContinuityMCP(self.load, authorized=True)

    def load(self):
        self.loads += 1
        return self.snapshot

    def request(self, method, params=None, *, ident=None):
        if ident is None:
            self.seq += 1
            ident = self.seq
        obj = {"jsonrpc": "2.0", "id": ident, "method": method}
        if params is not None:
            obj["params"] = params
        return self.response(encode(obj))

    def response(self, frame):
        raw = self.session.handle(frame)
        self.assertIsInstance(raw, bytes)
        self.assertLessEqual(len(raw), MAX_FRAME)
        out = json.loads(raw.decode("utf-8"))
        self.assertEqual(out["jsonrpc"], "2.0")
        self.assertIn("id", out)
        self.assertNotEqual("result" in out, "error" in out)
        return out

    def init(self, version=PROTOCOL_VERSION):
        return self.request("initialize", {
            "protocolVersion": version,
            "capabilities": {},
            "clientInfo": {"name": "fixture", "version": "1"},
        })

    def ready_notice(self):
        return self.session.handle(encode({
            "jsonrpc": "2.0", "method": "notifications/initialized",
        }))

    def ready(self):
        out = self.init()
        self.assertEqual(out["result"]["protocolVersion"], "2025-11-25")
        self.assertIn("tools", out["result"]["capabilities"])
        self.assertIsNone(self.ready_notice())

    def call(self, *, name="continuity_status", arguments=None, ident=None):
        return self.request("tools/call", {
            "name": name, "arguments": {} if arguments is None else arguments,
        }, ident=ident)

    def projection(self):
        out = self.call()
        self.assertIn("result", out)
        result = out["result"]
        self.assertFalse(result.get("isError", False))
        projection = result["structuredContent"]
        self.assertIsInstance(projection, dict)
        text_blocks = [b["text"] for b in result["content"] if b["type"] == "text"]
        self.assertTrue(any(json.loads(t) == projection for t in text_blocks))
        return projection

    def denied(self, out):
        if "error" in out:
            self.assertIs(type(out["error"]["code"]), int)
            self.assertIsInstance(out["error"]["message"], str)
        else:
            self.assertIs(out["result"].get("isError"), True)
            self.assertNotIn("structuredContent", out["result"])

    def test_handshake_discovery_and_call_are_distinct(self):
        self.ready()
        listing = self.request("tools/list")["result"]
        self.assertEqual([x["name"] for x in listing["tools"]], ["continuity_status"])
        self.assertEqual(listing["tools"][0]["inputSchema"]["type"], "object")
        self.assertNotIn("nextCursor", listing)
        self.assertEqual(self.loads, 0)
        data = self.projection()
        self.assertEqual(self.loads, 1)
        self.assertEqual(data["source_revision"], REV)
        self.assertEqual(data["observed_at"], STAMP)
        self.assertEqual(data["snapshot_freshness"], "FRESH")
        self.assertEqual(data["live_status"], "UNKNOWN")
        self.assertEqual(data["summary"]["task_count"], 1)
        self.assertEqual(data["summary"]["reported_count"], 0)
        for key in ("dispatch", "authority_granted", "retry_allowed"):
            self.assertIs(data[key], False)

    def test_handshake_order_never_loads_early(self):
        self.denied(self.call())
        self.assertIn("result", self.init())
        self.denied(self.call())
        self.assertEqual(self.loads, 0)
        self.assertIsNone(self.ready_notice())
        self.projection()

    def test_newer_protocol_is_not_claimed_or_silently_adopted(self):
        self.assertEqual(self.init("2026-07-28")["error"]["code"], -32004)
        self.assertIsNone(self.ready_notice())
        self.denied(self.call())
        self.assertEqual(self.request("server/discover")["error"]["code"], -32601)
        self.assertEqual(self.loads, 0)

    def test_ping_does_not_read_snapshot(self):
        self.ready()
        self.assertEqual(self.request("ping")["result"], {})
        self.assertEqual(self.loads, 0)

    def test_duplicate_request_id_never_reloads(self):
        self.ready()
        first = self.call(ident="once")
        self.assertIn("structuredContent", first["result"])
        self.denied(self.call(ident="once"))
        self.assertEqual(self.loads, 1)

    def test_malformed_bounded_frames(self):
        frames = (
            b"{",
            b"\xff",
            b"[]",
            b'{"jsonrpc":"2.0","id":9,"id":10,"method":"ping"}',
            b'{"jsonrpc":"2.0","id":9,"method":"ping","params":{"a":1,"a":2}}',
            b'{"jsonrpc":"2.0","id":9,"method":"ping","params":{"x":1e999}}',
            b" " * (MAX_FRAME + 1),
        )
        for raw in frames:
            with self.subTest(length=len(raw)):
                self.denied(self.response(raw))
        self.assertEqual(self.loads, 0)

    def test_unknown_method_or_tool_has_no_authority(self):
        self.ready()
        self.denied(self.request("fixture/not_supported"))
        self.denied(self.call(name="assign_task"))
        self.assertEqual(self.loads, 0)
        self.assertEqual(self.projection()["source_revision"], REV)

    def test_call_does_not_accept_snapshot_location_or_client_authority(self):
        self.ready()
        for args in (
            {"path": "fixture-marker"},
            {"url": "https://example.invalid/fixture-marker"},
            {"authorized": True},
            {"revision": OTHER},
        ):
            with self.subTest(field=next(iter(args))):
                out = self.call(arguments=args)
                self.denied(out)
                self.assertNotIn("fixture-marker", json.dumps(out))
        self.assertEqual(self.loads, 0)

    def test_owner_authorization_defaults_to_denied(self):
        for session in (ContinuityMCP(self.load), ContinuityMCP(self.load, authorized=False)):
            self.session = session
            self.init()
            self.ready_notice()
            self.denied(self.call())
            self.assertEqual(self.loads, 0)

    def test_host_time_and_revision_staleness_not_live_evidence(self):
        self.snapshot.update({
            "as_of": "2026-12-23T12:01:01Z",
            "evidence_checks": [{
                "task": 1, "ref": REF, "revision": OTHER,
                "checked_at": STAMP, "status": "verified",
            }],
            "recoveries": [{
                "task": 1, "operation_id": OP, "revision": REV,
                "checked_at": STAMP, "relay_state": "unknown", "watchdog_state": None,
            }],
        })
        self.ready()
        data = self.projection()
        self.assertEqual(data["snapshot_freshness"], "STALE")
        self.assertEqual(data["live_status"], "UNKNOWN")
        self.assertEqual(data["summary"]["evidence_by_class"]["stale"], 1)
        self.assertEqual(data["summary"]["recoveries_by_recommendation"]["hold_unknown"], 1)
        self.assertIs(data["retry_allowed"], False)
        wire_view = json.dumps(self.call())
        for marker in (TITLE, NOTE, OP, REF, "private-evidence-marker"):
            self.assertNotIn(marker, wire_view)

    def test_no_as_of_is_unknown_not_fresh(self):
        del self.snapshot["as_of"]
        self.ready()
        self.assertEqual(self.projection()["snapshot_freshness"], "UNKNOWN")

    def test_future_capture_is_unknown(self):
        self.snapshot["as_of"] = "2026-12-23T11:59:59Z"
        self.ready()
        self.assertEqual(self.projection()["snapshot_freshness"], "UNKNOWN")

    def test_loader_exception_is_a_sanitized_tool_error(self):
        def broken():
            raise ValueError(EXCEPTION_TEXT)

        self.session = ContinuityMCP(broken, authorized=True)
        self.ready()
        out = self.call()
        self.denied(out)
        self.assertNotIn(EXCEPTION_TEXT, json.dumps(out))

    def test_invalid_snapshot_cannot_yield_an_apparently_verified_revision(self):
        self.snapshot["revision"] = "private-invalid-revision-marker"
        self.ready()
        out = self.call()
        self.denied(out)
        self.assertNotIn("private-invalid-revision-marker", json.dumps(out))

    def test_id_types_and_session_limit(self):
        self.assertEqual(self.request("ping", ident=1)["result"], {})
        self.assertEqual(self.request("ping", ident="1")["result"], {})
        self.denied(self.request("ping", ident=True))
        for i in range(2, MAX_IDS):
            self.assertEqual(self.request("ping", ident=i)["result"], {})
        self.assertEqual(self.request("ping", ident=MAX_IDS)["error"]["code"], -32003)
        self.assertEqual(self.request("ping", ident=1)["error"]["code"], -32600)
        self.assertEqual(self.loads, 0)

    def test_unknown_notifications_do_not_load_or_reply(self):
        self.ready()
        for obj in (
            {"jsonrpc": "2.0", "method": "fixture/not_supported"},
            {"jsonrpc": "2.0", "method": "tools/call",
             "params": {"name": "continuity_status", "arguments": {}}},
        ):
            self.assertIsNone(self.session.handle(encode(obj)))
        self.assertEqual(self.loads, 0)


if __name__ == "__main__":
    unittest.main()
