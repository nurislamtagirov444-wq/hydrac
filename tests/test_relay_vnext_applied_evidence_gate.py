"""Opt-in applied evidence gate against a genuine isolated Store."""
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
from ssfx.relay_vnext.applied_evidence_gate import AppliedEvidenceGate, AppliedEvidenceGateError
from ssfx.relay_vnext.security import SecurityError
from ssfx.relay_vnext.security import Assignment, Grant, HostIdentity
from ssfx.relay_vnext.intent_registry import IntentRegistry
from ssfx.relay_vnext.service import FixtureService
from ssfx.relay_vnext.store import Store


class AppliedEvidenceGateTests(unittest.TestCase):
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

    def gate(self, resource="unit", *, store=None):
        with self.store._tx() as db:
            return AppliedEvidenceGate(store or self.store).must_allow_resource_in(db,resource)

    def rejected(self, resource="unit"):
        with self.assertRaises(AppliedEvidenceGateError):
            self.gate(resource)

    def history(self):
        return self.domain(),self.audit(),self.batches()

    def register_next(self, *, task="next-t", resource="unit", worker="next-w"):
        self.s.register_resource(resource)
        self.s.register_alias(worker,resource)
        self.s.register_intent(intent_id=task+"-intent",owner_subject="owner",action_key=task+"-action",
             project="p",queue="q",resource_id=resource,spec_sha256="9"*64)
        self.s.configure_grant(Grant(worker,"p","q","worker",1))
        self.s.seed_fixture(Assignment("p","q",task,worker,"o","r","a"),task+"-approval","2"*64,
             intent_id=task+"-intent",owner_subject="owner",action_key=task+"-action",spec_sha256="9"*64)
        self.s.handle(json.dumps({"v":1,"method":"submit","project":"p","queue":"q",
             "key":task+"-submit","version":0}).encode(),
             {"task_id":task,"approval_id":task+"-approval","recipient":worker,"digest":"2"*64},
             HostIdentity("c",1,"member"))

    def successor(self,method, *, task="next-t", worker="next-w", version=1, payload=None):
        bound=BoundFixtureService(self.store,resource_gate=AppliedEvidenceGate(self.store).must_allow_resource_in)
        subject=worker if method=="claim" else "a"
        channel="member" if method=="claim" else "internal"
        return bound.handle(json.dumps({"v":1,"method":method,"project":"p","queue":"q",
                 "task":task,"version":version,"key":task+"-"+method}).encode(),
                 payload or {},HostIdentity(subject,1,channel))

    def test_clean_ce_allows_readonly_opt_in_but_old_gate_still_holds(self):
        self.accepted_pair()
        self.rejected()
        self.apply()
        before=self.history()
        self.assertIsNone(self.gate())
        self.assertIsNone(self.gate(store=Store(self.path)))
        self.assert_gate_held()
        self.assertEqual(self.history(),before)

    def test_clean_nl_releases_only_extra_fixture_gate(self):
        self.accepted_pair(("N","L"))
        self.apply()
        self.assertIsNone(self.gate())
        self.assert_gate_held()

    def test_legacy_released_without_batch_and_unknown_are_blocked(self):
        self.rejected()
        self.store.record_fact("t","C","b"*64)
        self.store.record_fact("t","E","c"*64)
        self.assertEqual(self.store.snapshot("t")["state"],"RELEASED")
        self.rejected()
        self.s.register_resource("other-unit")
        self.assertIsNone(self.gate("other-unit"))

    def test_late_registration_and_new_intake_reblock_even_if_nonconflicting(self):
        self.accepted_pair()
        self.apply()
        self.assertIsNone(self.gate())
        s=self.statement("late","L","d")
        self.registry.seed_fixture(s)
        self.rejected()
        receipt=self.registry.intake(s,self.observer)
        self.rejected()
        self.review((s,receipt["observed_revision"]))
        self.rejected()
        self.assertEqual(self.store.snapshot("t")["state"],"RELEASED")
        self.assert_gate_held()

    def test_late_conflict_or_rejected_intake_never_passes(self):
        self.accepted_pair()
        self.apply()
        n=self.intake("late","N","d")
        self.rejected()
        self.review(n,"reject")
        self.rejected()
        self.assertTrue(self.ledger.proposal("t",self.reviewer)["quarantine"])

    def test_original_historical_review_survives_revocations_and_new_epochs(self):
        self.accepted_pair()
        self.apply()
        self.s.revoke("o","p","q")
        self.s.revoke("r","p","q")
        self.assertIsNone(self.gate())
        self.s.configure_grant(Grant("o","p","q","observer",3))
        self.s.configure_grant(Grant("r","p","q","reviewer",3))
        self.assertIsNone(self.gate())

    def test_missing_batch_or_core_fact_or_changed_revision_denies(self):
        self.accepted_pair()
        self.apply()
        with self.store._tx() as db:
            row=tuple(db.execute("SELECT * FROM fixture_evidence_applied_batches").fetchone())
            db.execute("DELETE FROM fixture_evidence_applied_batches")
        self.rejected()
        with self.store._tx() as db:
            db.execute("INSERT INTO fixture_evidence_applied_batches VALUES(?,?,?,?,?,?,?,?,?)",row)
            db.execute("UPDATE tasks SET revision=revision+1 WHERE task_id='t'")
        self.rejected()
        with self.store._tx() as db:
            db.execute("UPDATE tasks SET revision=revision-1 WHERE task_id='t'")
            db.execute("DELETE FROM facts WHERE task_id='t' AND fact='E'")
        self.rejected()

    def test_wrong_digest_lineage_and_core_provenance_deny(self):
        self.accepted_pair()
        self.apply()
        with self.store._tx() as db:
            old=db.execute("SELECT batch_sha256 FROM fixture_evidence_applied_batches").fetchone()[0]
            db.execute("UPDATE fixture_evidence_applied_batches SET batch_sha256=?",("f"*64,))
        self.rejected()
        with self.store._tx() as db:
            db.execute("UPDATE fixture_evidence_applied_batches SET batch_sha256=?",(old,))
            old=db.execute("SELECT lineage_sha256 FROM fixture_evidence_resolutions WHERE evidence_id='e1'").fetchone()[0]
            db.execute("UPDATE fixture_evidence_resolutions SET lineage_sha256=? WHERE evidence_id='e1'",("f"*64,))
        self.rejected()
        with self.store._tx() as db:
            db.execute("UPDATE fixture_evidence_resolutions SET lineage_sha256=? WHERE evidence_id='e1'",(old,))
            db.execute("UPDATE facts SET evidence_sha256=? WHERE fact='C'",("d"*64,))
        self.rejected()

    def test_missing_intake_or_resolution_is_not_complete_history(self):
        self.accepted_pair()
        self.apply()
        with self.store._tx() as db:
            db.execute("DELETE FROM fixture_evidence_resolutions WHERE evidence_id='e1'")
        self.rejected()
        with self.store._tx() as db:
            db.execute("DELETE FROM fixture_evidence_intake WHERE evidence_id='e1'")
        self.rejected()

    def test_misbound_batch_and_orphan_sources_block_globally(self):
        self.accepted_pair()
        self.apply()
        self.s.register_resource("other-unit")
        with self.store._tx() as db:
            db.execute("UPDATE fixture_evidence_applied_batches SET resource_id='other-unit'")
        self.rejected()
        self.rejected("other-unit")

    def test_independent_resource_isolation_with_known_unresolved_or_late_task(self):
        self.s.register_resource("other-unit")
        self.accepted_pair()
        self.rejected()
        self.assertIsNone(self.gate("other-unit"))
        self.apply()
        self.intake("late","N","d")
        self.rejected()
        self.assertIsNone(self.gate("other-unit"))

    def test_successor_claim_and_arm_only_while_clean(self):
        self.register_next()
        with self.assertRaises(SecurityError):
            self.successor("claim")
        self.accepted_pair()
        self.apply()
        claimed=self.successor("claim")
        self.assertEqual(claimed["state"],"CLAIMED")
        self.intake("late","L","d")
        with self.assertRaises(SecurityError):
            self.successor("report.arm",version=claimed["revision"],payload={"epoch":claimed["epoch"]})
        self.assertEqual(self.store.snapshot("next-t")["state"],"CLAIMED")
        self.assertFalse(self.store.snapshot("next-t")["spent"])

    def test_successor_spent_remains_spent_when_late_evidence_arrives(self):
        self.register_next()
        self.accepted_pair()
        self.apply()
        claimed=self.successor("claim")
        armed=self.successor("report.arm",version=claimed["revision"],payload={"epoch":claimed["epoch"]})
        self.assertEqual(armed["state"],"UNKNOWN")
        self.intake("late","N","d")
        self.rejected()
        self.assertEqual(self.store.snapshot("next-t"),armed)

    def test_missing_ready_schema_and_wrong_store_or_tx_denied(self):
        self.accepted_pair()
        self.apply()
        with self.store._tx() as db:
            db.execute("UPDATE fixture_bound_service_meta SET phase='INIT'")
        self.rejected()
        with self.store._tx() as db:
            db.execute("UPDATE fixture_bound_service_meta SET phase='READY'")
            db.execute("DROP TABLE fixture_evidence_reconcile_meta")
        self.rejected()
        other=Store(self.path.parent/"other.sqlite")
        with self.assertRaises(AppliedEvidenceGateError):
            self.gate(store=other)
        with closing(self.store._connect()) as db:
            with self.assertRaises(AppliedEvidenceGateError):
                AppliedEvidenceGate(self.store).must_allow_resource_in(db,"unit")

    def test_private_guard_never_provisions_schema_on_markerless_fixture(self):
        other=Store(self.path.parent/"other.sqlite")
        FixtureService(self.path.parent/"other.sqlite")
        IntentRegistry(other)
        EvidenceRegistry(other)
        with other._tx() as db:
            before=db.execute("SELECT name,sql FROM sqlite_master ORDER BY name").fetchall()
            gate=AppliedEvidenceGate(other)
            with self.assertRaises(AppliedEvidenceGateError):
                gate.must_allow_resource_in(db,"unit")
            self.assertEqual(db.execute("SELECT name,sql FROM sqlite_master ORDER BY name").fetchall(),before)


if __name__=="__main__":
    unittest.main()
