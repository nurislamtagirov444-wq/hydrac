"""D2's two concrete local fixture regressions, from independent read-only review.

Evidence: RELAY02 D2 report PR4 comment 8021797420, source 32bc66b.
No real authentication, launch, provider, or remote permissions are exercised.
"""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from ssfx.relay_vnext.security import Assignment, Grant, HostIdentity, SecurityError, authorize
from ssfx.relay_vnext.service import FixtureService


MAX_EPOCH = 2**53 - 1


class D2FixtureRegressions(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def fixture(self, name, adapter_epoch=MAX_EPOCH, *, seed=True):
        path = self.root / (name + ".sqlite")
        s = FixtureService(path)
        for role, subject, epoch in (("coordinator","c",1), ("worker","w",1),
                                     ("observer","o",1), ("reviewer","r",1),
                                     ("adapter","a",adapter_epoch)):
            s.configure_grant(Grant(subject, "p", "q", role, epoch))
        if seed:
            s.seed_fixture(Assignment("p","q","t","w","o","r","a"), "i", "a"*64)
        return path, s

    def request(self, s, method, subject, payload=None, *, key="k", version=0,
                epoch=1, channel="member"):
        body = {"v":1,"method":method,"project":"p","queue":"q"}
        if method != "submit":
            body["task"] = "t"
        if method != "status":
            body.update(key=key,version=version)
        return s.handle(json.dumps(body).encode("ascii"),
                        {} if payload is None else payload,
                        HostIdentity(subject,epoch,channel))

    def submit(self, s):
        return self.request(s, "submit", "c",
                            {"approval_id":"i","task_id":"t","recipient":"w","digest":"a"*64})

    def claim(self, s, version=1, *, key="claim"):
        return self.request(s, "claim", "w", version=version, key=key)

    def status(self, s):
        return self.request(s, "status", "c")

    def arm(self, s, claim, adapter_epoch=MAX_EPOCH, *, version=None, key="arm"):
        return self.request(s, "report.arm", "a", {"epoch":claim["epoch"]},
                            version=claim["revision"] if version is None else version,
                            epoch=adapter_epoch, channel="internal", key=key)

    def denied(self, fn, *args, **kwargs):
        with self.assertRaises(SecurityError) as cm:
            fn(*args, **kwargs)
        self.assertEqual(cm.exception.code, "denied")

    def grant_row(self, path):
        with closing(sqlite3.connect(path)) as db:
            return db.execute("""SELECT epoch,revoked FROM service_grants
                                 WHERE subject='a' AND project='p' AND queue='q'""").fetchone()

    def domain_rows(self, path):
        names = ("approvals","tasks","outbox","facts","service_assignments",
                 "service_claims","service_replies","service_grants")
        with closing(sqlite3.connect(path)) as db:
            return {name: sorted(db.execute("SELECT * FROM "+name).fetchall(), key=repr)
                    for name in names}

    def assert_terminal_and_no_regrant(self, path, s):
        # Revocation at the numeric limit must use the revoked flag; it must
        # not wrap, remain active, require an invalid epoch or accept regrant.
        self.assertEqual(self.grant_row(path), (MAX_EPOCH, 1))
        peer = FixtureService(path)
        for epoch in (1, MAX_EPOCH-1, MAX_EPOCH, MAX_EPOCH+1):
            with self.subTest(regrant_epoch=epoch):
                self.denied(peer.configure_grant, Grant("a","p","q","adapter",epoch))
        self.assertEqual(self.grant_row(path), (MAX_EPOCH, 1))
        s.revoke("a","p","q")  # repeated revoke is safe/idempotent at the limit
        self.assertEqual(self.grant_row(path), (MAX_EPOCH, 1))

    def test_terminal_epoch_revoke_closes_unarmed_claim_and_fences_old_adapter(self):
        path, s = self.fixture("terminal-unarmed")
        self.submit(s)
        claim = self.claim(s)
        peer = FixtureService(path)
        peer.revoke("a","p","q")
        current = self.status(s)
        self.assertEqual((current["state"],current["held"],current["spent"]),
                         ("QUEUED",False,False))
        self.assertGreater(current["revision"],claim["revision"])
        self.assert_terminal_and_no_regrant(path,s)
        before = self.domain_rows(path)
        # Fresh CAS ensures rejection is caused by invalid authority/lease,
        # not solely by the old task revision.
        self.denied(self.arm,s,claim,version=current["revision"])
        self.assertEqual(self.domain_rows(path),before)

    def test_terminal_epoch_revoke_after_spent_arm_denies_exact_replay_without_release(self):
        path, s = self.fixture("terminal-spent")
        self.submit(s)
        claim = self.claim(s)
        arm = self.arm(s,claim)
        self.assertEqual((arm["state"],arm["held"],arm["spent"]),
                         ("UNKNOWN",True,True))
        self.assertEqual(self.arm(s,claim),arm)  # actual pre-revoke replay exists
        FixtureService(path).revoke("a","p","q")
        self.assert_terminal_and_no_regrant(path,s)
        before = self.domain_rows(path)
        self.denied(self.arm,s,claim)  # identical old key and CAS, access checked first
        self.denied(self.arm,s,claim,version=arm["revision"],key="fresh")
        self.assertEqual(self.status(s),arm)
        self.assertEqual(self.domain_rows(path),before)

    def test_near_terminal_grant_revocation_reaches_terminal_tombstone(self):
        path, s = self.fixture("near-terminal", adapter_epoch=MAX_EPOCH-1)
        self.submit(s)
        old = self.claim(s)
        s.revoke("a","p","q")
        self.assert_terminal_and_no_regrant(path,s)
        current = self.status(s)
        self.assertEqual((current["state"],current["held"],current["spent"]),
                         ("QUEUED",False,False))
        self.denied(self.arm,s,old,adapter_epoch=MAX_EPOCH-1,
                    version=current["revision"])
        self.denied(self.arm,s,old,adapter_epoch=MAX_EPOCH,
                    version=current["revision"])

    def test_service_rejects_missing_adapter_before_consuming_any_immutable_binding(self):
        path, s = self.fixture("no-adapter", adapter_epoch=1, seed=False)
        before = self.domain_rows(path)
        self.denied(s.seed_fixture,Assignment("p","q","t","w","o","r",None),
                    "i","a"*64)
        self.assertEqual(self.domain_rows(path),before)
        # Same exact approval/task/digest must still be usable after rejection.
        s.seed_fixture(Assignment("p","q","t","w","o","r","a"),"i","a"*64)
        self.assertEqual(self.submit(s)["state"],"QUEUED")
        claimed = self.claim(s)
        self.assertEqual(claimed["state"],"CLAIMED")
        self.assertTrue(self.arm(s,claimed,adapter_epoch=1)["spent"])

    def test_optional_adapter_in_standalone_security_envelope_not_changed(self):
        # The lower-level authorization envelope is intentionally reusable for
        # non-adapter methods. The narrower service requires all four parties.
        no_adapter = Assignment("p","q","t","w","o","r",None)
        r = {"v":1,"method":"claim","project":"p","queue":"q","task":"t",
             "key":"k","version":1}
        self.assertIsNone(authorize(r, identity=HostIdentity("w",1),
                                    grant=Grant("w","p","q","worker",1),
                                    assignment=no_adapter))
        self.denied(authorize,dict(r,method="report.arm"),
                    identity=HostIdentity("a",1,"internal"),
                    grant=Grant("a","p","q","adapter",1),assignment=no_adapter)


if __name__ == "__main__":
    unittest.main()
