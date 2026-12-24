"""Offline end-to-end Phase 3 MCP facade tests, no model/network/provider calls."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import importlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from ssfx.relay_vnext.security import Assignment, Grant, HostIdentity
from ssfx.relay_vnext.service import FixtureService


P = "io.modelcontextprotocol/"
VERSION = "2026-07-28"
META = {P + "protocolVersion": VERSION, P + "clientCapabilities": {}}
SCOPE = {"project": "fixture-p", "queue": "fixture-q"}
SUBMIT = dict(SCOPE, key="submit-key", version=0, approval_id="fixture-approval",
              task_id="fixture-task", recipient="fixture-worker", digest="a" * 64)
CLAIM = dict(SCOPE, task="fixture-task", key="claim-key", version=1)
STATUS = dict(SCOPE, task="fixture-task")
PUBLIC_NAMES = {"relay_submit", "relay_claim", "relay_status"}
PROJECTED = {"fixture_only", "external_execution_verified", "task_id", "state",
             "epoch", "revision", "held", "spent"}


def wire(method, params=None, *, rid=7, meta=META, notify=False):
    request = {"jsonrpc": "2.0", "method": method,
               "params": {"_meta": meta, **(params or {})}}
    if not notify:
        request["id"] = rid
    return json.dumps(request, separators=(",", ":"), allow_nan=False).encode("ascii")


class Spy:
    def __init__(self, real):
        self.real = real
        self.calls = []

    def handle(self, raw, payload, identity):
        self.calls.append((json.loads(raw), payload, identity))
        return self.real.handle(raw, payload, identity)


class Facade(unittest.TestCase):
    def setUp(self):
        try:
            mod = importlib.import_module("ssfx.relay_vnext.mcp")
        except ModuleNotFoundError as e:
            if e.name != "ssfx.relay_vnext.mcp":
                raise
            self.fail("fixture MCP facade not implemented")
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.path = Path(td.name) / "fixture.sqlite"
        self.service = FixtureService(self.path)
        self.seed()
        self.spy = Spy(self.service)
        self.mcp = mod.FixtureMCP(self.spy)
        self.facade_type = mod.FixtureMCP

    def seed(self):
        for who, role in (("fixture-coordinator", "coordinator"), ("fixture-worker", "worker"),
                          ("fixture-observer", "observer"), ("fixture-reviewer", "reviewer"),
                          ("fixture-adapter", "adapter"), ("fixture-outsider", "worker"),
                          ("fixture-owner", "owner")):
            self.service.configure_grant(Grant(who, SCOPE["project"], SCOPE["queue"], role, 1))
        self.service.seed_fixture(Assignment(SCOPE["project"], SCOPE["queue"], "fixture-task",
                                  "fixture-worker", "fixture-observer", "fixture-reviewer",
                                  "fixture-adapter"), "fixture-approval", "a" * 64)

    def decode(self, raw, who="fixture-coordinator", *, epoch=1, channel="member"):
        rep = self.mcp.handle(raw, identity=HostIdentity(who, epoch, channel))
        if rep is None:
            return None
        self.assertIs(type(rep), bytes)
        self.assertLessEqual(len(rep), 65536)
        return json.loads(rep)

    def rpc(self, method, params=None, who="fixture-coordinator", **kwargs):
        return self.decode(wire(method, params, **kwargs), who)

    def call(self, name, args, who="fixture-coordinator", **kw):
        return self.rpc("tools/call", {"name": name, "arguments": args}, who, **kw)

    def good(self, rep):
        self.assertEqual(rep["jsonrpc"], "2.0")
        self.assertNotIn("error", rep)
        result = rep["result"]
        self.assertEqual(result["resultType"], "complete")
        self.assertIs(result["isError"], False)
        data = result["structuredContent"]
        self.assertEqual(set(data), PROJECTED)
        self.assertIs(data["fixture_only"], True)
        self.assertIs(data["external_execution_verified"], False)
        self.assertEqual(json.loads(result["content"][0]["text"]), data)
        return data

    def bad(self, rep):
        self.assertNotEqual(rep, None)
        if "error" in rep:
            self.assertNotIn("result", rep)
            self.assertIs(type(rep["error"]["code"]), int)
            return rep["error"]
        result = rep["result"]
        self.assertIs(result["isError"], True)
        self.assertNotIn("structuredContent", result)
        return result

    def ledger(self):
        with closing(sqlite3.connect(self.path)) as db:
            return tuple(db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
                         for table in ("tasks", "outbox", "service_replies", "facts"))

    def submitted(self):
        return self.good(self.call("relay_submit", SUBMIT))

    def test_discover_and_tool_schemas_advertise_only_implemented_tools(self):
        result = self.rpc("server/discover")["result"]
        self.assertEqual(result["resultType"], "complete")
        self.assertEqual(result["supportedVersions"], [VERSION])
        self.assertEqual(result["capabilities"], {"tools": {}})
        listed = self.rpc("tools/list")["result"]
        desc = {r["name"]: r for r in listed["tools"]}
        self.assertEqual(set(desc), PUBLIC_NAMES)
        self.assertEqual(len(listed["tools"]), 3)
        for name, args in (("relay_submit", SUBMIT), ("relay_claim", CLAIM), ("relay_status", STATUS)):
            schema = desc[name]["inputSchema"]
            self.assertEqual(schema["type"], "object")
            self.assertIs(schema["additionalProperties"], False)
            self.assertEqual(set(schema["required"]), set(args))
            self.assertEqual(set(schema["properties"]), set(args))
            self.assertIs(desc[name]["annotations"]["readOnlyHint"], name == "relay_status")
            self.assertIs(desc[name]["annotations"]["openWorldHint"], False)
        self.assertEqual(self.spy.calls, [])
        self.assertEqual(self.ledger(), (0, 0, 0, 0))

    def test_user_flow_coordinator_submits_preseeded_local_task(self):
        # Local intent: "Place my approved fixture task in queue".
        first = self.submitted()
        self.assertEqual((first["state"], first["epoch"], first["revision"]), ("QUEUED", 0, 1))
        self.assertEqual(self.ledger(), (1, 1, 1, 0))
        env, data, identity = self.spy.calls[-1]
        self.assertEqual(env, dict(SCOPE, v=1, method="submit", key="submit-key", version=0))
        self.assertEqual(data, {k: SUBMIT[k] for k in ("approval_id","task_id","recipient","digest")})
        self.assertEqual(identity, HostIdentity("fixture-coordinator", 1))

    def test_user_flow_worker_claims_without_external_start(self):
        # Local intent: "Reserve my assigned fixture task".
        self.submitted()
        claimed = self.good(self.call("relay_claim", CLAIM, "fixture-worker"))
        self.assertEqual((claimed["state"],claimed["epoch"],claimed["revision"],
                          claimed["held"],claimed["spent"]), ("CLAIMED",1,2,True,False))
        self.assertEqual(self.ledger(), (1, 1, 2, 0))
        self.assertEqual(self.spy.calls[-1][1], {})

    def test_user_flow_reviewer_reads_authorized_status(self):
        # Local intent: "Show my assigned fixture task, without modifying it".
        self.submitted()
        self.good(self.call("relay_claim", CLAIM, "fixture-worker"))
        before = self.ledger()
        view = self.good(self.call("relay_status", STATUS, "fixture-reviewer"))
        self.assertEqual(view["state"], "CLAIMED")
        self.assertEqual(self.ledger(), before)

    def test_protocol_version_metadata_notifications_and_rpc_ids(self):
        bad_meta = ({}, {P+"protocolVersion":VERSION}, {P+"clientCapabilities":{}},
                    {P+"protocolVersion":VERSION,P+"clientCapabilities":[]},
                    {P+"protocolVersion":"2025-11-25",P+"clientCapabilities":{}})
        for meta in bad_meta:
            with self.subTest(meta=meta):
                self.bad(self.rpc("tools/call", {"name":"relay_submit","arguments":SUBMIT},meta=meta))
        for rid in (None, True, 1.5, {}, [], "x"*97, 2**53):
            self.bad(self.rpc("tools/call", {"name":"relay_submit","arguments":SUBMIT},rid=rid))
        self.assertIsNone(self.decode(wire("tools/call",{"name":"relay_submit","arguments":SUBMIT},notify=True)))
        self.bad(self.rpc("initialize"))
        self.assertEqual(self.spy.calls, [])
        self.assertEqual(self.ledger(), (0,0,0,0))

    def test_malformed_nested_json_never_invokes_service(self):
        good = wire("tools/call", {"name":"relay_submit","arguments":SUBMIT})
        for raw in (b"", b"\xff", b"[]" , b"x"*65537, b"{"*2000,
                    good.replace(b'"version":0',b'"version":0,"version":0'),
                    good.replace(b'"version":0',b'"version":NaN'),
                    good.replace(b'"version":0',b'"version":1e9999'),
                    good.replace(b'"id":7',b'"id":7,"id":8')):
            with self.subTest(raw=raw[:80]):
                self.bad(self.decode(raw))
        self.assertEqual(self.spy.calls, [])
        self.assertEqual(self.ledger(), (0,0,0,0))

    def test_invalid_args_and_unknown_methods_stop_at_facade(self):
        for changed in (dict(SUBMIT, subject="fixture-owner"),dict(SUBMIT, method="report.arm"),
                        dict(SUBMIT, version=True),dict(SUBMIT, version=0.0),
                        dict(SUBMIT, version=1),dict(SUBMIT, digest="A"*64),
                        dict(SUBMIT, task_id="x"*97),dict(SUBMIT, task_id="t\n"),
                        dict(SUBMIT, role="owner"),dict(SUBMIT, channel="internal"),
                        {k:v for k,v in SUBMIT.items() if k != "digest"},[],None):
            self.bad(self.call("relay_submit", changed))
        for name in ("report.arm","report.receipt","relay_report_arm","relay_report_receipt",
                     "relay_whoami","relay_inbox","relay_report_heartbeat","relay_report_fail",
                     "relay_report_result","relay_report_verify","relay_enroll","relay_configure_grant"):
            self.bad(self.call(name, {}))
        for method in ("report.arm","report.receipt","events/list","events/subscribe","events/unsubscribe"):
            self.bad(self.rpc(method))
        self.assertEqual(self.spy.calls, [])
        self.assertEqual(self.ledger(), (0,0,0,0))

    def test_internal_channel_and_body_identity_spoof_do_not_grant_access(self):
        self.bad(self.decode(wire("tools/call",{"name":"relay_submit","arguments":SUBMIT}),
                             channel="internal"))
        self.assertEqual(self.spy.calls, [])
        forged = dict(META, role="coordinator", subject="fixture-coordinator", channel="internal")
        self.bad(self.call("relay_submit", SUBMIT, "fixture-outsider", meta=forged))
        self.assertEqual(self.ledger(), (0,0,0,0))

    def test_denial_for_foreign_missing_and_wrong_role_is_neutral(self):
        self.submitted()
        wrong = self.bad(self.call("relay_status", STATUS, "fixture-outsider"))
        missing = self.bad(self.call("relay_status", dict(STATUS, task="absent"), "fixture-outsider"))
        self.assertEqual(wrong, missing)
        self.bad(self.call("relay_claim", CLAIM, "fixture-coordinator"))
        self.bad(self.call("relay_status", STATUS, "fixture-owner"))
        self.assertEqual(self.ledger(), (1,1,1,0))

    def test_exact_replay_after_reopen_and_revocation_does_not_restore_grant(self):
        original = self.submitted()
        self.good(self.call("relay_claim", CLAIM, "fixture-worker"))
        self.mcp = self.facade_type(FixtureService(self.path))
        self.assertEqual(self.good(self.call("relay_submit",SUBMIT,rid=99)),original)
        self.bad(self.call("relay_submit",dict(SUBMIT,key="fresh")))
        self.bad(self.call("relay_submit",dict(SUBMIT,digest="b"*64)))
        self.assertEqual(self.ledger(), (1,1,2,0))
        self.service.revoke("fixture-coordinator", SCOPE["project"], SCOPE["queue"])
        self.bad(self.call("relay_submit", SUBMIT))
        self.assertEqual(self.ledger(), (1,1,2,0))

    def test_concurrent_claim_and_rpc_id_is_not_idempotency_key(self):
        self.submitted()
        def attempt(key):
            rep = self.call("relay_claim",dict(CLAIM,key=key),"fixture-worker",rid=7)
            return rep.get("result", {}).get("isError")
        with ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(attempt, ("claim-a","claim-b")))
        self.assertCountEqual(result, [False, True])
        self.assertEqual(self.ledger(), (1,1,2,0))

    def test_transaction_error_is_sanitized_and_rollback_visible(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TRIGGER broken_reply BEFORE INSERT ON service_replies "
                       "BEGIN SELECT RAISE(ABORT,'PRIVATE-INTERNAL-FAULT'); END")
        response = self.call("relay_submit",SUBMIT)
        self.bad(response)
        self.assertNotIn("PRIVATE-INTERNAL-FAULT", json.dumps(response))
        self.assertNotIn(str(self.path), json.dumps(response))
        self.assertEqual(self.ledger(), (0,0,0,0))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DROP TRIGGER broken_reply")
        self.assertEqual(self.submitted()["state"], "QUEUED")

    def test_projection_is_minimal_even_after_internal_fixture_observation(self):
        self.submitted()
        self.good(self.call("relay_claim", CLAIM, "fixture-worker"))
        # Only the trusted test harness simulates arm; the facade cannot.
        self.service.handle(json.dumps(dict(SCOPE,v=1,method="report.arm",task="fixture-task",
                     key="fixture-internal-arm",version=2)).encode(), {"epoch":1},
                     HostIdentity("fixture-adapter",1,"internal"))
        view = self.good(self.call("relay_status", STATUS, "fixture-reviewer"))
        self.assertEqual((view["state"],view["held"],view["spent"]), ("UNKNOWN",True,True))
        self.assertNotIn("permit", json.dumps(view))
        self.assertNotIn("approval_id", view)
        self.assertNotIn("digest", view)
        self.assertNotIn("facts", view)


if __name__ == "__main__":
    unittest.main()
