"""Synthetic pending-evidence gate; no external evidence, task or authority edits."""
from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from ssfx.relay_vnext.evidence_gate import (
    EvidenceGate, EvidenceGateError, must_allow_resource_in,
)
from ssfx.relay_vnext.evidence_registry import (
    EvidenceContext, EvidenceStatement, EvidenceRegistry,
)
from ssfx.relay_vnext.intent_registry import IntentRegistry
from ssfx.relay_vnext.security import Grant, HostIdentity, Assignment
from ssfx.relay_vnext.service import FixtureService
from ssfx.relay_vnext.store import Store


class EvidenceGateTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "fixture.sqlite"
        self.service = FixtureService(self.path)
        self.store = self.service._store
        self.intents = IntentRegistry(self.store)
        self.registry = EvidenceRegistry(self.store)
        self.gate = EvidenceGate(self.store)
        self.observer = HostIdentity("o", 1, "internal")
        for subject, role in (("c", "coordinator"), ("w1", "worker"),
                              ("w2", "worker"), ("w3", "worker"),
                              ("o", "observer"), ("r", "reviewer"),
                              ("a", "adapter")):
            self.service.configure_grant(Grant(subject, "p", "q", role, 1))
        for resource in ("unit", "other"):
            self.intents.register_resource(resource)
        for n in (1, 2, 3):
            resource = "unit" if n < 3 else "other"
            self.intents.register_alias(f"w{n}", resource)
            args = dict(intent_id=f"i{n}", owner_subject="owner",
                        action_key=f"action{n}", project="p", queue="q",
                        spec_sha256="a"*64)
            self.intents.register_intent(**args, resource_id=resource)
            # Trusted test harness wires the future service assignment in
            # the SAME tx as canonical binding. Existing service untouched.
            with self.store._tx() as db:
                self.intents.bind_task_in(db, **args, approval_id=f"g{n}",
                                         task_id=f"t{n}", recipient=f"w{n}",
                                         digest=str(n)*64)
                db.execute("INSERT INTO service_assignments VALUES(?,?,?,?,?,?,?,?,?)",
                           (f"t{n}", "p", "q", f"w{n}", "o", "r", "a",
                            f"g{n}", str(n)*64))
            self.invoke("submit", n, "c",
                        {"approval_id": f"g{n}", "task_id": f"t{n}",
                         "recipient": f"w{n}", "digest": str(n)*64})

    def invoke(self, method, n, subject, payload=None, *, version=0,
               channel="member"):
        raw = {"v": 1, "method": method, "project": "p", "queue": "q",
               "key": f"op{n}", "version": version}
        if method != "submit":
            raw["task"] = f"t{n}"
        return self.service.handle(json.dumps(raw).encode(), payload or {},
                                   HostIdentity(subject, 1, channel))

    def arm_first(self):
        self.invoke("claim", 1, "w1", version=1)
        return self.invoke("report.arm", 1, "a", {"epoch": 1}, version=2,
                           channel="internal")

    def release_first(self):
        self.arm_first()
        self.store.record_fact("t1", "C", "c"*64)
        self.store.record_fact("t1", "E", "e"*64)
        self.assertEqual(self.store.snapshot("t1")["state"], "RELEASED")

    def context(self, n=1):
        return EvidenceContext("p", "q", f"t{n}", f"g{n}", str(n)*64,
                               f"i{n}", f"w{n}", "unit" if n < 3 else "other")

    def statement(self, *, context=None, fact="X", sha="d", evidence_id="ev"):
        context = context or self.context()
        self.registry.bind_fixture(context)
        evidence = EvidenceStatement(evidence_id, context, 1, fact,
                                     sha*64, "o", 1)
        self.registry.seed_fixture(evidence)
        return evidence

    def pending(self, **kw):
        evidence = self.statement(**kw)
        return self.registry.intake(evidence, self.observer)

    def allow(self, resource):
        with self.store._tx() as db:
            return self.gate.must_allow_resource_in(db, resource)

    def rows(self):
        names = ("approvals", "tasks", "facts", "outbox", "service_grants",
                 "service_claims", "service_assignments", "service_replies",
                 "fixture_task_bindings", "fixture_evidence_context",
                 "fixture_evidence_registry", "fixture_evidence_intake")
        with closing(sqlite3.connect(self.path)) as db:
            return {name: set(db.execute("SELECT * FROM " + name).fetchall())
                    for name in names}

    def test_clean_known_resources_pass_without_new_authority(self):
        before = self.rows()
        with self.store._tx() as db:
            self.assertIsNone(must_allow_resource_in(db, "unit"))
            self.assertIsNone(self.gate.must_allow_resource_in(db, "other"))
        for resource in ("absent", True, "", "x"*200):
            with self.subTest(resource=resource), self.assertRaises(EvidenceGateError):
                self.allow(resource)
        self.assertEqual(self.rows(), before)

    def test_pending_after_release_blocks_canonical_resource_only(self):
        self.release_first()
        # Even a nonconflicting valid assertion remains PENDING; no reducer.
        reply = self.pending(fact="C", sha="c")
        self.assertFalse(reply["conflict_pending"])
        before = self.rows()
        with self.assertRaises(EvidenceGateError):
            self.allow("unit")
        self.assertIsNone(self.allow("other"))
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.store.snapshot("t1")["state"], "RELEASED")

    def test_late_conflict_fences_already_claimed_successor_before_arm(self):
        self.release_first()
        with self.store._tx() as db:
            self.intents.must_have_free_resource_in(db, "t2")
            self.gate.must_allow_resource_in(db, "unit")
            claim = self.store._claim_in(db, "t2", "w2")
        self.assertTrue(self.pending(fact="N")["conflict_pending"])
        before = self.rows()
        with self.assertRaises(EvidenceGateError):
            with self.store._tx() as db:
                self.intents.must_have_free_resource_in(db, "t2")
                self.gate.must_allow_resource_in(db, "unit")
                self.store._arm_in(db, "t2", claim["epoch"])
        self.assertEqual(self.rows(), before)
        self.assertFalse(self.store.snapshot("t2")["spent"])
        with self.store._tx() as db:
            self.intents.must_have_free_resource_in(db, "t3")
            self.gate.must_allow_resource_in(db, "other")
            self.assertEqual(self.store._claim_in(db, "t3", "w3")["state"], "CLAIMED")

    def test_observer_revocation_never_clears_durable_pending(self):
        self.release_first()
        self.pending()
        self.service.revoke("o", "p", "q")
        before = self.rows()
        with self.assertRaises(EvidenceGateError):
            self.allow("unit")
        self.assertIsNone(self.allow("other"))
        self.assertEqual(self.rows(), before)

    def test_seed_only_correct_binding_is_not_pending(self):
        self.release_first()
        self.statement()
        before = self.rows()
        self.assertIsNone(self.allow("unit"))
        self.assertIsNone(self.allow("other"))
        self.assertEqual(self.rows(), before)

    def test_mismatch_between_canonical_and_context_fails_closed(self):
        self.release_first()
        wrong = replace(self.context(), resource_id="other")
        self.pending(context=wrong)
        before = self.rows()
        # Isolation cannot be proved while canonical and asserted IDs disagree.
        for resource in ("unit", "other"):
            with self.assertRaises(EvidenceGateError):
                self.allow(resource)
        self.assertEqual(self.rows(), before)

    def test_unbound_context_fails_closed_even_without_intake(self):
        # Trusted harness creates unrelated bare approval for a negative test.
        self.service.seed_fixture(Assignment("p", "q", "unbound", "w1", "o", "r", "a"),
                                  "bare", "a"*64)
        self.registry.bind_fixture(EvidenceContext("p", "q", "unbound",
                                                   "bare", "a"*64, "unknown",
                                                   "w1", "unit"))
        before = self.rows()
        with self.assertRaises(EvidenceGateError):
            self.allow("other")
        self.assertEqual(self.rows(), before)

    def test_invalid_pending_lineage_is_not_ignored(self):
        self.release_first()
        self.pending()
        # Deliberately corrupt a synthetic receipt, not any real data.
        with self.store._tx() as db:
            db.execute("UPDATE fixture_evidence_intake SET received_epoch=99")
        before = self.rows()
        for resource in ("unit", "other"):
            with self.assertRaises(EvidenceGateError):
                self.allow(resource)
        self.assertEqual(self.rows(), before)

    def test_orphan_intake_is_not_silently_removed_by_join(self):
        # Simulate damaged fixture bytes logically via a separate trusted
        # test-only SQLite connection with FK enforcement deliberately off.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys=OFF")
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 0)
            db.execute("INSERT INTO fixture_evidence_intake VALUES(?,?,?,?,?,?)",
                       ("orphan", 1, "o", 1, "PENDING", 0))
        before = self.rows()
        with self.assertRaises(EvidenceGateError):
            self.allow("other")
        self.assertEqual(self.rows(), before)

    def test_transaction_query_only_wrong_format_and_wrong_full_store(self):
        with closing(self.store._connect()) as db:
            with self.assertRaises(EvidenceGateError):
                must_allow_resource_in(db, "unit")
        with self.store._tx() as db:
            db.execute("PRAGMA query_only=ON")
            with self.assertRaises(EvidenceGateError):
                must_allow_resource_in(db, "unit")
            db.execute("PRAGMA query_only=OFF")
        bare = Store(self.path.parent / "bare.sqlite")
        with bare._tx() as db, self.assertRaises(EvidenceGateError):
            must_allow_resource_in(db, "unit")
        other = FixtureService(self.path.parent / "other.sqlite")
        intents = IntentRegistry(other._store)
        intents.register_resource("unit")
        EvidenceRegistry(other._store)
        with other._store._tx() as db, self.assertRaisesRegex(EvidenceGateError, "wrong_store"):
            self.gate.must_allow_resource_in(db, "unit")

    def test_pending_intake_and_gate_share_caller_transaction_and_rollback(self):
        self.release_first()
        evidence = self.statement()
        before = self.rows()
        # Gate observes an uncommitted pending row from the same transaction;
        # propagate denial so that the synthetic intake rolls back with it.
        with self.assertRaises(EvidenceGateError):
            with self.store._tx() as db:
                self.registry._intake_in(db, evidence, self.observer)
                self.gate.must_allow_resource_in(db, "unit")
        self.assertEqual(self.rows(), before)
        self.assertIsNone(self.allow("unit"))


if __name__ == "__main__":
    unittest.main()
