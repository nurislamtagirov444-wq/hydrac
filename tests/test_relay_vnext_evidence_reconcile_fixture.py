"""Atomic local fixture reconciliation, with no effective admission."""
from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from ssfx.relay_vnext.bound_service import BoundFixtureService
from ssfx.relay_vnext.evidence_registry import EvidenceContext, EvidenceRegistry, EvidenceStatement
from ssfx.relay_vnext.evidence_resolution import ResolutionLedger, ResolutionError
from ssfx.relay_vnext.evidence_reconcile_fixture import FixtureReconciler, ReconcileError
from ssfx.relay_vnext.evidence_gate import EvidenceGate, EvidenceGateError
from ssfx.relay_vnext.security import Assignment, Grant, HostIdentity
from ssfx.relay_vnext.intent_registry import IntentRegistry
from ssfx.relay_vnext.service import FixtureService
from ssfx.relay_vnext.store import Store


class EvidenceReconcileTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"fixture.sqlite"
        self.store=Store(self.path)
        self.s=BoundFixtureService(self.store)
        self.s.register_resource("unit")
        self.s.register_alias("w","unit")
        self.s.register_intent(intent_id="intent",owner_subject="owner",action_key="action",
                              project="p",queue="q",resource_id="unit",spec_sha256="a"*64)
        for subject,role in (("c","coordinator"),("w","worker"),("o","observer"),
                             ("r","reviewer"),("a","adapter")):
            self.s.configure_grant(Grant(subject,"p","q",role,1))
        self.s.seed_fixture(Assignment("p","q","t","w","o","r","a"),"g","1"*64,
                            intent_id="intent",owner_subject="owner",action_key="action",
                            spec_sha256="a"*64)
        self.call("submit","c",dict(task_id="t",approval_id="g",recipient="w",digest="1"*64))
        claim=self.call("claim","w",version=1)
        self.arm=self.call("report.arm","a",{"epoch":claim["epoch"]},
                           version=claim["revision"],channel="internal")
        self.registry=EvidenceRegistry(self.store)
        self.context=EvidenceContext("p","q","t","g","1"*64,"intent","w","unit")
        self.registry.bind_fixture(self.context)
        self.ledger=ResolutionLedger(self.store)
        self.reducer=FixtureReconciler(self.store)
        self.reviewer=HostIdentity("r",1,"member")
        self.observer=HostIdentity("o",1,"internal")

    def call(self,method,subject,payload=None,*,version=0,channel="member"):
        raw={"v":1,"method":method,"project":"p","queue":"q"}
        if method!="submit":
            raw["task"]="t"
        if method!="status":
            raw.update(version=version,key="op")
        return self.s.handle(json.dumps(raw).encode(),{} if payload is None else payload,
                             HostIdentity(subject,1,channel))

    def statement(self,eid,fact,digest):
        return EvidenceStatement(eid,self.context,self.arm["epoch"],fact,digest*64,"o",1)

    def intake(self,eid,fact,digest):
        statement=self.statement(eid,fact,digest)
        self.registry.seed_fixture(statement)
        receipt=self.registry.intake(statement,self.observer)
        return statement,receipt["observed_revision"]

    def review(self,item,decision="accept",*,ledger=None,identity=None):
        statement,revision=item
        return (ledger or self.ledger).resolve(statement,identity or self.reviewer,
                                                observed_revision=revision,decision=decision)

    def rows(self,*tables):
        with closing(sqlite3.connect(self.path)) as db:
            return {name:sorted(db.execute("SELECT * FROM "+name).fetchall(),key=repr)
                    for name in tables}

    def domain(self):
        return self.rows("tasks","approvals","facts","outbox","service_grants",
                         "service_claims","service_replies","service_assignments",
                         "fixture_task_bindings","fixture_evidence_context",
                         "fixture_evidence_registry","fixture_evidence_intake")

    def audit(self):
        return self.rows("fixture_evidence_resolutions","fixture_evidence_quarantine")

    def denied(self,fn,*args,**kw):
        with self.assertRaises(ResolutionError):
            fn(*args,**kw)

    def apply(self, ids=("e1","e2"), revision=None, *, identity=None, reducer=None):
        return (reducer or self.reducer).apply("t", identity or self.reviewer,
            expected_revision=self.arm["revision"] if revision is None else revision,
            evidence_ids=ids)

    def accepted_pair(self, labels=("C","E")):
        self.review(self.intake("e1",labels[0],"b"))
        self.review(self.intake("e2",labels[1],"c"))

    def batches(self):
        return self.rows("fixture_evidence_applied_batches")

    def denied_apply(self, *args, **kwargs):
        before=(self.domain(),self.audit(),self.batches())
        with self.assertRaises(ReconcileError):
            self.apply(*args,**kwargs)
        self.assertEqual((self.domain(),self.audit(),self.batches()),before)

    def assert_gate_held(self):
        with self.store._tx() as db:
            with self.assertRaises(EvidenceGateError):
                EvidenceGate(self.store).must_allow_resource_in(db,"unit")

    def test_accepted_ce_atomic_and_historical_reopen(self):
        self.accepted_pair()
        before=self.domain()
        audit=self.audit()
        self.assert_gate_held()
        result=self.apply()
        self.assertTrue(result["synthetic_core_applied"])
        self.assertFalse(result["effective_release"])
        self.assertFalse(result["dispatch"])
        self.assertFalse(result["execution_verified"])
        self.assertEqual(result["evidence_ids"],["e1","e2"])
        view=self.store.snapshot("t")
        self.assertEqual(view["facts"],{"C":"b"*64,"E":"c"*64})
        self.assertEqual(view["state"],"RELEASED")
        self.assertTrue(view["spent"])
        self.assertEqual(view["epoch"],self.arm["epoch"])
        self.assertEqual(view["revision"],self.arm["revision"]+2)
        after=self.domain()
        self.assertEqual({k:v for k,v in before.items() if k not in ("tasks","facts")},
                         {k:v for k,v in after.items() if k not in ("tasks","facts")})
        self.assertEqual(self.audit(),audit)
        batches=self.batches()
        self.assertEqual(len(batches["fixture_evidence_applied_batches"]),1)
        peer=FixtureReconciler(Store(self.path))
        self.assertEqual(self.apply(("e2","e1"),reducer=peer),result)
        self.assertEqual(self.domain(),after)
        self.assertEqual(self.batches(),batches)
        self.denied_apply(revision=view["revision"])
        self.assert_gate_held()

    def test_accepted_nl(self):
        self.accepted_pair(("N","L"))
        self.apply()
        self.assertEqual(self.store.snapshot("t")["facts"],{"L":"c"*64,"N":"b"*64})
        self.assert_gate_held()

    def test_unresolved_rejected_and_incomplete_selection(self):
        self.review(self.intake("e1","C","b"))
        e=self.intake("e2","E","c")
        self.denied_apply()
        self.review(e,"reject")
        self.denied_apply()
        self.denied_apply(("e1",))

    def test_malformed_unknown_and_stale_batch_denied(self):
        self.accepted_pair()
        for ids in (("e1",), ("e1","e1"), ("e1","e2","no-such-id"), "e1",
                    ("e1",False), (), {"e1","e2"}):
            self.denied_apply(ids)
        for version in (False,0,self.arm["revision"]-1,self.arm["revision"]+1):
            self.denied_apply(revision=version)
        for identity in (HostIdentity("w",1),HostIdentity("o",1,"internal"),
                         HostIdentity("r",2),HostIdentity("a",1,"internal")):
            self.denied_apply(identity=identity)

    def test_legacy_fact_even_matching_registered_digest_is_not_provenance(self):
        self.store.record_fact("t","C","b"*64)
        self.accepted_pair()
        self.denied_apply(revision=self.store.snapshot("t")["revision"])
        self.assertEqual(self.store.snapshot("t")["state"],"UNKNOWN")
        self.assert_gate_held()

    def test_late_pending_before_apply_does_not_apply_partial_batch(self):
        self.accepted_pair()
        late=self.intake("e3","L","d")
        self.denied_apply()
        self.denied_apply(("e1","e2","e3"))
        self.review(late)
        self.denied_apply()
        result=self.apply(("e3","e2","e1"))
        self.assertEqual(result["evidence_ids"],["e1","e2","e3"])

    def test_registered_not_intaken_is_not_complete_batch(self):
        self.accepted_pair()
        self.registry.seed_fixture(self.statement("e3","L","d"))
        self.denied_apply()
        self.denied_apply(("e1","e2","e3"))

    def test_late_conflict_after_apply_retains_history_and_quarantine(self):
        self.accepted_pair()
        self.apply()
        batches=self.batches()
        core=self.store.snapshot("t")
        n=self.intake("e3","N","d")
        self.denied_apply()
        self.review(n)
        self.denied_apply(("e1","e2","e3"),revision=core["revision"])
        self.assertEqual(self.batches(),batches)
        self.assertEqual(self.store.snapshot("t"),core)
        self.assertNotIn("X",core["facts"])
        proposal=self.ledger.proposal("t",self.reviewer)
        self.assertEqual(proposal["proposed_state"],"CONFLICT")
        self.assertTrue(any(x["reason"]=="contradictory_c_n" for x in proposal["quarantine"]))
        self.assert_gate_held()

    def test_duplicate_label_conflict_and_explicit_x_never_folded(self):
        self.accepted_pair()
        self.review(self.intake("e3","C","d"))
        self.review(self.intake("e4","X","e"))
        self.denied_apply(("e1","e2","e3","e4"))
        self.assertEqual(self.store.snapshot("t")["facts"],{})
        reasons={x["reason"] for x in self.ledger.proposal("t",self.reviewer)["quarantine"]}
        self.assertTrue({"duplicate_label_digest","explicit_x"} <= reasons)
        self.assert_gate_held()

    def test_atomic_rollback_on_db_failure_and_outer_rollback(self):
        self.accepted_pair()
        before=(self.domain(),self.batches())
        with self.store._tx() as db:
            db.execute("CREATE TRIGGER fail_batch BEFORE INSERT ON fixture_evidence_applied_batches "
                       "BEGIN SELECT RAISE(ABORT,'injected failure'); END")
        self.denied_apply()
        with self.store._tx() as db:
            db.execute("DROP TRIGGER fail_batch")
        with self.assertRaises(RuntimeError):
            with self.store._tx() as db:
                self.reducer.apply_in(db,"t",self.reviewer,expected_revision=self.arm["revision"],
                                      evidence_ids=("e1","e2"))
                raise RuntimeError("before commit")
        self.assertEqual((self.domain(),self.batches()),before)
        self.apply()

    def test_revoked_observer_history_retained_but_reviewer_fenced(self):
        self.accepted_pair()
        self.s.revoke("o","p","q")
        self.apply()
        self.s.revoke("r","p","q")
        self.denied_apply()
        self.s.configure_grant(Grant("r","p","q","reviewer",3))
        self.denied_apply(identity=HostIdentity("r",3))

    def test_corrupt_resolution_marker_and_applied_history_fail_closed(self):
        self.accepted_pair()
        with self.store._tx() as db:
            old=db.execute("SELECT lineage_sha256 FROM fixture_evidence_resolutions WHERE evidence_id='e1'").fetchone()[0]
            db.execute("UPDATE fixture_evidence_resolutions SET lineage_sha256=? WHERE evidence_id='e1'",("f"*64,))
        self.denied_apply()
        with self.store._tx() as db:
            db.execute("UPDATE fixture_evidence_resolutions SET lineage_sha256=? WHERE evidence_id='e1'",(old,))
            db.execute("UPDATE fixture_bound_service_meta SET phase='INIT'")
        self.denied_apply()
        with self.store._tx() as db:
            db.execute("UPDATE fixture_bound_service_meta SET phase='READY'")
        self.apply()
        with self.store._tx() as db:
            db.execute("UPDATE fixture_evidence_applied_batches SET batch_sha256=?",("f"*64,))
        self.denied_apply()

    def test_independent_resource_gate_and_core_state_unchanged(self):
        self.accepted_pair()
        self.s.register_resource("other-unit")
        self.s.register_alias("other-w","other-unit")
        self.s.register_intent(intent_id="other-intent", owner_subject="owner",
             action_key="other-action",project="p",queue="q",resource_id="other-unit",
             spec_sha256="9"*64)
        self.s.configure_grant(Grant("other-w","p","q","worker",1))
        self.s.seed_fixture(Assignment("p","q","other-t","other-w","o","r","a"),"other-g","2"*64,
             intent_id="other-intent",owner_subject="owner",action_key="other-action",spec_sha256="9"*64)
        self.s.handle(json.dumps({"v":1,"method":"submit","project":"p","queue":"q",
             "key":"other-submit","version":0}).encode(),
             {"task_id":"other-t","approval_id":"other-g","recipient":"other-w","digest":"2"*64},
             HostIdentity("c",1,"member"))
        other=self.store.snapshot("other-t")
        with self.store._tx() as db:
            EvidenceGate(self.store).must_allow_resource_in(db,"other-unit")
        self.apply()
        self.assertEqual(self.store.snapshot("other-t"),other)
        with self.store._tx() as db:
            EvidenceGate(self.store).must_allow_resource_in(db,"other-unit")
        bound=BoundFixtureService(self.store,resource_gate=EvidenceGate(self.store).must_allow_resource_in)
        view=bound.handle(json.dumps({"v":1,"method":"claim","project":"p","queue":"q",
             "task":"other-t","key":"other-claim","version":other["revision"]}).encode(),{},
             HostIdentity("other-w",1,"member"))
        self.assertEqual(view["state"],"CLAIMED")
        self.assert_gate_held()

    def test_wrong_store_and_no_transaction_denied(self):
        self.accepted_pair()
        other=Store(self.path.parent/"other.sqlite")
        with other._tx() as db:
            with self.assertRaises(ReconcileError):
                self.reducer.apply_in(db,"t",self.reviewer,expected_revision=self.arm["revision"],
                                      evidence_ids=("e1","e2"))
        with closing(self.store._connect()) as db:
            with self.assertRaises(ReconcileError):
                self.reducer.apply_in(db,"t",self.reviewer,expected_revision=self.arm["revision"],
                                      evidence_ids=("e1","e2"))
        self.assertEqual(self.batches()["fixture_evidence_applied_batches"],[])


if __name__=="__main__":
    unittest.main()
