"""End-to-end offline service: serialized fixture auth, CAS, receipts and ledger."""
import importlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

from ssfx.relay_vnext.security import Assignment, Grant, HostIdentity, SecurityError


class RelayFixtureServiceTests(unittest.TestCase):
    def setUp(self):
        try:
            mod = importlib.import_module("ssfx.relay_vnext.service")
        except ModuleNotFoundError as e:
            if e.name != "ssfx.relay_vnext.service":
                raise
            self.fail("fixture service not implemented")
        self.cls = mod.FixtureService
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.path = Path(td.name) / "fixture.sqlite"
        self.s = self.cls(self.path)
        self.digest = "a"*64
        self.setup_scope()

    def setup_scope(self, project="p", queue="q", task="t", approval="i", digest=None):
        for subject, role in (("c","coordinator"),("w","worker"),("o","observer"),
                              ("r","reviewer"),("a","adapter"),("b","owner")):
            self.s.configure_grant(Grant(subject,project,queue,role,1))
        self.s.seed_fixture(Assignment(project,queue,task,"w","o","r","a"),
                            approval, digest or self.digest)

    def raw(self, method, key="key", version=0, project="p", queue="q", task="t"):
        r = {"v":1,"method":method,"project":project,"queue":queue}
        if method not in ("submit","whoami","inbox","enroll"):
            r["task"] = task
        if method not in ("status","whoami","inbox"):
            r.update(key=key,version=version)
        return json.dumps(r).encode()

    def invoke(self, method, subject, payload=None, *, epoch=1, channel="member", **kw):
        return self.s.handle(self.raw(method, **kw), {} if payload is None else payload,
                             HostIdentity(subject,epoch,channel))

    def submit(self, **kw):
        return self.invoke("submit","c",dict(approval_id="i",task_id="t",
                           recipient="w",digest=self.digest),**kw)

    def claim(self, **kw):
        return self.invoke("claim","w",version=1,**kw)

    def arm(self, **kw):
        return self.invoke("report.arm","a",{"epoch":1},channel="internal",version=2,**kw)

    def status(self, subject="c", **kw):
        return self.invoke("status",subject,**kw)

    def denied(self, code, fn, *args, **kw):
        with self.assertRaises(SecurityError) as cm:
            fn(*args, **kw)
        self.assertEqual(cm.exception.code,code)

    def counts(self):
        with sqlite3.connect(self.path) as db:
            return tuple(db.execute("SELECT COUNT(*) FROM "+name).fetchone()[0]
                         for name in ("tasks","outbox","service_replies","facts"))

    def test_submit_claim_arm_report_are_single_ledger_transitions(self):
        task = self.submit()
        self.assertEqual((task["state"],task["revision"]),("QUEUED",1))
        claim = self.claim()
        self.assertEqual((claim["state"],claim["epoch"],claim["revision"]),("CLAIMED",1,2))
        arm = self.arm()
        self.assertEqual((arm["state"],arm["held"],arm["spent"]),("UNKNOWN",True,True))
        self.assertNotIn("launch",arm)
        self.assertNotIn("permit",arm)
        c = self.invoke("report.receipt","o",{"fact":"C","evidence_sha256":"b"*64},
                        channel="internal",version=3,key="c")
        self.assertEqual((c["held"],c["spent"],c["revision"]),(True,True,4))
        end = self.invoke("report.receipt","o",{"fact":"E","evidence_sha256":"c"*64},
                          channel="internal",version=4,key="e")
        self.assertEqual((end["state"],end["held"],end["spent"]),("RELEASED",False,True))
        self.assertEqual(self.counts(),(1,1,5,2))
        self.assertEqual(end,self.status())

    def test_exact_replay_returns_original_snapshot_not_current_view(self):
        saved = self.submit()
        self.claim()
        arm = self.arm()
        self.invoke("report.receipt","o",{"fact":"C","evidence_sha256":"c"*64},
                    channel="internal",version=3)
        self.s = self.cls(self.path)
        same = self.invoke("submit","c",dict(digest=self.digest,recipient="w",
                           task_id="t",approval_id="i"))
        self.assertEqual(saved,same)
        self.assertEqual(arm,self.arm())
        self.assertEqual(1,self.status()["epoch"])
        self.assertEqual(self.counts(),(1,1,4,1))

    def test_changed_request_under_existing_key_does_not_mutate(self):
        self.submit()
        self.claim()
        self.arm()
        c = self.invoke("report.receipt","o",{"fact":"C","evidence_sha256":"c"*64},
                        version=3,channel="internal")
        self.denied("idempotency_conflict",self.invoke,"report.receipt","o",
                    {"fact":"C","evidence_sha256":"d"*64},version=3,channel="internal")
        self.denied("idempotency_conflict",self.invoke,"report.receipt","o",
                    {"fact":"C","evidence_sha256":"c"*64},version=4,channel="internal")
        self.assertEqual(c,self.status())

    def test_current_permissions_even_for_known_replay(self):
        self.submit()
        self.claim()
        self.arm()
        self.s.revoke("a","p","q")
        self.denied("denied",self.arm)
        self.s.revoke("c","p","q")
        self.denied("denied",self.submit)
        self.denied("denied",self.status)
        self.assertTrue(self.status("w")["held"])

    def test_foreign_object_and_absence_identical_even_with_queue_grant(self):
        self.setup_scope("x","y","u","j","f"*64)
        self.submit()
        self.denied("denied",self.status,"c",project="x",queue="y")
        self.denied("denied",self.status,"c",task="missing")
        self.denied("denied",self.status,"a")
        self.denied("denied",self.invoke,"submit","c",
                    dict(approval_id="i",task_id="t",recipient="w",digest=self.digest),
                    project="x",queue="y")

    def test_submit_new_key_is_not_new_consent_and_no_stale_cas(self):
        self.submit()
        self.denied("version_conflict",self.submit,key="another")
        self.denied("version_conflict",self.invoke,"claim","w",version=0)
        self.claim()
        self.denied("version_conflict",self.invoke,"claim","w",version=1,key="another")
        self.assertEqual(self.counts(),(1,1,2,0))

    def test_participant_revoke_closes_unarmed_claim_and_does_not_revive_it(self):
        self.submit()
        self.claim()
        self.s.revoke("w","p","q")
        closed = self.status()
        self.assertEqual((closed["state"],closed["revision"],closed["spent"]),("QUEUED",3,False))
        self.denied("denied",self.arm)
        self.denied("denied",self.claim)
        self.s.configure_grant(Grant("w","p","q","worker",3))
        # New lease needs an explicit fresh claim with current grant and revision.
        new = self.invoke("claim","w",epoch=3,key="new",version=3)
        self.assertEqual((new["epoch"],new["revision"]),(2,4))
        self.denied("denied",self.invoke,"report.arm","a",{"epoch":1},
                    key="stale",version=4,channel="internal")
        self.assertFalse(self.status()["spent"])

    def test_post_arm_revocation_cannot_release_but_current_observer_can_reconcile(self):
        self.submit()
        self.claim()
        self.arm()
        self.s.revoke("w","p","q")
        self.assertEqual(self.status()["state"],"UNKNOWN")
        self.denied("denied",self.status,"w")
        self.assertTrue(self.invoke("report.receipt","o",{"fact":"C","evidence_sha256":"d"*64},
                                   version=3,channel="internal",key="late")["held"])
        self.assertEqual(self.counts(),(1,1,4,1))

    def test_invalid_method_payload_cannot_create_task_or_reply(self):
        for payload in ({}, {"approval_id":"i","task_id":"t","recipient":"w","digest":self.digest,"actor":"c"},
                        {"approval_id":"i","task_id":"t","recipient":"w","digest":float("inf")},
                        {"approval_id":"i","task_id":["t"],"recipient":"w","digest":self.digest}):
            self.denied("invalid_payload",self.invoke,"submit","c",payload)
        self.denied("unsupported",self.invoke,"enroll","b",{})
        self.assertEqual(self.counts(),(0,0,0,0))

    def test_all_assigned_fixture_roles_needed_before_claim(self):
        self.submit()
        self.s.revoke("r","p","q")
        self.denied("denied",self.claim)
        self.assertEqual(self.status()["state"],"QUEUED")

    def test_reply_insert_abort_rolls_back_submit_and_outbox_then_retry_works(self):
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TRIGGER block_receipt BEFORE INSERT ON service_replies "
                       "BEGIN SELECT RAISE(ABORT,'fixture reply failure'); END")
        with self.assertRaises(sqlite3.DatabaseError):
            self.submit()
        self.assertEqual(self.counts(),(0,0,0,0))
        with sqlite3.connect(self.path) as db:
            db.execute("DROP TRIGGER block_receipt")
        self.assertEqual(self.submit()["state"],"QUEUED")
        self.assertEqual(self.counts(),(1,1,1,0))

    def test_reply_insert_abort_rolls_back_spend_and_preserves_claim(self):
        self.submit()
        claimed = self.claim()
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TRIGGER block_receipt BEFORE INSERT ON service_replies "
                       "BEGIN SELECT RAISE(ABORT,'fixture reply failure'); END")
        with self.assertRaises(sqlite3.DatabaseError):
            self.arm()
        self.assertEqual(self.status(),claimed)
        with sqlite3.connect(self.path) as db:
            db.execute("DROP TRIGGER block_receipt")
        self.assertTrue(self.arm()["spent"])

    def test_two_distinct_claim_keys_one_cas_winner(self):
        self.submit()
        def attempt(key):
            try:
                return self.claim(key=key)["state"]
            except SecurityError as e:
                return e.code
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(attempt,("A","B")))
        self.assertCountEqual(outcomes,["CLAIMED","version_conflict"])
        self.assertEqual(self.counts(),(1,1,2,0))

    def test_scope_and_method_part_of_idempotency_key(self):
        self.setup_scope("x","y","u","j","f"*64)
        self.submit()
        another = self.invoke("submit","c",dict(approval_id="j",task_id="u",
                              recipient="w",digest="f"*64),project="x",queue="y")
        self.assertEqual(another["task_id"],"u")
        self.assertEqual(self.claim()["task_id"],"t")
        self.assertEqual(self.counts(),(2,2,3,0))

    def test_harness_grants_and_assignment_are_immutable_without_higher_epoch(self):
        self.s.configure_grant(Grant("w","p","q","worker",1))
        self.denied("denied",self.s.configure_grant,Grant("w","p","q","observer",1))
        self.s.revoke("w","p","q")
        self.denied("denied",self.s.configure_grant,Grant("w","p","q","worker",1))
        self.denied("denied",self.s.seed_fixture,Assignment("p","q","t","r","o","w","a"),
                    "i",self.digest)
        self.denied("denied",self.s.seed_fixture,Assignment("p","q","u","w","o","w","a"),
                    "j","b"*64)


if __name__ == "__main__":
    unittest.main()
