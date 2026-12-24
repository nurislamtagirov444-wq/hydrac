"""Trusted synthetic resolution ledger; no effective fact or hold transitions."""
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
from ssfx.relay_vnext.security import Assignment, Grant, HostIdentity
from ssfx.relay_vnext.intent_registry import IntentRegistry
from ssfx.relay_vnext.service import FixtureService
from ssfx.relay_vnext.store import Store


class EvidenceResolutionTests(unittest.TestCase):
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

    def test_exact_replay_after_reopen_keeps_pending_and_domain_unchanged(self):
        item=self.intake("e1","C","b")
        before=self.domain()
        first=self.review(item)
        self.assertEqual(first["decision"],"accept")
        self.assertFalse(first["applied"])
        self.assertFalse(first["effective_release"])
        audit=self.audit()
        peer=ResolutionLedger(Store(self.path))
        self.assertEqual(self.review(item,ledger=peer),first)
        self.denied(self.review,item,decision="reject")
        self.assertEqual(self.domain(),before)
        self.assertEqual(self.audit(),audit)
        self.assertEqual(self.ledger.proposal("t",self.reviewer)["proposed_state"],"UNKNOWN")

    def test_full_reviewed_pair_only_proposes_release_never_applies(self):
        c=self.intake("e1","C","b")
        e=self.intake("e2","E","c")
        before=self.domain()
        self.review(c)
        self.assertEqual(self.ledger.proposal("t",self.reviewer)["proposed_state"],"UNKNOWN")
        self.review(e)
        proposal=self.ledger.proposal("t",self.reviewer)
        self.assertEqual(proposal["proposed_state"],"RELEASED")
        self.assertEqual(proposal["accepted_evidence_ids"],["e1","e2"])
        self.assertFalse(proposal["effective_release"])
        self.assertEqual(self.store.snapshot("t")["state"],"UNKNOWN")
        self.assertEqual(self.domain(),before)

    def test_n_l_pair_and_rejected_evidence_conservative(self):
        first=self.intake("e1","N","b")
        second=self.intake("e2","L","c")
        self.review(first)
        self.review(second,decision="reject")
        self.assertEqual(self.ledger.proposal("t",self.reviewer)["proposed_state"],"UNKNOWN")
        self.assertEqual(self.ledger.proposal("t",self.reviewer)["rejected_evidence_ids"],["e2"])

    def test_legacy_fact_not_adopted_as_reviewed_evidence(self):
        # Synthetic prior core state injection: the resolver MUST NOT use it.
        self.store.record_fact("t","C","a"*64)
        item=self.intake("e1","E","b")
        before=self.domain()
        self.review(item)
        proposal=self.ledger.proposal("t",self.reviewer)
        self.assertEqual(proposal["proposed_state"],"UNKNOWN")
        self.assertEqual(proposal["accepted_evidence_ids"],["e1"])
        self.assertEqual(self.domain(),before)

    def test_late_conflicting_c_n_yields_sticky_quarantine_with_original_refs(self):
        # Simulate prior legacy release, not verified evidence.
        self.store.record_fact("t","N","a"*64)
        self.store.record_fact("t","L","f"*64)
        c=self.intake("e1","C","b")
        n=self.intake("e2","N","c")
        before=self.domain()
        self.review(c)
        self.review(n,decision="reject")
        proposal=self.ledger.proposal("t",self.reviewer)
        self.assertEqual(proposal["proposed_state"],"CONFLICT")
        self.assertTrue(any(row["reason"]=="contradictory_c_n" and
                            {row["evidence_a"],row["evidence_b"]}=={"e1","e2"}
                            for row in proposal["quarantine"]))
        self.assertEqual(self.store.snapshot("t")["state"],"RELEASED")
        self.assertNotIn("X",self.store.snapshot("t")["facts"])
        self.assertEqual(self.domain(),before)
        peer=ResolutionLedger(Store(self.path))
        self.assertEqual(peer.proposal("t",self.reviewer),proposal)

    def test_duplicate_label_different_digest_and_explicit_x_are_quarantined(self):
        c1=self.intake("e1","C","b")
        c2=self.intake("e2","C","c")
        x=self.intake("e3","X","d")
        before=self.domain()
        self.review(c1)
        self.review(c2)
        self.review(x)
        rows=self.ledger.proposal("t",self.reviewer)["quarantine"]
        self.assertTrue(any(r["reason"]=="duplicate_label_digest" and
                            {r["evidence_a"],r["evidence_b"]}=={"e1","e2"} for r in rows))
        self.assertTrue(any(r["reason"]=="explicit_x" and
                            r["evidence_a"]==r["evidence_b"]=="e3" for r in rows))
        self.assertNotIn("X",self.store.snapshot("t")["facts"])
        self.assertEqual(self.domain(),before)

    def test_conflict_after_first_review_before_second_is_not_release_candidate(self):
        self.review(self.intake("e1","C","b"))
        e=self.intake("e2","E","c")
        self.review(e)
        self.assertEqual(self.ledger.proposal("t",self.reviewer)["proposed_state"],"RELEASED")
        n=self.intake("e3","N","d")
        proposal=self.ledger.proposal("t",self.reviewer)
        self.assertEqual(proposal["proposed_state"],"CONFLICT")
        self.assertFalse(proposal["effective_release"])
        self.review(n)
        self.assertEqual(self.ledger.proposal("t",self.reviewer)["proposed_state"],"CONFLICT")

    def test_observer_revoke_preserves_old_intake_but_reviewer_revoke_fences(self):
        item=self.intake("e1","N","b")
        self.s.revoke("o","p","q")
        self.review(item)
        self.s.revoke("r","p","q")
        audit=self.audit()
        self.denied(self.review,item)
        self.s.configure_grant(Grant("r","p","q","reviewer",3))
        self.denied(self.review,item,identity=HostIdentity("r",3))
        self.denied(self.ledger.proposal,"t",HostIdentity("r",3))
        self.assertEqual(self.audit(),audit)

    def test_wrong_role_scope_stale_revision_and_unregistered_intake_denied(self):
        item=self.intake("e1","C","b")
        stmt,rev=item
        before=self.audit()
        for identity in (HostIdentity("w",1),HostIdentity("o",1,"internal"),
                         HostIdentity("a",1,"internal"),HostIdentity("r",2)):
            self.denied(self.review,item,identity=identity)
        self.denied(self.ledger.resolve,stmt,self.reviewer,observed_revision=rev-1,decision="accept")
        self.denied(self.ledger.resolve,replace(stmt,context=replace(self.context,queue="wrong")),
                    self.reviewer,observed_revision=rev,decision="accept")
        self.denied(self.ledger.resolve,replace(stmt,lease_epoch=999),self.reviewer,
                    observed_revision=rev,decision="accept")
        other=self.statement("e2","E","c")
        self.registry.seed_fixture(other)
        self.denied(self.ledger.resolve,other,self.reviewer,observed_revision=rev,decision="accept")
        self.assertEqual(self.audit(),before)

    def test_corrupt_intake_and_historical_resolution_refused(self):
        item=self.intake("e1","C","b")
        before=self.audit()
        with self.store._tx() as db:
            db.execute("UPDATE fixture_evidence_intake SET received_epoch=99 WHERE evidence_id='e1'")
        self.denied(self.review,item)
        self.assertEqual(self.audit(),before)
        with self.store._tx() as db:
            db.execute("UPDATE fixture_evidence_intake SET received_epoch=1 WHERE evidence_id='e1'")
        self.review(item)
        with self.store._tx() as db:
            db.execute("UPDATE fixture_evidence_resolutions SET lineage_sha256=? WHERE evidence_id='e1'",
                       ("f"*64,))
        self.denied(self.review,item)
        self.denied(self.ledger.proposal,"t",self.reviewer)

    def test_atomic_rollback_and_quarantine_insert_fault(self):
        item=self.intake("e1","C","b")
        self.intake("e2","N","c")
        before=self.audit()
        domain=self.domain()
        stmt,rev=item
        with self.assertRaises(RuntimeError):
            with self.store._tx() as db:
                self.ledger.resolve_in(db,stmt,self.reviewer,observed_revision=rev,decision="accept")
                raise RuntimeError("fault before commit")
        self.assertEqual(self.audit(),before)
        with self.store._tx() as db:
            db.execute("CREATE TRIGGER quarantine_fail BEFORE INSERT ON fixture_evidence_quarantine "
                       "BEGIN SELECT RAISE(ABORT,'fixture fault'); END")
        self.denied(self.review,item)
        self.assertEqual(self.audit(),before)
        self.assertEqual(self.domain(),domain)

    def test_wrong_store_and_no_transaction_helper_rejected(self):
        item=self.intake("e1","C","b")
        stmt,rev=item
        other=Store(self.path.parent/"other.sqlite")
        with other._tx() as db:
            self.denied(self.ledger.resolve_in,db,stmt,self.reviewer,
                        observed_revision=rev,decision="accept")
        with closing(self.store._connect()) as db:
            self.denied(self.ledger.resolve_in,db,stmt,self.reviewer,
                        observed_revision=rev,decision="accept")
        self.assertEqual(self.audit()["fixture_evidence_resolutions"],[])


    def test_markerless_public_fixture_refused_before_resolution_schema_creation(self):
        # No raw SQL corruption: isolated public harness constructors can
        # produce service/intent/evidence tables without a bound READY marker.
        path=self.path.parent/"markerless.sqlite"
        core=Store(path)
        FixtureService(path)
        IntentRegistry(core)
        EvidenceRegistry(core)
        def schema_rows():
            with closing(sqlite3.connect(path)) as db:
                return db.execute("SELECT name,sql FROM sqlite_master ORDER BY name").fetchall()
        before=schema_rows()
        self.assertNotIn("fixture_bound_service_meta",{row[0] for row in before})
        self.denied(ResolutionLedger,core)
        self.assertEqual(schema_rows(),before)

    def test_current_marker_required_for_resolution_replay_new_decision_and_proposal(self):
        first=self.intake("e1","C","b")
        self.review(first)
        second=self.intake("e2","E","c")
        domain=self.domain()
        audit=self.audit()
        with self.store._tx(write=False) as db:
            ddl=db.execute("SELECT sql FROM sqlite_master WHERE "
                           "name='fixture_bound_service_meta'").fetchone()[0]
        # Deliberate test-only corruption of bound marker; the rest of the
        # canonical fixture and historical decision remain untouched.
        for variant in ("INIT","malformed","missing"):
            with self.subTest(variant=variant):
                try:
                    with self.store._tx() as db:
                        db.execute("DROP TABLE fixture_bound_service_meta")
                        if variant=="INIT":
                            db.execute(ddl)
                            db.execute("INSERT INTO fixture_bound_service_meta VALUES(1,1,'INIT')")
                        elif variant=="malformed":
                            db.execute("CREATE TABLE fixture_bound_service_meta "
                                       "(singleton INTEGER,version INTEGER,phase TEXT)")
                            db.execute("INSERT INTO fixture_bound_service_meta VALUES(1,2,'READY')")
                    self.denied(self.review,first)  # historical replay
                    self.denied(self.review,second)  # new decision
                    self.denied(self.ledger.proposal,"t",self.reviewer)
                    self.assertEqual(self.domain(),domain)
                    self.assertEqual(self.audit(),audit)
                finally:
                    with self.store._tx() as db:
                        db.execute("DROP TABLE IF EXISTS fixture_bound_service_meta")
                        db.execute(ddl)
                        db.execute("INSERT INTO fixture_bound_service_meta VALUES(1,1,'READY')")
        self.assertEqual(self.domain(),domain)
        self.assertEqual(self.audit(),audit)


if __name__=="__main__":
    unittest.main()
