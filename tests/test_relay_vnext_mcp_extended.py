"""Opt-in seven-tool local MCP facade; no HTTP, provider or real attestation."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from ssfx.relay_vnext.mcp import FixtureMCP
from ssfx.relay_vnext.results import ResultLedger
from ssfx.relay_vnext.security import Assignment, Grant, HostIdentity
from ssfx.relay_vnext.service import FixtureService


PREFIX = "io.modelcontextprotocol/"
META = {PREFIX+"protocolVersion":"2026-07-28",PREFIX+"clientCapabilities":{}}
SCOPE = {"project":"fixture-project","queue":"fixture-queue"}
BASE_NAMES = {"relay_submit","relay_claim","relay_status"}
EXT_NAMES = BASE_NAMES | {"relay_whoami","relay_inbox","relay_report_result","relay_report_verify"}
FLAGS = {"fixture_only":True,"external_execution_verified":False}
TASK_FIELDS = {"task_id","state","epoch","revision","held","spent"}
REPORT_FIELDS = {"artifact_verified","execution_verified","task_id","epoch","result_version","state"}


def frame(method, params=None, meta=None):
    return json.dumps({"jsonrpc":"2.0","id":9,"method":method,
                       "params":{"_meta":META if meta is None else meta, **(params or {})}},
                      separators=(",",":")).encode()


class ExtendedFacade(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.path = Path(td.name)/"fixture.db"
        self.s = FixtureService(self.path)
        self.results = ResultLedger(self.s._store)
        for actor, role in (("c","coordinator"),("w","worker"),("o","observer"),
                            ("r","reviewer"),("a","adapter"),("x","worker"),("b","owner")):
            self.s.configure_grant(Grant(actor,SCOPE["project"],SCOPE["queue"],role,1))
        self.seed("t","w","a"*64)
        self.mcp = self.extended()

    def extended(self):
        try:
            return FixtureMCP(self.s,results=self.results,extended=True)
        except TypeError as e:
            self.fail("extended MCP profile not implemented")

    def seed(self, task, worker, digest):
        self.s.seed_fixture(Assignment(SCOPE["project"],SCOPE["queue"],task,worker,"o","r","a"),
                            "approval-"+task,digest)

    def reply(self, method, params=None, actor="c", *, epoch=1, channel="member", mcp=None, meta=None):
        target = self.mcp if mcp is None else mcp
        raw = target.handle(frame(method,params,meta),identity=HostIdentity(actor,epoch,channel))
        self.assertIs(type(raw), bytes)
        self.assertLessEqual(len(raw),65536)
        return json.loads(raw)

    def call(self, name, args, actor="c", **kw):
        return self.reply("tools/call",{"name":name,"arguments":args},actor,**kw)

    def good(self, rep):
        self.assertNotIn("error",rep)
        val = rep["result"]
        self.assertEqual(val["resultType"],"complete")
        self.assertIs(val["isError"],False)
        data = val["structuredContent"]
        self.assertEqual({k:data[k] for k in FLAGS},FLAGS)
        self.assertEqual(json.loads(val["content"][0]["text"]),data)
        return data

    def bad(self, rep):
        if "error" in rep:
            return rep["error"]
        val = rep["result"]
        self.assertIs(val["isError"],True)
        self.assertNotIn("structuredContent",val)
        return val

    def submit(self, task="t", worker="w", digest="a"*64, **kw):
        return self.good(self.call("relay_submit",dict(SCOPE,key="submit-"+task,version=0,
                     approval_id="approval-"+task,task_id=task,recipient=worker,digest=digest),**kw))

    def status(self, task="t", actor="c", **kw):
        return self.good(self.call("relay_status",dict(SCOPE,task=task),actor,**kw))

    def claim(self):
        return self.good(self.call("relay_claim",dict(SCOPE,task="t",key="claim-t",version=1),"w"))

    def arm_fixture(self):
        # Trusted harness only; cannot be requested through an MCP tool.
        return self.s.handle(json.dumps(dict(SCOPE,v=1,method="report.arm",task="t",
                              key="fixture-arm",version=2)).encode(),{"epoch":1},
                             HostIdentity("a",1,"internal"))

    def report_args(self, **kw):
        return dict(SCOPE,task="t",key="result-key",version=3,approval_id="approval-t",
                    approval_digest="a"*64,epoch=1,result_version=1,artifact_sha256="b"*64,
                    criteria_sha256="c"*64) | kw

    def report(self, **kw):
        return self.call("relay_report_result",self.report_args(),"w",**kw)

    def verify_args(self, **kw):
        return self.report_args(key="review-key",verdict="accept") | kw

    def counts(self):
        with closing(sqlite3.connect(self.path)) as db:
            return tuple(db.execute("SELECT COUNT(*) FROM "+table).fetchone()[0] for table in
                         ("tasks","outbox","service_replies","facts","fixture_results",
                          "fixture_result_verdicts","service_cursors"))

    def prepared(self):
        self.submit()
        self.claim()
        self.arm_fixture()

    def test_explicit_versioned_profile_and_discovery(self):
        default = FixtureMCP(self.s)
        b = self.reply("tools/list",mcp=default)["result"]
        e = self.reply("tools/list")["result"]
        self.assertEqual({x["name"] for x in b["tools"]},BASE_NAMES)
        desc = {x["name"]:x for x in e["tools"]}
        self.assertEqual(set(desc),EXT_NAMES)
        self.assertEqual(len(e["tools"]),7)
        self.assertNotEqual(b["_meta"][PREFIX+"serverInfo"]["version"],
                            e["_meta"][PREFIX+"serverInfo"]["version"])
        self.assertEqual(self.reply("server/discover")["result"]["capabilities"],{"tools":{}})
        fields = {"relay_whoami":set(SCOPE),"relay_inbox":set(SCOPE)|{"limit","cursor"},
                  "relay_report_result":set(self.report_args()),"relay_report_verify":set(self.verify_args())}
        for name, keys in fields.items():
            schema = desc[name]["inputSchema"]
            self.assertEqual(set(schema["properties"]),keys)
            self.assertEqual(set(schema["required"]),keys-({"cursor"} if name=="relay_inbox" else set()))
            self.assertIs(schema["additionalProperties"],False)
            self.assertIs(desc[name]["annotations"]["readOnlyHint"], name in ("relay_whoami","relay_inbox"))
            self.assertIs(desc[name]["annotations"]["openWorldHint"],False)
        self.bad(self.call("relay_whoami",SCOPE,mcp=default))
        self.bad(self.call("relay_report_result",self.report_args(),"w",mcp=default))
        with self.assertRaises((ValueError,TypeError)):
            FixtureMCP(self.s,extended=True)
        with self.assertRaises((ValueError,TypeError)):
            FixtureMCP(self.s,results=self.results,extended="true")
        with self.assertRaises((ValueError,TypeError)):
            FixtureMCP(self.s,results=self.results,extended=False)
        with self.assertRaises((ValueError,TypeError)):
            FixtureMCP(self.s,results=ResultLedger(FixtureService(self.path.parent/"other.db")._store),extended=True)

    def test_coordinator_and_worker_flow_whoami_inbox_submit_claim(self):
        me = self.good(self.call("relay_whoami",SCOPE,"w"))
        self.assertEqual(me,dict(FLAGS,subject="w",role="worker",epoch=1,**SCOPE))
        empty = self.good(self.call("relay_inbox",dict(SCOPE,limit=10),"w"))
        self.assertEqual(empty,dict(FLAGS,items=[],cursor=None))
        submitted = self.submit()
        self.assertEqual(submitted["state"],"QUEUED")
        for actor in ("c","w","r"):
            view = self.good(self.call("relay_inbox",dict(SCOPE,limit=10),actor))
            self.assertEqual(view["items"],[{k:submitted[k] for k in TASK_FIELDS}])
            self.assertIsNone(view["cursor"])
        claim = self.claim()
        self.assertEqual((claim["state"],claim["spent"],claim["held"]),("CLAIMED",False,True))
        self.assertEqual(self.status(),claim)
        self.assertEqual(self.counts(),(1,1,2,0,0,0,0))

    def test_worker_report_and_independent_fixture_accept_still_hold(self):
        self.prepared()
        before = self.status()
        declared = self.good(self.report())
        self.assertEqual(set(declared),set(FLAGS)|REPORT_FIELDS)
        self.assertEqual(declared["state"],"RESULT_REPORTED")
        self.assertIs(declared["artifact_verified"],False)
        self.assertIs(declared["execution_verified"],False)
        reviewed = self.good(self.call("relay_report_verify",self.verify_args(),"r"))
        self.assertEqual(set(reviewed),set(FLAGS)|REPORT_FIELDS|{"verdict"})
        self.assertEqual((reviewed["state"],reviewed["verdict"]),("FIXTURE_ACCEPTED","accept"))
        self.assertIs(reviewed["artifact_verified"],False)
        self.assertIs(reviewed["execution_verified"],False)
        self.assertEqual(self.status(),before)
        self.assertEqual((before["state"],before["held"],before["spent"]),("UNKNOWN",True,True))
        self.assertEqual(self.counts(),(1,1,5,0,1,1,0))

    def test_fixture_rejection_and_exact_replay_after_reopen(self):
        self.prepared()
        first = self.good(self.report())
        reject = self.verify_args(verdict="reject")
        reviewed = self.good(self.call("relay_report_verify",reject,"r"))
        self.assertEqual(reviewed["state"],"FIXTURE_REJECTED")
        self.s = FixtureService(self.path)
        self.results = ResultLedger(self.s._store)
        self.mcp = self.extended()
        self.assertEqual(self.good(self.report()),first)
        self.assertEqual(self.good(self.call("relay_report_verify",reject,"r")),reviewed)
        self.bad(self.call("relay_report_verify",reject|{"verdict":"accept"},"r"))
        self.bad(self.call("relay_report_result",self.report_args(key="new"),"w"))
        self.assertEqual(self.counts(),(1,1,5,0,1,1,0))
        self.assertTrue(self.status()["held"])

    def test_role_scope_stale_claim_and_revocation_fail_closed(self):
        self.submit()
        self.claim()
        self.bad(self.report())  # not yet armed
        self.arm_fixture()
        for actor in ("c","o","r","x"):
            self.bad(self.call("relay_report_result",self.report_args(),actor))
        for args in (self.report_args(epoch=2),self.report_args(version=2),
                     self.report_args(project="foreign"),self.report_args(approval_id="wrong"),
                     self.report_args(approval_digest="d"*64)):
            self.bad(self.call("relay_report_result",args,"w"))
        self.assertEqual(self.counts(),(1,1,3,0,0,0,0))
        self.good(self.report())
        for actor in ("w","x","c","o"):
            self.bad(self.call("relay_report_verify",self.verify_args(),actor))
        self.bad(self.call("relay_report_verify",self.verify_args(artifact_sha256="d"*64),"r"))
        self.s.revoke("w",SCOPE["project"],SCOPE["queue"])
        self.bad(self.report())
        self.s.configure_grant(Grant("w",SCOPE["project"],SCOPE["queue"],"worker",3))
        self.bad(self.report(epoch=3))
        self.assertEqual(self.counts(),(1,1,4,0,1,0,0))
        self.assertTrue(self.status()["held"])

    def test_inbox_scope_bound_one_use_cursor_and_grant_rotation(self):
        self.seed("u","w","d"*64)
        self.seed("v","x","e"*64)
        self.submit()
        self.submit("u",digest="d"*64)
        self.submit("v","x","e"*64)
        args = dict(SCOPE,limit=1)
        page = self.good(self.call("relay_inbox",args,"w"))
        self.assertEqual([x["task_id"] for x in page["items"]],["t"])
        token = page["cursor"]
        self.assertRegex(token,r"^[0-9a-f]{32}$")
        self.bad(self.call("relay_inbox",dict(args,cursor=token),"c"))
        self.bad(self.call("relay_inbox",dict(args,cursor=token,limit=2),"w"))
        second = self.good(self.call("relay_inbox",dict(args,cursor=token),"w"))
        self.assertEqual([x["task_id"] for x in second["items"]],["u"])
        self.assertIsNone(second["cursor"])
        self.bad(self.call("relay_inbox",dict(args,cursor=token),"w"))
        x = self.good(self.call("relay_inbox",dict(SCOPE,limit=50),"x"))
        self.assertEqual([i["task_id"] for i in x["items"]],["v"])
        token2 = self.good(self.call("relay_inbox",args,"w"))["cursor"]
        self.s.revoke("w",SCOPE["project"],SCOPE["queue"])
        self.bad(self.call("relay_whoami",SCOPE,"w"))
        self.s.configure_grant(Grant("w",SCOPE["project"],SCOPE["queue"],"worker",3))
        self.bad(self.call("relay_inbox",dict(args,cursor=token2),"w",epoch=3))
        self.assertEqual(self.counts(),(3,3,3,0,0,0,0))

    def test_forbidden_calls_and_malformed_extended_args_do_not_mutate(self):
        before = self.counts()
        for name,args in (("relay_whoami",dict(SCOPE,subject="b")),
                          ("relay_inbox",dict(SCOPE,limit=True)),
                          ("relay_inbox",dict(SCOPE,limit=0)),
                          ("relay_inbox",dict(SCOPE,limit=51)),
                          ("relay_inbox",dict(SCOPE,limit=1,cursor="z"*32)),
                          ("relay_report_result",self.report_args(epoch=True)),
                          ("relay_report_result",self.report_args(result_version=1.0)),
                          ("relay_report_result",self.report_args(artifact_sha256="B"*64)),
                          ("relay_report_result",self.report_args(method="report.arm")),
                          ("relay_report_verify",self.verify_args(verdict="approved"))):
            self.bad(self.call(name,args,"w"))
        for name in ("relay_report_arm","relay_report_receipt","report.arm","report.receipt",
                     "relay_enroll","relay_report_heartbeat","relay_report_fail","relay_configure_grant"):
            self.bad(self.call(name,{},"a",channel="internal"))
            self.bad(self.call(name,{}))
        self.bad(self.reply("events/subscribe"))
        self.bad(self.call("relay_inbox",dict(SCOPE,limit=1),"o"))
        self.bad(self.call("relay_whoami",SCOPE,"a",channel="internal"))
        self.assertEqual(self.counts(),before)

    def test_report_and_review_replies_never_echo_binding_or_evidence(self):
        self.prepared()
        report = self.good(self.report())
        review = self.good(self.call("relay_report_verify",self.verify_args(),"r"))
        for public in (report,review,self.status()):
            self.assertNotIn("approval_id",public)
            self.assertNotIn("approval_digest",public)
            self.assertNotIn("artifact_sha256",public)
            self.assertNotIn("criteria_sha256",public)
            self.assertNotIn("worker",public)
            self.assertNotIn("reviewer",public)
            self.assertNotIn("permit",public)
            self.assertIs(public["external_execution_verified"],False)


if __name__ == "__main__":
    unittest.main()
