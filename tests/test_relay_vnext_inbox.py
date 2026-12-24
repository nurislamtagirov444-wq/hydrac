"""Offline fixture whoami and bounded, scoped keyset inbox tests."""
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from ssfx.relay_vnext.security import Assignment, Grant, HostIdentity, SecurityError
from ssfx.relay_vnext.service import FixtureService


class FixtureInboxTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.path = Path(td.name) / "fixture.sqlite"
        self.s = FixtureService(self.path)
        self.scope("p","q")

    def scope(self, p, q):
        for who,role in (("c","coordinator"),("w","worker"),("w2","worker"),
                         ("lonely","worker"),("r","reviewer"),("r2","reviewer"),
                         ("o","observer"),("a","adapter"),("b","owner")):
            self.s.configure_grant(Grant(who,p,q,role,1))

    def invoke(self, method, who, payload, *, project="p",queue="q",epoch=1, **fields):
        raw = json.dumps(dict(v=1,method=method,project=project,queue=queue,**fields)).encode()
        return self.s.handle(raw,payload,HostIdentity(who,epoch))

    def seed(self, task, w="w", r="r", *, p="p",q="q",submit=True):
        digest = hashlib.sha256((p+":"+q+":"+task).encode()).hexdigest()
        self.s.seed_fixture(Assignment(p,q,task,w,"o",r,"a"),"i-"+task,digest)
        if submit:
            self.invoke("submit","c",dict(approval_id="i-"+task,task_id=task,
                        recipient=w,digest=digest),project=p,queue=q,key=task,version=0)

    def sample(self):
        self.scope("p2","q")
        self.scope("p","q2")
        self.seed("t0",p="p2")
        self.seed("t00",q="q2")
        self.seed("t1",w="w2")
        self.seed("t2",r="r2")
        self.seed("t2a",r="r",submit=False)
        self.seed("t3",w="w2",r="r2")
        self.seed("t4")
        self.seed("t5",w="w2",r="r2")
        self.seed("t6",r="r2")

    def inbox(self, who, limit=1, cursor=None, **kw):
        payload = {"limit":limit}
        if cursor is not None:
            payload["cursor"] = cursor
        return self.invoke("inbox",who,payload,**kw)

    def ids(self, page):
        return [v["task_id"] for v in page["items"]]

    def deny(self, code, fn, *args, **kw):
        with self.assertRaises(SecurityError) as cm:
            fn(*args,**kw)
        self.assertEqual(cm.exception.code,code)

    def counts(self):
        with sqlite3.connect(self.path) as db:
            return tuple(db.execute("SELECT COUNT(*) FROM "+name).fetchone()[0]
                         for name in ("tasks","outbox","service_replies","service_cursors"))

    def test_whoami_returns_only_own_exact_current_grant(self):
        self.assertEqual(self.invoke("whoami","w",{}),
                         {"subject":"w","project":"p","queue":"q","role":"worker","epoch":1})
        self.scope("p2","q")
        self.s.configure_grant(Grant("w","p2","q","reviewer",2))
        self.assertEqual(self.invoke("whoami","w",{},project="p2",epoch=2),
                         {"subject":"w","project":"p2","queue":"q","role":"reviewer","epoch":2})
        self.deny("denied",self.invoke,"whoami","w",{},project="p2")
        self.deny("denied",self.invoke,"whoami","a",{})
        self.deny("denied",self.invoke,"whoami","unknown",{})
        self.s.revoke("w","p","q")
        self.deny("denied",self.invoke,"whoami","w",{})

    def test_filtering_before_limit_for_worker_and_reviewer(self):
        self.sample()
        page = self.inbox("w",2)
        self.assertEqual(self.ids(page),["t2","t4"])
        self.assertIsInstance(page["cursor"],str)
        later = self.inbox("w",2,page["cursor"])
        self.assertEqual(self.ids(later),["t6"])
        self.assertIsNone(later["cursor"])

        rp = self.inbox("r",1)
        self.assertEqual(self.ids(rp),["t1"])
        rp = self.inbox("r",1,rp["cursor"])
        self.assertEqual(self.ids(rp),["t4"])
        self.assertIsNone(rp["cursor"])
        self.assertEqual(self.inbox("lonely",50),{"items":[],"cursor":None})

    def test_coordinator_scope_with_no_cross_project_or_unsubmitted_rows(self):
        self.sample()
        self.assertEqual(self.ids(self.inbox("c",50)),["t1","t2","t3","t4","t5","t6"])
        self.assertEqual(self.ids(self.inbox("c",50,project="p2")),["t0"])
        self.assertEqual(self.ids(self.inbox("c",50,queue="q2")),["t00"])
        for who in ("o","a","b"):
            self.deny("denied",self.inbox,who)

    def test_inbox_projection_contains_status_not_approval_or_receipt_or_assignment_data(self):
        self.seed("own")
        self.assertEqual(self.inbox("w",50),{"items":[{
            "task_id":"own","state":"QUEUED","epoch":0,"revision":1,"held":False,"spent":False
        }],"cursor":None})

    def test_cursor_opaque_bound_subject_scope_role_and_limit(self):
        self.sample()
        page = self.inbox("w",1)
        token = page["cursor"]
        self.assertRegex(token,r"^[0-9a-f]{32}$")
        for who,extra in (("w2",{}),("c",{}),("r",{}),
                          ("w",{"project":"p2"}),("w",{"queue":"q2"})):
            self.deny("denied",self.inbox,who,1,token,**extra)
        self.deny("denied",self.inbox,"w",2,token)
        unknown = ("0" if token[0] != "0" else "1")+token[1:]
        self.deny("denied",self.inbox,"w",1,unknown)
        # Rejected foreign requests did not consume the valid cursor.
        self.assertEqual(self.ids(self.inbox("w",1,token)),["t4"])

    def test_cursor_replay_after_successful_continuation_is_stale(self):
        self.sample()
        token = self.inbox("w",1)["cursor"]
        self.assertEqual(self.ids(self.inbox("w",1,token)),["t4"])
        self.deny("denied",self.inbox,"w",1,token)

    def test_cursor_stale_after_current_epoch_rotation_and_revoke(self):
        self.sample()
        stale = self.inbox("w",1)["cursor"]
        self.s.configure_grant(Grant("w","p","q","worker",2))
        self.deny("denied",self.inbox,"w",1,stale)
        self.deny("denied",self.inbox,"w",1,stale,epoch=2)
        fresh = self.inbox("w",1,epoch=2)
        self.assertEqual(self.ids(fresh),["t2"])
        self.s.revoke("w","p","q")
        self.deny("denied",self.inbox,"w",1,fresh["cursor"],epoch=2)
        self.s.configure_grant(Grant("w","p","q","worker",4))
        self.deny("denied",self.inbox,"w",1,fresh["cursor"],epoch=4)

    def test_cursor_limit_and_reuse_avoid_unbounded_persistent_growth(self):
        for n in range(66):
            self.seed("task-%02d"%n)
        tokens = [self.inbox("w",i)["cursor"] for i in range(1,51)]
        self.assertEqual(self.counts()[-1],50)
        self.assertEqual(self.inbox("w",10)["cursor"],tokens[9])
        self.assertEqual(self.counts()[-1],50)
        for i in range(1,15):
            token = self.inbox("w",i,tokens[i-1])["cursor"]
            self.assertIsInstance(token,str)
            self.inbox("w",i)
        self.assertEqual(self.counts()[-1],64)
        self.inbox("w",15,tokens[14])
        self.deny("cursor_limit",self.inbox,"w",15)
        self.assertEqual(self.counts()[-1],64)
        self.s.revoke("w","p","q")
        self.assertEqual(self.counts()[-1],0)

    def test_strict_read_payload_and_selector_schema(self):
        for p in ({}, {"limit":True},{"limit":1.0},{"limit":0},{"limit":51},
                  {"limit":2,"cursor":None},{"limit":2,"cursor":"abc"},
                  {"limit":2,"subject":"w"},{"limit":2,"other":3}):
            self.deny("invalid_payload",self.invoke,"inbox","w",p)
        self.deny("invalid_payload",self.invoke,"whoami","w",{"subject":"r"})
        self.deny("invalid_request",self.invoke,"inbox","w",{"limit":1}, key="K",version=0)

    def test_inbox_and_whoami_do_not_mutate_domain_or_idempotency_rows(self):
        self.sample()
        before = self.counts()[:3]
        status = self.invoke("status","c",{},task="t2")
        page = self.inbox("w",1)
        self.invoke("whoami","w",{})
        self.inbox("w",1,page["cursor"])
        self.assertEqual(self.counts()[:3],before)
        self.assertEqual(self.invoke("status","c",{},task="t2"),status)

    def test_cursor_survives_reopen_but_is_consumed_once_globally(self):
        self.sample()
        token = self.inbox("w",1)["cursor"]
        peer = FixtureService(self.path)
        raw = b'{"v":1,"method":"inbox","project":"p","queue":"q"}'
        page = peer.handle(raw,{"limit":1,"cursor":token},HostIdentity("w",1))
        self.assertEqual(self.ids(page),["t4"])
        self.deny("denied",self.inbox,"w",1,token)


if __name__ == "__main__":
    unittest.main()
