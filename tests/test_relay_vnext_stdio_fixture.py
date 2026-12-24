"""Read-only, local binary-pipe framing around the pinned modern MCP fixture."""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from ssfx.relay_vnext.mcp import FixtureMCP, PROTOCOL_VERSION, MAX_FRAME
from ssfx.relay_vnext.results import ResultLedger
from ssfx.relay_vnext.security import Assignment, Grant, HostIdentity
from ssfx.relay_vnext.service import FixtureService

if find_spec("ssfx.relay_vnext.stdio_fixture"):
    from ssfx.relay_vnext.stdio_fixture import ReadOnlyStdio
else:
    ReadOnlyStdio = None


class ReadOnlyStdioContract(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(ReadOnlyStdio, "read-only STDIO fixture adapter missing")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = FixtureService(Path(self.tmp.name) / "fixture.sqlite")
        self.store = self.service._store
        for subject, role in (("coord", "coordinator"), ("worker", "worker"),
                              ("observer", "observer"), ("reviewer", "reviewer"),
                              ("adapter", "adapter")):
            self.service.configure_grant(Grant(subject, "p", "q", role, 1))
        self.service.seed_fixture(Assignment("p", "q", "t", "worker", "observer",
                                  "reviewer", "adapter"), "a1", "ab" * 32)
        selector = {"v":1,"method":"submit","project":"p","queue":"q","key":"submit","version":0}
        self.service.handle(json.dumps(selector).encode(), {"approval_id":"a1","task_id":"t",
            "recipient":"worker","digest":"ab" * 32}, HostIdentity("coord",1))
        self.handler = FixtureMCP(self.service, results=ResultLedger(self.store), extended=True)
        self.adapter = ReadOnlyStdio(self.handler, identity=HostIdentity("worker",1))
        self.meta = {"io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION,
                     "io.modelcontextprotocol/clientCapabilities": {}}

    def frame(self, method, params=None, *, rid=1, notification=False, meta=None):
        body = {"jsonrpc":"2.0","method":method,
                "params": {"_meta":self.meta if meta is None else meta, **(params or {})}}
        if not notification:
            body["id"] = rid
        return json.dumps(body, separators=(",",":")).encode("utf-8")

    def tool(self, name, args, **kw):
        return self.frame("tools/call", {"name":name,"arguments":args}, **kw)

    def decode(self, raw):
        self.assertIs(type(raw), bytes)
        self.assertLessEqual(len(raw), MAX_FRAME)
        self.assertNotIn(b"\n", raw)
        self.assertNotIn(b"\r", raw)
        return json.loads(raw)

    def test_modern_discovery_and_exact_read_only_descriptors(self):
        discover = self.decode(self.adapter.handle(self.frame("server/discover")))
        self.assertEqual(discover["result"]["supportedVersions"], [PROTOCOL_VERSION])
        self.assertEqual(discover["result"]["capabilities"], {"tools":{}})
        self.assertEqual(discover["result"]["resultType"], "complete")
        tools = self.decode(self.adapter.handle(self.frame("tools/list")))["result"]
        names = {t["name"] for t in tools["tools"]}
        self.assertEqual(names, {"relay_status","relay_whoami"})
        self.assertEqual(len(tools["tools"]),2)
        for t in tools["tools"]:
            self.assertIs(t["annotations"]["readOnlyHint"], True)
            self.assertIs(t["inputSchema"]["additionalProperties"], False)
            self.assertIs(t["outputSchema"]["additionalProperties"], False)
        self.assertEqual(tools["ttlMs"],0)
        self.assertEqual(tools["cacheScope"],"private")

    def test_calls_are_fictional_scoped_reads_not_execution_proof(self):
        who = self.decode(self.adapter.handle(self.tool("relay_whoami", {"project":"p","queue":"q"})))
        self.assertEqual(who["result"]["structuredContent"]["subject"], "worker")
        self.assertEqual(who["result"]["structuredContent"]["role"], "worker")
        reply = self.decode(self.adapter.handle(self.tool("relay_status",
                {"project":"p","queue":"q","task":"t"})))["result"]
        data = reply["structuredContent"]
        self.assertEqual(data["state"],"QUEUED")
        self.assertIs(data["fixture_only"],True)
        self.assertIs(data["external_execution_verified"],False)
        self.assertNotIn("approval_id",data)
        self.assertNotIn("digest",data)
        self.assertNotIn("facts",data)
        for task in ("other", "../private"):
            r = self.decode(self.adapter.handle(self.tool("relay_status",
                    {"project":"p","queue":"q","task":task})))
            self.assertTrue("error" in r or r["result"]["isError"])

    def test_write_tools_inbox_and_legacy_methods_never_reach_handler(self):
        names = ("relay_submit","relay_claim","relay_inbox","relay_report_result",
                 "relay_report_verify","report.arm","relay_enroll","shell","unknown")
        methods = ("initialize","notifications/initialized","ping","resources/list",
                   "prompts/list","report.arm","execute")
        with patch.object(FixtureMCP,"handle",side_effect=AssertionError("not allowed")) as inner:
            for name in names:
                self.assertIn("error",self.decode(self.adapter.handle(self.tool(name,{}))))
            for method in methods:
                self.assertIn("error",self.decode(self.adapter.handle(self.frame(method))))
            inner.assert_not_called()

    def test_notifications_do_not_call_handler_or_reply(self):
        with patch.object(FixtureMCP,"handle",side_effect=AssertionError("notification")) as inner:
            for method in ("server/discover","tools/list","initialize"):
                self.assertIsNone(self.adapter.handle(self.frame(method,notification=True)))
            self.assertIsNone(self.adapter.handle(self.tool("relay_submit",{},notification=True)))
            self.assertIsNone(self.adapter.handle(self.tool("relay_status",{
                "project":"p","queue":"q","task":"t"},notification=True)))
            inner.assert_not_called()

    def test_duplicate_json_utf8_batch_and_bool_ids_denied_before_handler(self):
        good = self.frame("tools/list")
        malformed = [good.replace(b'"id":1',b'"id":1,"id":2'),
                     good.replace(b'"params":{',b'"params":{"_meta":{},'),
                     b'\xff', b'[]', b'{"a":NaN}', b'{"x":1e9999}',
                     b'{}', good.replace(b'"id":1',b'"id":true'), good+b"\r", good+b"\n",
                     good[:-1]+b',"identity":"coord"}']
        with patch.object(FixtureMCP,"handle",side_effect=AssertionError("malformed")) as inner:
            for frame in malformed:
                with self.subTest(frame=frame[:80]):
                    self.assertIn("error",self.decode(self.adapter.handle(frame)))
            inner.assert_not_called()

    def test_fixed_member_identity_and_current_scope_rechecked(self):
        fake = dict(self.meta, subject="coord", identity={"subject":"coord","epoch":10})
        reply = self.decode(self.adapter.handle(self.tool("relay_whoami",
                  {"project":"p","queue":"q"},meta=fake)))
        self.assertEqual(reply["result"]["structuredContent"]["subject"],"worker")
        self.service.revoke("worker","p","q")
        after = self.decode(self.adapter.handle(self.tool("relay_whoami",
                   {"project":"p","queue":"q"})))
        self.assertTrue(after["result"]["isError"])
        with self.assertRaises(ValueError):
            ReadOnlyStdio(self.handler,identity=HostIdentity("adapter",1,"internal"))
        with self.assertRaises(ValueError):
            ReadOnlyStdio(FixtureMCP(self.service),identity=HostIdentity("worker",1))
        with self.assertRaises(ValueError):
            ReadOnlyStdio(self.handler,identity={"subject":"coord","epoch":1})

    def test_version_checks_still_use_pinned_modern_handler(self):
        meta = dict(self.meta)
        meta["io.modelcontextprotocol/protocolVersion"] = "2024-11-05"
        for frame in (self.frame("server/discover",meta=meta),
                      self.frame("tools/list",meta=meta),
                      self.tool("relay_whoami",{"project":"p","queue":"q"},meta=meta)):
            reply = self.decode(self.adapter.handle(frame))
            self.assertEqual(reply["error"]["code"], -32022)
            self.assertEqual(reply["error"]["data"], {"supported":[PROTOCOL_VERSION],
                                                     "requested":"2024-11-05"})
        for invalid in ("not-a-date", "../private", "x"*512, True, None):
            bad_meta = dict(self.meta)
            bad_meta["io.modelcontextprotocol/protocolVersion"] = invalid
            reply = self.decode(self.adapter.handle(self.frame("server/discover",meta=bad_meta)))
            self.assertEqual(reply["error"]["code"], -32602)
            self.assertNotIn("data",reply["error"])
        self.assertIn("error",self.decode(self.adapter.handle(self.frame("tools/list",meta={}))))
        self.assertIn("error",self.decode(self.adapter.handle(self.tool("relay_status",
            {"project":"p","queue":"q","task":"t","file_path":"/tmp/secret"}))))

    def test_multiple_binary_lines_single_reply_per_request_no_stdout_logs(self):
        line1 = self.frame("server/discover",rid=8)
        line2 = self.frame("tools/list",notification=True)
        line3 = self.tool("relay_status",{"project":"p","queue":"q","task":"t"},rid=9)
        inbound = io.BytesIO(line1+b"\n"+line2+b"\n"+b"{}\n"+line3+b"\n")
        outbound = io.BytesIO()
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            self.adapter.serve(inbound,outbound)
        self.assertEqual(stdout.getvalue(),"")
        self.assertEqual(stderr.getvalue(),"")
        lines = outbound.getvalue().splitlines()
        self.assertEqual(len(lines),3)
        self.assertEqual([self.decode(x)["id"] for x in lines],[8,None,9])
        self.assertTrue(outbound.getvalue().endswith(b"\n"))

    def test_overlong_and_unterminated_frame_fail_stop_without_tail(self):
        good = self.frame("tools/list")
        for data in (b" "*(MAX_FRAME+1)+b"\n"+good+b"\n", good):
            output = io.BytesIO()
            with patch.object(FixtureMCP,"handle",side_effect=AssertionError("framing")) as inner:
                self.adapter.serve(io.BytesIO(data),output)
                inner.assert_not_called()
            lines = output.getvalue().splitlines()
            self.assertEqual(len(lines),1)
            self.assertIn("error",self.decode(lines[0]))

    def test_kernel_pipe_and_privileged_tables_stay_unchanged(self):
        with self.store._tx(write=False) as db:
            before = tuple(db.execute("SELECT COUNT(*) FROM "+t).fetchone()[0] for t in (
                "tasks","service_claims","service_replies","service_cursors","fixture_results",
                "fixture_result_verdicts","facts"))
        original = self.store.snapshot("t")
        read_fd, write_fd = os.pipe()
        with os.fdopen(write_fd,"wb") as w:
            w.write(self.tool("relay_whoami",{"project":"p","queue":"q"})+b"\n")
        output = io.BytesIO()
        with os.fdopen(read_fd,"rb") as r:
            self.adapter.serve(r,output)
        self.assertEqual(self.decode(output.getvalue().rstrip(b"\n"))["result"]
                         ["structuredContent"]["subject"],"worker")
        self.adapter.handle(self.tool("relay_status",{"project":"p","queue":"q","task":"t"}))
        self.adapter.handle(self.frame("tools/list"))
        with self.store._tx(write=False) as db:
            after = tuple(db.execute("SELECT COUNT(*) FROM "+t).fetchone()[0] for t in (
                "tasks","service_claims","service_replies","service_cursors","fixture_results",
                "fixture_result_verdicts","facts"))
        self.assertEqual(after,before)
        self.assertEqual(self.store.snapshot("t"),original)
