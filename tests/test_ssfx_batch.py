"""Linux, offline. Only the HTTP contract tests may use literal loopback."""
import collections
import concurrent.futures
import http.client
import json
import pathlib
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
from ssfx import batch
from ssfx.batch import Store

GROUP = "fixture-3"
TARGETS = ("fixture/analyst", "fixture/builder", "fixture/reviewer")
ROOT = pathlib.Path(__file__).resolve().parents[1]

class Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = pathlib.Path(self.temp.name)
        self.db = self.directory / "fixture.sqlite"
        self.store = Store(self.db)

    def cli(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "ssfx.batch_cli", *args],
            cwd=ROOT, timeout=60, capture_output=True, text=True, check=False)

class StoreContracts(Base):
    def setUp(self):
        super().setUp()
        # A fixture cannot obtain a provider answer or touch a remote host.
        for name in ("connect","connect_ex"):
            p=mock.patch.object(socket.socket, name, side_effect=AssertionError("fixture tried network"))
            p.start(); self.addCleanup(p.stop)

    def test_exact_fanout_300_receipts_and_replay(self):
        rid="qa-300"; p="Unicode fixture: привет"
        s=self.store.create(rid,GROUP,p,300,4)
        self.assertEqual((s["counts"]["queued"],s["total"],s["provider_calls"]),(300,300,0))
        with mock.patch.object(batch,"JOB_DELAY",0):
            done=self.store.run(rid)
        self.assertEqual((done["state"],done["counts"]["completed"],done["provider_calls"]),("completed",300,0))
        self.assertLessEqual(done["peak_inflight"],4)
        self.assertEqual(sum(done["counts"].values()),300)
        rows=self.store.results(rid)
        self.assertEqual([r["id"] for r in rows],[f"{rid}:{i}" for i in range(1,301)])
        self.assertEqual([r["target"] for r in rows],list(TARGETS)*100)
        self.assertTrue(all(r["status"]=="completed" and isinstance(r["result"],str) and r["result"] for r in rows))
        self.assertEqual(len({r["result"] for r in rows}),300)
        with mock.patch.object(Store,"_fixture",side_effect=AssertionError("replayed completed job")) as dispatch:
            self.store.create(rid,GROUP,p,300,4); self.store.run(rid)
            dispatch.assert_not_called()
        snapshot=self.store.snapshot(rid)
        self.assertEqual(snapshot["mode"],"fixture");self.assertEqual(snapshot["selected"]["id"],rid)
        self.assertEqual(snapshot["jobs"],rows);self.assertEqual(len(snapshot["runs"]),1)

    def test_one_chosen_target_without_fanout(self):
        for group,target in zip(("fixture-analyst","fixture-builder","fixture-reviewer"),TARGETS):
            with self.subTest(group=group):
                summary=self.store.create(group,group,"chosen",5,2)
                self.assertEqual(summary["targets"],[{"id":target,"count":5}])
                with mock.patch.object(batch,"JOB_DELAY",0): self.store.run(group)
                rows=self.store.results(group)
                self.assertEqual(len(rows),5)
                self.assertEqual({r["target"] for r in rows},{target})
                self.assertEqual({r["status"] for r in rows},{"completed"})

    def test_validation_conflicts_and_no_partial_rows(self):
        self.store.create("key",GROUP,"hi",3,2)
        for args in [("key",GROUP,"different",3,2),("key",GROUP,"hi",4,2),("key",GROUP,"hi",3,3),
                     ("bad",GROUP,"a",True,1),("bad",GROUP,"a",0,1),("bad",GROUP,"a",1001,1),
                     ("bad",GROUP,"a",1,True),("bad",GROUP,"a",1,17),("bad",GROUP,"a",1,0),
                     ("bad","absent-group","a",1,1),("bad",GROUP,"\n ",1,1),("bad",GROUP,"я"*4097,1,1),
                     ("bad/id",GROUP,"a",1,1)]:
            with self.subTest(args=args[:2]), self.assertRaises(ValueError): self.store.create(*args)
        snap=self.store.snapshot("key")
        self.assertEqual(len(snap["runs"]),1); self.assertEqual(len(snap["jobs"]),3)
        self.assertTrue(all(r["status"]=="queued" for r in snap["jobs"]))

    def test_transactional_capacity_and_plain_failure(self):
        with mock.patch.object(batch,"MAX_ROWS",5):
            self.store.create("first",GROUP,"hi",3,1)
            with self.assertRaises(ValueError): self.store.create("too-big",GROUP,"hi",3,1)
            self.store.create("fits",GROUP,"hi",2,1)
            with self.assertRaises(ValueError): self.store.create("extra",GROUP,"hi",1,1)
        with mock.patch.object(self.store,"_fixture",side_effect=RuntimeError("test-only")) as f:
            s=self.store.run("fits");self.store.run("fits")
        self.assertEqual((s["counts"]["failed"],f.call_count),(2,2))
        self.assertEqual({r["id"] for r in self.store.snapshot()["runs"]},{"first","fits"})

    def test_overlapping_runners_cap_and_no_duplicate(self):
        rid="racing"; self.store.create(rid,GROUP,"x",18,3)
        entered,release=threading.Event(),threading.Event()
        seen=collections.Counter(); counts={"active":0,"peak":0}; guard=threading.Lock()
        def execute(_store, request, ordinal, target, prompt):
            with guard:
                seen[ordinal]+=1;counts["active"]+=1;counts["peak"]=max(counts["peak"],counts["active"])
                if counts["active"]==3:entered.set()
            try:
                if not release.wait(12):raise AssertionError("test gate timed out")
                return str(ordinal)
            finally:
                with guard:counts["active"]-=1
        with mock.patch.object(Store,"_fixture",execute), concurrent.futures.ThreadPoolExecutor(2) as pool:
            a=pool.submit(self.store.run,rid)
            try:
                self.assertTrue(entered.wait(10),"three actual fixture invocations did not start")
                other=Store(self.db)
                self.assertEqual(other.snapshot(rid)["selected"]["counts"]["unknown"],0)
                b=pool.submit(other.run,rid)
            finally:release.set()
            result=a.result(timeout=30); b.result(timeout=30)
        self.assertEqual(counts["peak"],3);self.assertEqual(result["peak_inflight"],3)
        self.assertEqual(seen,collections.Counter(range(1,19)))
        self.assertEqual(self.store.snapshot(rid)["selected"]["counts"]["completed"],18)

    def test_cancel_only_unclaimed(self):
        rid="cancel-live";self.store.create(rid,GROUP,"x",12,1)
        entered,release=threading.Event(),threading.Event()
        def call(*args):
            entered.set()
            if not release.wait(10):raise RuntimeError("test gate timed out")
            return "finished already running"
        with mock.patch.object(self.store,"_fixture",side_effect=call) as f, concurrent.futures.ThreadPoolExecutor(1) as pool:
            future=pool.submit(self.store.run,rid)
            try:
                self.assertTrue(entered.wait(8)); c=self.store.cancel(rid)["counts"]
                self.assertEqual((c["running"],c["cancelled"],c["queued"]),(1,11,0))
            finally:release.set()
            after=future.result(timeout=30);self.assertEqual(f.call_count,1)
        self.assertEqual((after["counts"]["cancelled"],after["counts"]["completed"]),(11,1))

    def test_process_loss_marks_unknown_never_redispatches(self):
        rid="crash";self.store.create(rid,GROUP,"x",3,1)
        marker=self.directory/"external-fixture-counter"
        child=("import os,sys\nfrom pathlib import Path\nfrom ssfx.batch import Store\n"
               "s=Store(sys.argv[1])\n"
               "def die(r,n,t,p):\n"
               " with open(sys.argv[2],'a',encoding='ascii') as f: f.write(str(n)+'\\n');f.flush();os.fsync(f.fileno())\n"
               " os._exit(47)\n"
               "s._fixture=die\ns.run('crash')\n")
        proc=subprocess.run([sys.executable,"-B","-c",child,str(self.db),str(marker)],cwd=ROOT,
                            timeout=20,capture_output=True,check=False)
        self.assertEqual(proc.returncode,47,proc.stderr.decode(errors="replace"))
        resumed=Store(self.db);self.assertEqual(resumed.snapshot(rid)["selected"]["counts"]["unknown"],1)
        def record(r,n,t,p):
            with marker.open("a",encoding="ascii") as f:f.write(str(n)+"\n")
            return "fixture"
        with mock.patch.object(resumed,"_fixture",side_effect=record):
            resumed.run(rid);resumed.run(rid)
        self.assertEqual(marker.read_text().splitlines(),["1","2","3"])
        self.assertEqual([r["status"] for r in resumed.results(rid)],["unknown","completed","completed"])

