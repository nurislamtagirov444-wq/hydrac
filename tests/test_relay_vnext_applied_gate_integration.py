"""Joint acceptance for the opt-in applied-evidence gate.

All identities, grants, facts and effects are fictional. Each test uses a new
temporary Store. Exercise the real BoundFixtureService and FixtureReconciler,
not a fake gate, and never invoke an external transport. The companion
AppliedEvidenceGate implementation is owned by RELAY09 D2.
"""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import json
import sqlite3
import unittest

from ssfx.relay_vnext.applied_evidence_gate import AppliedEvidenceGate
from ssfx.relay_vnext.bound_service import BoundFixtureService
from ssfx.relay_vnext.evidence_gate import EvidenceGate, EvidenceGateError
from ssfx.relay_vnext.evidence_reconcile_fixture import FixtureReconciler, ReconcileError
from ssfx.relay_vnext.evidence_registry import (
    EvidenceContext, EvidenceError, EvidenceRegistry, EvidenceStatement,
)
from ssfx.relay_vnext.evidence_resolution import ResolutionLedger
from ssfx.relay_vnext.security import Assignment, Grant, HostIdentity, SecurityError
from ssfx.relay_vnext.store import Store


class AppliedGateIntegrationTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "fixture.sqlite"
        self.store = Store(self.path)
        self.s = BoundFixtureService(self.store)
        for unit in ("shared", "independent"):
            self.s.register_resource(unit)
        for n in (1, 2, 3, 4):
            q = f"q{n}"
            unit = self.unit(n)
            self.s.register_alias(f"w{n}", unit)
            for role, subject in (
                ("coordinator", "c"), ("worker", f"w{n}"),
                ("observer", f"o{n}"), ("reviewer", f"r{n}"),
                ("adapter", f"a{n}"),
            ):
                self.s.configure_grant(Grant(subject, "p", q, role, 1))
            self.s.register_intent(
                intent_id=f"i{n}", owner_subject="owner", action_key=f"action{n}",
                project="p", queue=q, resource_id=unit, spec_sha256="a"*64,
            )
            self.s.seed_fixture(
                Assignment("p", q, f"t{n}", f"w{n}", f"o{n}", f"r{n}", f"a{n}"),
                f"g{n}", str(n)*64, intent_id=f"i{n}", owner_subject="owner",
                action_key=f"action{n}", spec_sha256="a"*64,
            )
            self.call("submit", n, "c", {
                "task_id": f"t{n}", "approval_id": f"g{n}",
                "digest": str(n)*64, "recipient": f"w{n}",
            })

    @staticmethod
    def unit(n):
        return "shared" if n < 4 else "independent"

    def context(self, n):
        return EvidenceContext("p", f"q{n}", f"t{n}", f"g{n}", str(n)*64,
                               f"i{n}", f"w{n}", self.unit(n))

    def call(self, method, n, subject, payload=None, *, version=0,
             key="op", channel="member", epoch=1, service=None):
        raw = {"v": 1, "method": method, "project": "p", "queue": f"q{n}",
               "version": version, "key": key}
        if method != "submit":
            raw["task"] = f"t{n}"
        return (service or self.s).handle(
            json.dumps(raw).encode("ascii"), {} if payload is None else payload,
            HostIdentity(subject, epoch, channel),
        )

    def view(self, n):
        return self.store.snapshot(f"t{n}")

    def claim(self, n, *, service=None, key="op"):
        return self.call("claim", n, f"w{n}", version=self.view(n)["revision"],
                         service=service, key=key)

    def arm(self, n, claim, *, service=None, key="op"):
        return self.call("report.arm", n, f"a{n}", {"epoch": claim["epoch"]},
                         version=claim["revision"], channel="internal",
                         service=service, key=key)

    def enable(self, *, omit_context=()):
        self.registry = EvidenceRegistry(self.store)
        for n in (1, 2, 3, 4):
            if n not in omit_context:
                self.registry.bind_fixture(self.context(n))
        self.ledger = ResolutionLedger(self.store)
        self.reducer = FixtureReconciler(self.store)
        self.gate = AppliedEvidenceGate(self.store)
        self.s = BoundFixtureService(
            self.store, resource_gate=self.gate.must_allow_resource_in,
        )

    def start(self):
        # Even the first arm uses the real new gate against a clean fixture.
        self.enable()
        self.first = self.arm(1, self.claim(1))
        self.assertEqual(self.first["state"], "UNKNOWN")
        self.assertTrue(self.first["spent"])

    def reopen_service(self):
        peer = Store(self.path)
        return BoundFixtureService(
            peer, resource_gate=AppliedEvidenceGate(peer).must_allow_resource_in,
        )

    def statement(self, eid, fact, digest):
        return EvidenceStatement(eid, self.context(1), self.first["epoch"],
                                 fact, digest*64, "o1", 1)

    def register(self, eid, fact, digest):
        stmt = self.statement(eid, fact, digest)
        self.registry.seed_fixture(stmt)
        return stmt

    def intake(self, eid, fact, digest):
        stmt = self.register(eid, fact, digest)
        receipt = self.registry.intake(stmt, HostIdentity("o1", 1, "internal"))
        return stmt, receipt["observed_revision"]

    def review(self, item, decision="accept"):
        stmt, revision = item
        return self.ledger.resolve(stmt, HostIdentity("r1", 1, "member"),
                                   observed_revision=revision, decision=decision)

    def pair(self, labels=("C", "E")):
        self.review(self.intake("e1", labels[0], "b"))
        self.review(self.intake("e2", labels[1], "c"))

    def apply(self, ids=("e1", "e2"), *, reducer=None, identity=None):
        return (reducer or self.reducer).apply(
            "t1", identity or HostIdentity("r1", 1, "member"),
            expected_revision=self.first["revision"], evidence_ids=ids,
        )

    def rows(self):
        # Include every table, not a hand-picked state projection. Explicitly
        # injected test-only corruption is snapshotted AFTER the injection.
        with closing(sqlite3.connect(self.path)) as db:
            names = [row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            )]
            return {name: sorted(db.execute(
                'SELECT * FROM "' + name.replace('"', '""') + '"'
            ).fetchall(), key=repr) for name in names}

    def denied(self, fn, *args, **kwargs):
        before = self.rows()
        with self.assertRaises(SecurityError):
            fn(*args, **kwargs)
        self.assertEqual(self.rows(), before)

    def denied_apply(self, *args, **kwargs):
        before = self.rows()
        with self.assertRaises(ReconcileError):
            self.apply(*args, **kwargs)
        self.assertEqual(self.rows(), before)

    def applied(self):
        before = self.rows()
        receipt = self.apply()
        self.assertTrue(receipt["synthetic_core_applied"])
        self.assertFalse(receipt["effective_release"])
        self.assertFalse(receipt["admission"])
        self.assertFalse(receipt["dispatch"])
        self.assertFalse(receipt["execution_verified"])
        view = self.view(1)
        self.assertEqual((view["state"], view["spent"], view["epoch"], view["revision"]),
                         ("RELEASED", True, self.first["epoch"], self.first["revision"]+2))
        after = self.rows()
        changed = {"tasks", "facts", "fixture_evidence_applied_batches"}
        self.assertEqual({k:v for k,v in before.items() if k not in changed},
                         {k:v for k,v in after.items() if k not in changed})
        self.assertEqual(len(after["fixture_evidence_applied_batches"]), 1)
        with self.store._tx() as db:
            self.assertEqual([r[0] for r in db.execute(
                "SELECT state FROM fixture_evidence_intake ORDER BY evidence_id"
            )], ["PENDING", "PENDING"])
            # Existing conservative gate is not weakened by the new module.
            with self.assertRaises(EvidenceGateError):
                EvidenceGate(self.store).must_allow_resource_in(db, "shared")
        return receipt

    def test_ce_through_real_bound_claim_and_arm_after_reopen(self):
        self.start()
        self.pair()
        self.denied(self.claim, 2)
        self.applied()
        before = self.rows()
        with self.store._tx() as db:
            self.assertIsNone(self.gate.must_allow_resource_in(db, "shared"))
        self.assertEqual(self.rows(), before)
        peer = self.reopen_service()
        second = self.arm(2, self.claim(2, service=peer), service=peer)
        self.assertEqual(second["state"], "UNKNOWN")
        self.assertTrue(second["spent"])
        self.assertEqual(self.view(1)["facts"], {"C":"b"*64, "E":"c"*64})
        self.denied(self.claim, 3, service=peer)

    def test_nl_through_real_bound_claim_and_arm(self):
        self.start()
        self.pair(("N", "L"))
        self.applied()
        second = self.arm(2, self.claim(2))
        self.assertEqual((second["state"], second["spent"]), ("UNKNOWN", True))
        self.assertEqual(self.view(1)["facts"], {"N":"b"*64, "L":"c"*64})

    def test_late_conflict_after_claim_before_arm_is_a_gate_denial(self):
        self.start()
        self.pair()
        self.applied()
        second = self.claim(2)
        late = self.intake("late", "N", "d")
        # Even if the new contradictory assertion is rejected by a reviewer,
        # its existence and original conflict reference are not erased.
        self.review(late, "reject")
        self.denied(self.arm, 2, second)
        self.assertEqual(self.view(2), second)
        self.assertFalse(self.view(2)["spent"])
        self.assertEqual(self.view(1)["state"], "RELEASED")
        self.denied_apply()

    def test_late_conflict_after_successor_arm_preserves_spent_epoch(self):
        self.start()
        self.pair()
        self.applied()
        claim = self.claim(2)
        second = self.arm(2, claim)
        self.review(self.intake("late", "N", "d"))
        before = self.rows()
        # This is an exact historical service reply, not another arm.
        self.assertEqual(self.arm(2, claim), second)
        self.assertEqual(self.rows(), before)
        with self.store._tx() as db:
            with self.assertRaises(ValueError):
                self.gate.must_allow_resource_in(db, "shared")
        self.assertEqual(self.rows(), before)
        self.denied(self.claim, 3)
        self.assertEqual(self.view(2), second)
        self.assertTrue(self.view(2)["spent"])
        self.assertEqual(self.view(1)["state"], "RELEASED")
        self.assertNotIn("X", self.view(1)["facts"])

    def test_nonconflicting_new_unresolved_then_rejected_receipt_reblocks(self):
        self.start()
        self.pair()
        self.applied()
        late = self.intake("late", "L", "d")
        self.denied(self.claim, 2)
        self.review(late, "reject")
        self.denied(self.claim, 2)
        self.denied_apply()
        self.assertEqual(self.view(1)["state"], "RELEASED")

    def test_even_accepted_nonconflicting_late_receipt_requires_new_contract(self):
        self.start()
        self.pair()
        self.applied()
        self.review(self.intake("late", "L", "d"))
        self.denied(self.claim, 2)
        self.denied_apply(("e1", "e2", "late"))
        self.assertEqual(self.view(1)["facts"], {"C":"b"*64, "E":"c"*64})

    def test_late_registration_without_intake_blocks(self):
        self.start()
        self.pair()
        self.applied()
        self.register("late", "L", "d")
        self.denied(self.claim, 2)
        self.denied_apply()

    def test_legacy_released_without_context_or_batch_is_not_provenance(self):
        # Legitimate historical SYNTHETIC legacy path before registry install.
        self.first = self.arm(1, self.claim(1))
        for fact, char in (("C", "b"), ("E", "c")):
            self.call("report.receipt", 1, "o1", {
                "fact": fact, "evidence_sha256": char*64,
            }, version=self.view(1)["revision"], key=fact, channel="internal")
        self.assertEqual(self.view(1)["state"], "RELEASED")
        self.enable(omit_context=(1,))
        self.denied(self.claim, 2)
        self.assertEqual(self.view(1)["facts"], {"C":"b"*64, "E":"c"*64})
        self.assertEqual(self.rows()["fixture_evidence_applied_batches"], [])

    def test_corrupt_batch_hash_stale_revision_and_missing_batch(self):
        self.start()
        self.pair()
        self.applied()
        with self.store._tx() as db:
            original = tuple(db.execute(
                "SELECT * FROM fixture_evidence_applied_batches WHERE task_id='t1'"
            ).fetchone())
        mutations = (
            ("UPDATE fixture_evidence_applied_batches SET batch_sha256=? WHERE task_id='t1'",
             ("f"*64,)),
            ("UPDATE fixture_evidence_applied_batches SET after_revision=after_revision+1 "
             "WHERE task_id='t1'", ()),
            ("DELETE FROM fixture_evidence_applied_batches WHERE task_id='t1'", ()),
        )
        for sql, params in mutations:
            with self.subTest(sql=sql):
                with self.store._tx() as db:
                    db.execute(sql, params)
                self.denied(self.claim, 2)
                with self.store._tx() as db:
                    db.execute("DELETE FROM fixture_evidence_applied_batches WHERE task_id='t1'")
                    db.execute("INSERT INTO fixture_evidence_applied_batches VALUES(?,?,?,?,?,?,?,?,?)",
                               original)
        # Recovery here is an explicit test-fixture restoration, not a product
        # repair or a retry based on unknown outcomes.
        self.assertEqual(self.claim(2)["state"], "CLAIMED")

    def test_wrong_canonical_batch_resource_denies_both_candidate_resources(self):
        self.start()
        self.pair()
        self.applied()
        with self.store._tx() as db:
            db.execute("UPDATE fixture_evidence_applied_batches SET resource_id='independent' "
                       "WHERE task_id='t1'")
        self.denied(self.claim, 2)
        self.denied(self.claim, 4)

    def test_duplicate_member_with_recomputed_hash_is_not_valid_batch(self):
        self.start()
        self.pair()
        self.applied()
        with self.store._tx() as db:
            row = tuple(db.execute(
                "SELECT * FROM fixture_evidence_applied_batches WHERE task_id='t1'"
            ).fetchone())
            members = json.loads(row[7])
            members.append(members[0])
            compact = lambda value: json.dumps(
                value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
            binding = list(row[:7]) + [compact(members)]
            context = list(db.execute(
                "SELECT * FROM fixture_evidence_context WHERE task_id='t1'"
            ).fetchone())
            digest = hashlib.sha256(compact(
                ["fixture-reconcile-v1", binding, context]
            ).encode("ascii")).hexdigest()
            db.execute("UPDATE fixture_evidence_applied_batches SET batch_json=?,batch_sha256=? "
                       "WHERE task_id='t1'", (binding[-1], digest))
        self.denied(self.claim, 2)

    def test_missing_resolution_of_applied_member_is_denied(self):
        self.start()
        self.pair()
        self.applied()
        with self.store._tx() as db:
            db.execute("DELETE FROM fixture_evidence_resolutions WHERE evidence_id='e2'")
        self.denied(self.claim, 2)

    def test_observer_and_reviewer_rotation_preserves_history_not_adoption(self):
        self.start()
        self.pair()
        self.s.revoke("o1", "p", "q1")
        self.applied()
        self.s.revoke("r1", "p", "q1")
        self.s.configure_grant(Grant("o1", "p", "q1", "observer", 3))
        self.s.configure_grant(Grant("r1", "p", "q1", "reviewer", 3))
        self.denied_apply()
        self.denied_apply(identity=HostIdentity("r1", 3, "member"))
        before = self.rows()
        stmt = EvidenceStatement("new", self.context(1), self.first["epoch"],
                                 "L", "d"*64, "o1", 3)
        with self.assertRaises(EvidenceError):
            self.registry.seed_fixture(stmt)
        self.assertEqual(self.rows(), before)
        # New task uses different scoped participants. The prior valid
        # historical resolution is not erased by grant rotation.
        second = self.arm(2, self.claim(2, service=self.reopen_service()))
        self.assertEqual(second["state"], "UNKNOWN")

    def test_unrelated_clean_resource_remains_usable_during_late_hold(self):
        self.start()
        self.pair()
        self.applied()
        self.intake("late", "N", "d")
        self.denied(self.claim, 2)
        before = self.view(1)
        other = self.arm(4, self.claim(4))
        self.assertEqual(other["state"], "UNKNOWN")
        self.assertEqual(self.view(1), before)
        self.denied(self.claim, 2)

    def test_batch_insert_failure_rolls_back_then_exact_replay_is_historical(self):
        self.start()
        self.pair()
        before = self.rows()
        with self.store._tx() as db:
            db.execute("CREATE TRIGGER fail_batch BEFORE INSERT ON fixture_evidence_applied_batches "
                       "BEGIN SELECT RAISE(ABORT,'fixture failure'); END")
        self.denied_apply()
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.view(1), self.first)
        self.denied(self.claim, 2)
        with self.store._tx() as db:
            db.execute("DROP TRIGGER fail_batch")
        receipt = self.applied()
        after = self.rows()
        peer = FixtureReconciler(Store(self.path))
        self.assertEqual(self.apply(("e2", "e1"), reducer=peer), receipt)
        self.assertEqual(self.rows(), after)
        claim = self.claim(2)
        self.assertEqual(self.arm(2, claim)["state"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
