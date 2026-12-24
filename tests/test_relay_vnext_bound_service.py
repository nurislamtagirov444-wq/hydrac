"""Opt-in local bound service: one synthetic Store, no remote adapter or API."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from ssfx.relay_vnext.bound_service import BoundFixtureService
from ssfx.relay_vnext.evidence_registry import EvidenceRegistry
from ssfx.relay_vnext.security import Assignment, Grant, HostIdentity, SecurityError
from ssfx.relay_vnext.service import FixtureService
from ssfx.relay_vnext.store import Store, RelayError


class BoundFixtureServiceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "bound.sqlite"
        self.store = Store(self.path)
        self.s = BoundFixtureService(self.store)
        for unit in ("shared","other"):
            self.s.register_resource(unit)
        for n in (1,2,3):
            self.s.register_alias(f"w{n}", "shared" if n < 3 else "other")
            for role, subject in (("coordinator","c"),("worker",f"w{n}"),
                                  ("observer",f"o{n}"),("reviewer",f"r{n}"),
                                  ("adapter",f"a{n}")):
                self.s.configure_grant(Grant(subject,"p",f"q{n}",role,1))
            self.s.register_intent(intent_id=f"i{n}", owner_subject="owner",
                action_key=f"action{n}", project="p", queue=f"q{n}",
                resource_id="shared" if n < 3 else "other", spec_sha256="a"*64)

    def assignment(self,n,task=None,worker=None,queue=None):
        return Assignment("p",queue or f"q{n}",task or f"t{n}",
                          worker or f"w{n}",f"o{n}",f"r{n}",f"a{n}")

    def seed(self,n,*,service=None,assignment=None,approval=None,digest=None,**overrides):
        args = dict(intent_id=f"i{n}",owner_subject="owner",action_key=f"action{n}",
                    spec_sha256="a"*64)
        args.update(overrides)
        (service or self.s).seed_fixture(assignment or self.assignment(n),
            approval or f"g{n}", digest or str(n)*64, **args)

    def invoke(self,method,n,subject,payload=None,*,service=None,version=0,key="op",
               epoch=1,channel="member",task=None):
        raw = {"v":1,"method":method,"project":"p","queue":f"q{n}"}
        if method not in ("submit","whoami","inbox"):
            raw["task"]=task or f"t{n}"
        if method not in ("status","whoami","inbox"):
            raw.update(key=key,version=version)
        return (service or self.s).handle(json.dumps(raw).encode("ascii"),
            {} if payload is None else payload,HostIdentity(subject,epoch,channel))

    def submit(self,n,**kw):
        return self.invoke("submit",n,"c",dict(approval_id=f"g{n}",task_id=f"t{n}",
                          recipient=f"w{n}",digest=str(n)*64),**kw)

    def claim(self,n,version=1,**kw):
        return self.invoke("claim",n,f"w{n}",version=version,**kw)

    def arm(self,n,claimed,**kw):
        return self.invoke("report.arm",n,f"a{n}",{"epoch":claimed["epoch"]},
                           version=claimed["revision"],channel="internal",**kw)

    def status(self,n,**kw):
        return self.invoke("status",n,"c",**kw)

    def receipt(self,n,fact,hashchar,**kw):
        return self.invoke("report.receipt",n,f"o{n}",{"fact":fact,"evidence_sha256":hashchar*64},
                           version=self.status(n)["revision"],channel="internal",
                           key=fact,**kw)

    def submitted(self,n):
        self.seed(n)
        return self.submit(n)

    def denied(self,fn,*args,**kw):
        with self.assertRaises((SecurityError,RelayError)):
            fn(*args,**kw)

    def rows(self):
        names = ("approvals","tasks","outbox","facts","service_assignments",
                 "service_claims","service_replies","service_grants","fixture_task_bindings",
                 "fixture_intents","fixture_resource_aliases")
        with closing(sqlite3.connect(self.path)) as db:
            return {name: sorted(db.execute("SELECT * FROM "+name).fetchall(),key=repr)
                    for name in names}

    def test_seed_submit_and_exact_replay_after_reopen(self):
        self.seed(1)
        before = self.rows()
        peer = BoundFixtureService(Store(self.path))
        self.seed(1,service=peer)
        self.assertEqual(self.rows(),before)
        queued = self.submit(1)
        claimed = self.claim(1)
        arm = self.arm(1,claimed)
        self.assertEqual(self.submit(1,service=peer),queued)
        self.assertEqual(self.claim(1,service=peer),claimed)
        self.assertEqual(self.arm(1,claimed,service=peer),arm)
        self.assertEqual(self.status(1),arm)
        self.assertEqual(len(self.rows()["outbox"]),1)
        self.assertEqual(len(self.rows()["fixture_task_bindings"]),1)

    def test_one_intent_forever_even_new_alias_task_and_digest(self):
        self.submitted(1)
        claimed = self.claim(1)
        self.arm(1,claimed)
        changed = self.assignment(1,task="new-task",worker="w2")
        before = self.rows()
        self.denied(self.seed,1,assignment=changed,approval="new-g",digest="f"*64)
        self.assertEqual(self.rows(),before)
        self.receipt(1,"N","b")
        self.receipt(1,"L","c")
        self.assertEqual(self.status(1)["state"],"RELEASED")
        after = self.rows()
        self.denied(self.seed,1,assignment=changed,approval="new-g",digest="f"*64)
        self.assertEqual(self.rows(),after)

    def test_binding_mismatch_does_not_consume_seed(self):
        before = self.rows()
        for overrides in ({"owner_subject":"wrong"},{"action_key":"wrong"},
                          {"spec_sha256":"b"*64},{"intent_id":"i2"}):
            self.denied(self.seed,1,**overrides)
        self.denied(self.seed,1,assignment=self.assignment(1,worker="w3"))
        self.denied(self.seed,1,assignment=self.assignment(1,queue="q2"))
        self.assertEqual(self.rows(),before)
        self.assertEqual(self.submitted(1)["state"],"QUEUED")

    def test_direct_unbound_service_task_does_not_become_bound(self):
        # Deliberate persisted corruption: lower-level synthetic fixture methods
        # and direct test-only SQL. No public legacy service may open this DB.
        assignment = self.assignment(1,task="bare-task")
        payload = dict(approval_id="bare-g",task_id="bare-task",recipient="w1",digest="e"*64)
        selector = dict(v=1,method="submit",project="p",queue="q1",key="bare-submit",version=0)
        canonical = json.dumps([selector,payload],sort_keys=True,ensure_ascii=True,
                               separators=(",",":"),allow_nan=False).encode("ascii")
        with self.store._tx() as db:
            self.store._seed_in(db,"bare-g","bare-task","w1","e"*64)
            db.execute("INSERT INTO service_assignments VALUES(?,?,?,?,?,?,?,?,?)",
                       (assignment.task,assignment.project,assignment.queue,assignment.worker,
                        assignment.observer,assignment.reviewer,assignment.adapter,"bare-g","e"*64))
            reply = self.store._submit_in(db,"bare-g","bare-task","w1","e"*64)
            db.execute("INSERT INTO service_replies VALUES(?,?,?,?,?,?,?)",
                       ("c","p","q1","submit","bare-submit",hashlib.sha256(canonical).hexdigest(),
                        json.dumps(reply,sort_keys=True,separators=(",",":"))))
        before = self.rows()
        self.denied(self.invoke,"submit",1,"c",payload,key="bare-submit")
        self.denied(self.invoke,"status",1,"c",task="bare-task")
        self.denied(self.invoke,"claim",1,"w1",task="bare-task",version=1)
        self.assertEqual(self.rows(),before)
        with self.store._tx() as db:
            claim = self.store._claim_in(db,"bare-task","w1")
            db.execute("INSERT INTO service_claims VALUES(?,?,?,?,?,?)",
                       ("bare-task",claim["epoch"],1,1,1,1))
        self.submitted(2)
        self.denied(self.claim,2)

    def test_core_unbound_approval_is_not_adopted(self):
        self.store.seed_fixture_approval("g1","t1","w1","1"*64)
        before = self.rows()
        self.denied(self.seed,1)
        self.assertEqual(self.rows(),before)

    def test_seed_assignment_fault_rolls_back_core_approval_and_binding(self):
        with self.store._tx() as db:
            db.execute("CREATE TRIGGER seed_fail BEFORE INSERT ON service_assignments "
                       "BEGIN SELECT RAISE(ABORT,'fixture failure'); END")
        before = self.rows()
        with self.assertRaises(sqlite3.DatabaseError):
            self.seed(1)
        self.assertEqual(self.rows(),before)
        with self.store._tx() as db:
            db.execute("DROP TRIGGER seed_fail")
        self.assertEqual(self.submitted(1)["state"],"QUEUED")

    def test_claim_and_arm_reply_fault_rolls_back(self):
        self.submitted(1)
        with self.store._tx() as db:
            db.execute("CREATE TRIGGER reply_fail BEFORE INSERT ON service_replies "
                       "WHEN NEW.method='claim' OR NEW.method='report.arm' "
                       "BEGIN SELECT RAISE(ABORT,'fixture failure'); END")
        before = self.rows()
        with self.assertRaises(sqlite3.DatabaseError):
            self.claim(1)
        self.assertEqual(self.rows(),before)
        with self.store._tx() as db:
            db.execute("DROP TRIGGER reply_fail")
        claimed = self.claim(1)
        with self.store._tx() as db:
            db.execute("CREATE TRIGGER reply_fail BEFORE INSERT ON service_replies "
                       "WHEN NEW.method='report.arm' "
                       "BEGIN SELECT RAISE(ABORT,'fixture failure'); END")
        before = self.rows()
        with self.assertRaises(sqlite3.DatabaseError):
            self.arm(1,claimed)
        self.assertEqual(self.rows(),before)
        self.assertFalse(self.status(1)["spent"])

    def test_cross_scope_same_resource_concurrent_claim_one_winner(self):
        self.submitted(1)
        self.submitted(2)
        self.submitted(3)
        def attempt(n):
            try:
                peer = BoundFixtureService(Store(self.path))
                return self.claim(n,service=peer)["state"]
            except (SecurityError,RelayError):
                return "denied"
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(attempt,(1,2)),("CLAIMED","denied"))
        self.assertEqual(self.claim(3)["state"],"CLAIMED")

    def test_late_conflict_blocks_already_claimed_successor_alias(self):
        self.submitted(1)
        self.submitted(2)
        self.submitted(3)
        first = self.claim(1)
        self.denied(self.claim,2)
        self.arm(1,first)
        self.denied(self.claim,2)
        self.receipt(1,"N","b")
        self.receipt(1,"L","c")
        second = self.claim(2)
        self.receipt(1,"C","d")
        before = self.rows()
        self.denied(self.arm,2,second)
        self.assertEqual(self.rows(),before)
        self.assertFalse(self.status(2)["spent"])
        self.assertEqual(self.claim(3)["state"],"CLAIMED")

    def test_revoke_before_and_after_arm_cannot_replay_or_release(self):
        self.submitted(1)
        self.submitted(2)
        claim = self.claim(1)
        peer=BoundFixtureService(Store(self.path))
        peer.revoke("a1","p","q1")
        self.assertEqual(self.status(1)["state"],"QUEUED")
        self.denied(self.arm,1,claim)
        peer.configure_grant(Grant("a1","p","q1","adapter",3))
        fresh=self.claim(1,version=self.status(1)["revision"],key="fresh-claim")
        arm=self.arm(1,fresh,key="fresh-arm",epoch=3)
        peer.revoke("a1","p","q1")
        self.denied(self.arm,1,fresh,key="fresh-arm",epoch=3)
        self.assertEqual(self.status(1),arm)
        self.denied(self.claim,2)

    def test_canonical_gate_is_called_in_same_active_transaction(self):
        self.submitted(1)
        self.submitted(3)
        observed=[]
        def gate(db,resource_id):
            self.assertTrue(db.in_transaction)
            observed.append(resource_id)
            if resource_id=="shared":
                raise RelayError("synthetic pending")
        peer=BoundFixtureService(Store(self.path),resource_gate=gate)
        before=self.rows()
        self.denied(self.claim,1,service=peer)
        self.assertEqual(self.rows(),before)
        claimed=self.claim(3,service=peer)
        self.arm(3,claimed,service=peer)
        self.assertEqual(observed,["shared","other","other"])

    def test_evidence_schema_without_gate_blocks_arms_and_legacy_receipts(self):
        self.submitted(1)
        self.submitted(2)
        self.submitted(3)
        first=self.claim(1)
        self.arm(1,first)
        third=self.claim(3)
        # Registry exists, but no gate was supplied to this service instance.
        EvidenceRegistry(self.store)
        before=self.rows()
        self.denied(self.claim,2)
        self.denied(self.arm,3,third)
        self.denied(self.receipt,1,"N","b")
        self.assertEqual(self.rows(),before)

    def test_replay_checks_bound_rows_and_inbox_is_not_exposed(self):
        self.submitted(1)
        with self.store._tx() as db:
            # Synthetic damage injection; direct SQL not an authorized API.
            db.execute("DELETE FROM fixture_task_bindings WHERE task_id='t1'")
        self.denied(self.submit,1)
        self.denied(self.status,1)
        self.denied(self.invoke,"inbox",1,"c",{"limit":1})

    def database_dump(self,path):
        with closing(sqlite3.connect(path)) as db:
            return tuple(db.iterdump())

    def test_legacy_constructor_denies_ready_marker_without_database_changes(self):
        self.submitted(1)
        before=self.database_dump(self.path)
        self.denied(FixtureService,self.path)
        self.assertEqual(self.database_dump(self.path),before)
        peer=BoundFixtureService(Store(self.path))
        self.assertEqual(self.status(1,service=peer)["state"],"QUEUED")

    def test_legacy_constructor_denies_incomplete_or_malformed_marker_before_schema_creation(self):
        cases = (
            ("init","CREATE TABLE fixture_bound_service_meta "
                    "(singleton INTEGER,version INTEGER,phase TEXT)",
             "INSERT INTO fixture_bound_service_meta VALUES(1,1,'INIT')"),
            ("empty","CREATE TABLE fixture_bound_service_meta (anything TEXT)",None),
            ("view","CREATE VIEW fixture_bound_service_meta AS SELECT 1 AS marker",None),
        )
        for name,ddl,insert in cases:
            with self.subTest(marker=name):
                path=self.path.parent/(name+".sqlite")
                store=Store(path)
                with store._tx() as db:
                    db.execute(ddl)
                    if insert:
                        db.execute(insert)
                before=self.database_dump(path)
                self.denied(FixtureService,path)
                self.assertEqual(self.database_dump(path),before)

    def test_empty_legacy_service_prevents_bound_setup_and_remains_legacy(self):
        path=self.path.parent/"empty-legacy.sqlite"
        bare=FixtureService(path)
        before=self.database_dump(path)
        self.denied(BoundFixtureService,Store(path))
        self.assertEqual(self.database_dump(path),before)
        bare.configure_grant(Grant("c","p","q","coordinator",1))
        peer=FixtureService(path)
        got=peer.handle(b'{"v":1,"method":"whoami","project":"p","queue":"q"}',{},
                        HostIdentity("c",1))
        self.assertEqual(got["role"],"coordinator")

    def test_refuse_legacy_service_database_even_without_approvals(self):
        path=self.path.parent/"legacy.sqlite"
        bare=FixtureService(path)
        bare.configure_grant(Grant("c","p","q","coordinator",1))
        self.denied(BoundFixtureService,Store(path))
        with closing(sqlite3.connect(path)) as db:
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE "
                                         "name='fixture_bound_service_meta'").fetchone())


if __name__ == "__main__":
    unittest.main()