class CliContracts(Base):
    def test_one_command_and_jsonl_for_agents(self):
        rid="cli-test"
        p=self.cli("run","--db",str(self.db),"--group",GROUP,"--jobs","9","--concurrency","2",
                  "--request-id",rid,"--prompt","fixture only")
        self.assertEqual(p.returncode,0,p.stderr)
        data=json.loads(p.stdout);self.assertEqual(data["mode"],"synthetic");summary=data.get("selected",data)
        self.assertEqual((summary["id"],summary["counts"]["completed"],summary["provider_calls"]),(rid,9,0))
        rows=self.cli("results","--db",str(self.db),"--request-id",rid,"--jsonl")
        self.assertEqual(rows.returncode,0,rows.stderr)
        parsed=[json.loads(line) for line in rows.stdout.splitlines()]
        self.assertEqual([r["id"] for r in parsed],[f"{rid}:{i}" for i in range(1,10)])
        p=self.cli("run","--db",str(self.db),"--group","absent-group","--jobs","1","--request-id","bad","--prompt","test")
        self.assertNotEqual(p.returncode,0);self.assertEqual(len(self.store.snapshot()["runs"]),1)

class HttpContracts(Base):
    def setUp(self):
        super().setUp()
        from ssfx.batch_web import make_server
        self.srv=make_server(self.store,port=0)
        self.host,self.port=self.srv.server_address[:2]
        self.assertEqual(self.host,"127.0.0.1")
        self.thread=threading.Thread(target=self.srv.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.shutdown)
    def shutdown(self):
        self.srv.shutdown();self.srv.server_close();self.thread.join(3)
    def call(self,method,path,body=None,headers=None):
        h={} if headers is None else dict(headers)
        if isinstance(body,dict):
            body=json.dumps(body).encode();h.setdefault("Content-Type","application/json")
        c=http.client.HTTPConnection("127.0.0.1",self.port,timeout=4)
        try:
            c.request(method,path,body=body,headers=h)
            response=c.getresponse();return response.status,response.read()
        finally:c.close()
    def test_actual_http_and_host_origin_body(self):
        payload={"request_id":"web","group":GROUP,"prompt":"browser fixture","jobs":6,"concurrency":2}
        status,_=self.call("POST","/api/runs",payload,{"Origin":"https://qa.invalid"})
        self.assertEqual(status,403);self.assertEqual(self.store.snapshot()["runs"],[])
        status,_=self.call("GET","/api/snapshot",headers={"Host":"qa.invalid"})
        self.assertIn(status,(400,403,421))
        status,_=self.call("POST","/api/runs",b"x",{"Content-Type":"text/plain"})
        self.assertIn(status,(400,415))
        status,_=self.call("POST","/api/runs",b"{}",{"Content-Type":"application/json","Content-Length":"9000000"})
        self.assertIn(status,(400,413))
        status,_=self.call("POST","/api/runs",payload,{"Origin":f"http://127.0.0.1:{self.port}"})
        self.assertEqual(status,202)
        status,body=self.call("GET","/api/snapshot?id=web");self.assertEqual(status,200)
        snap=json.loads(body);self.assertEqual(snap["selected"]["id"],"web");self.assertEqual(len(snap["jobs"]),6)
        self.assertEqual(snap["selected"]["provider_calls"],0)
        status,_=self.call("POST","/api/cancel",{"request_id":"web"})
        self.assertEqual(status,200)
        status,_=self.call("GET","/api/does-not-exist")
        self.assertEqual(status,404)

    def test_explicit_resume_only_existing_queue(self):
        rid="resume-test"; self.store.create(rid,GROUP,"x",3,1)
        status,body=self.call("GET","/api/snapshot?id="+rid);self.assertEqual(status,200)
        self.assertEqual(json.loads(body)["selected"]["counts"]["queued"],3)
        status,body=self.call("POST","/api/resume",{"request_id":rid});self.assertEqual(status,202)
        self.assertEqual(json.loads(body)["id"],rid)
        for _ in range(100):
            if self.store.snapshot(rid)["selected"]["counts"]["completed"]==3:break
            threading.Event().wait(.02)
        self.assertEqual(self.store.snapshot(rid)["selected"]["counts"]["completed"],3)
        self.assertEqual(len(self.store.results(rid)),3)

if __name__ == "__main__":
    unittest.main()
