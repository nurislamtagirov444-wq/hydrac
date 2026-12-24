"""Defense-in-depth checks for local synthetic grant and ID boundaries.

Deliberate direct SQLite mutation below models malformed persisted fixture state;
external writes/rewind are unsupported in the normal Store contract.
"""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from ssfx.relay_vnext.outbox import Outbox
from ssfx.relay_vnext.security import Assignment, Grant, HostIdentity, SecurityError
from ssfx.relay_vnext.service import FixtureService
from ssfx.relay_vnext.store import Store


MAX_SAFE = 2**53-1
_METADATA = ("fixture_subscriptions","fixture_event_binding","fixture_event_seen",
             "fixture_primary_attempt","fixture_fallback_attempt","tasks","outbox")


class EpochAndIdentifierBounds(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"fixture.sqlite"

    def scoped(self, epoch=1):
        svc = FixtureService(self.path)
        for subject, role in (("c","coordinator"),("w","worker"),("o","observer"),
                              ("r","reviewer"),("a","adapter")):
            svc.configure_grant(Grant(subject,"p","q",role,epoch if subject == "w" else 1))
        svc.seed_fixture(Assignment("p","q","t","w","o","r","a"),"i","a"*64)
        raw = json.dumps(dict(v=1,method="submit",project="p",queue="q",version=0,key="k")).encode()
        svc.handle(raw,dict(approval_id="i",task_id="t",recipient="w",digest="a"*64),
                   HostIdentity("c",1))
        return svc, Outbox(Store(self.path))

    def rows(self):
        with sqlite3.connect(self.path) as db:
            return {name:db.execute("SELECT * FROM "+name+" ORDER BY rowid").fetchall()
                    for name in _METADATA}

    def corrupt_epoch(self, *, match_existing_event=False):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE service_grants SET epoch=? WHERE subject='w' AND project='p' AND queue='q'",
                       (MAX_SAFE+1,))
            if match_existing_event:
                # Model consistent but malformed persisted projections too; this
                # verifies every fresh grant gate, not merely a mismatch test.
                db.execute("UPDATE fixture_subscriptions SET grant_epoch=?",(MAX_SAFE+1,))
                db.execute("UPDATE fixture_event_binding SET grant_epoch=?",(MAX_SAFE+1,))

    def test_bad_persisted_epoch_denies_subscription_without_mutation(self):
        svc,out = self.scoped()
        self.corrupt_epoch()
        before = self.rows()
        with self.assertRaises((SecurityError,ValueError)):
            svc.handle(b'{"v":1,"method":"whoami","project":"p","queue":"q"}',{},
                       HostIdentity("w",MAX_SAFE+1))
        with self.assertRaises(ValueError):
            out.register_fixture_subscription("w",2000,now=900,project="p",queue="q")
        self.assertEqual(self.rows(),before)

    def test_bad_persisted_epoch_cannot_reserve_even_when_projection_matches(self):
        svc,out = self.scoped()
        out.register_fixture_subscription("w",2000,now=900,project="p",queue="q")
        out.register_fixture_event("t",now=1000,fallback_approved=True)
        self.corrupt_epoch(match_existing_event=True)
        before = self.rows()
        for attempt in (lambda:out.reserve_primary("t",now=1000),
                        lambda:out.reserve_fallback("t",now=1060,approved=True)):
            with self.assertRaises(ValueError):
                attempt()
            self.assertEqual(self.rows(),before)

    def test_maximum_safe_grant_is_usable_then_terminally_revoked(self):
        svc,out = self.scoped(MAX_SAFE)
        self.assertEqual(out.register_fixture_subscription("w",2000,now=900,project="p",queue="q"),1)
        out.register_fixture_event("t",now=1000,fallback_approved=True)
        svc.revoke("w","p","q")
        before = self.rows()
        for attempt in (lambda:out.register_fixture_subscription("w",3000,now=1001,project="p",queue="q"),
                        lambda:out.reserve_primary("t",now=1001),
                        lambda:out.reserve_fallback("t",now=1060,approved=True)):
            with self.assertRaises(ValueError):
                attempt()
            self.assertEqual(self.rows(),before)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT epoch,revoked FROM service_grants WHERE subject='w'").fetchone(),
                             (MAX_SAFE,1))
        with self.assertRaises(SecurityError):
            svc.configure_grant(Grant("w","p","q","worker",MAX_SAFE))

    def test_bare_colon_ids_supported_but_cannot_become_service_assignments(self):
        store = Store(self.path)
        store.seed_fixture_approval("i:1","t:1","w:1","a"*64)
        store.submit("i:1","t:1","w:1","a"*64)
        bare = Outbox(store,allow_bare_fixture=True)
        bare.register_fixture_subscription("w:1",2000,now=900)
        event = bare.register_fixture_event("t:1",now=1000)
        self.assertEqual(bare.reserve_primary("t:1",now=1000),(event,1))
        svc = FixtureService(self.path)
        with self.assertRaises(SecurityError):
            svc.configure_grant(Grant("w:1","p","q","worker",1))
        with self.assertRaises(SecurityError):
            svc.seed_fixture(Assignment("p","q","t:1","w:1","o","r","a"),"i:1","a"*64)
        with self.assertRaises(ValueError):
            Outbox(store,allow_bare_fixture=True).binding("t:1",now=1001)
        # Even syntax-compatible preexisting bare approvals cannot be adopted.
        store.seed_fixture_approval("i2","t2","w2","b"*64)
        with self.assertRaises(SecurityError):
            svc.seed_fixture(Assignment("p","q","t2","w2","o","r","a"),"i2","b"*64)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM service_assignments").fetchone()[0],0)


if __name__ == "__main__":
    unittest.main()
