"""Offline continuity regression fixtures. No provider, network or credentials."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ssfx.coordination import InvalidEvent
from ssfx.delivery_contract import validate_intent
from ssfx.relay_protocol import RelayStore
from ssfx.task_protocol import compile_task
from ssfx.team_policy import plan_assignment

BASE = "b" * 40
REPO = "fixture-owner/fixture-repo"
COORD = "coord-host"
JOURNAL = {"schema": 1, "tasks": [{"number": 1, "reported": False,
                    "implementation": "in_progress", "evidence": ["fixture"]}]}
ROSTER = {COORD: ("coord", "coord-team", "coordinator")}
for i in range(1, 4):
    ROSTER[f"w{i}"] = (f"D1-0{i}", "team-a", "worker")
    ROSTER[f"r{i}"] = (f"D2-0{i}", "team-b", "verifier")


def digest(s):
    return sha256(s.encode()).hexdigest()


def job(i, *, path=None, budget=3, slot=None):
    slot = i if slot is None else slot
    tid, worker, reviewer = f"Z1-job{i}", f"D1-0{slot}", f"D2-0{slot}"
    route = dict(provider="offline", account_alias="fixture", model="fixture-model", effort="low",
                 catalog_rev="r1", current_catalog_rev="r1", tool_grants=[])
    compiled = compile_task(dict(v=1, id=tid, role="worker", goal="Review fixture", input_refs=[],
        constraints=["No external action"], accept=[{"id": "a", "criterion": "Check fixture"}],
        deliverable="Offline result"), route)
    payload = compiled["prompt"].encode("utf-8")
    intent = dict(owner_task=1, recipient=worker, task_id=tid, spec_rev=compiled["spec_rev"],
        source_sha=BASE, provider="offline", account_alias="fixture", account_revision="a1",
        model="fixture-model", effort="low", catalog_rev="r1", transport="fixture",
        host_id=f"w{slot}", tab_id=None, chat_id=None, payload_sha256=sha256(payload).hexdigest(),
        nonce_sha256=digest(f"nonce-{i}"), operation_id=f"op-{i}")

    def auth(role, principal):
        return dict(role=role, principal=principal, local_confirmed=True, acknowledged=True,
                    available=True, capabilities=["read_refs"], budget_remaining=20)
    paths = [path or f"ssfx/unit{i}"]
    plan = plan_assignment(dict(owner_task=1, task_id=tid, base_sha=BASE, paths=paths,
        dependencies=[], budget=budget, required_capabilities=["read_refs"]), JOURNAL,
        authority={worker: auth("worker", f"w{slot}"), reviewer: auth("reviewer", f"r{slot}")},
        active_assignments=[], completed_dependencies=[], expected_base=BASE, approved_paths=paths)
    assert plan["status"] == "planned"
    options = dict(trusted_source=COORD, compiled=compiled, payload_bytes=payload, plan=plan,
        authority_revision=digest("authority-1"), worker_principal=f"w{slot}", reviewer_principal=f"r{slot}",
        lease_id=digest(f"lease-{i}"))
    return intent, options


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "relay.db"
        self.reopen()

    def reopen(self):
        self.store = RelayStore(self.path, ROSTER, REPO)

    def reserve(self, j, **changes):
        raw, opts = j
        args = dict(opts, pool="fixture-pool", budget_limit=10, capacity_limit=2, now=10, expires_at=20)
        args.update(changes)
        return self.store.reserve_continuity(raw, JOURNAL, **args)

    def arm(self, j, **changes):
        raw, opts = j
        args = dict(opts, now=11, authorized=True)
        args.update(changes)
        return self.store.arm_continuity(raw, JOURNAL, **args)

    def release(self, j, reason, **changes):
        raw, opts = j
        args = dict(trusted_source=COORD, lease_id=opts["lease_id"], reason=reason, now=21)
        args.update(changes)
        return self.store.release_continuity(raw["operation_id"], **args)

    def state(self, j, now=12):
        return self.store.continuity_state(j[0]["operation_id"], now=now)

    def outcome(self, j, status):
        # Synthetic independent-host observation fixture, never a live attestation.
        intent = validate_intent(j[0], JOURNAL)
        receipt = dict(intent_sha256=intent.sha256, operation_id=intent.operation_id,
            source=intent.host_id, outcome=status, evidence_sha256=digest(status))
        return self.store.record_delivery_receipt(intent, receipt, trusted_source=intent.host_id,
            observed_binding=intent.binding, observed_context=intent.context_binding)

    def rejects(self, code, fn, *args, **kwargs):
        with self.assertRaises(InvalidEvent) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(str(ctx.exception), code)

    def test_exact_concurrent_reserve_and_duplicate(self):
        j = job(1)
        with ThreadPoolExecutor(max_workers=4) as pool:
            wins = list(pool.map(lambda _: self.reserve(j), range(8)))
        self.assertEqual(wins.count(True), 1)
        self.assertEqual(wins.count(False), 7)
        self.reopen()
        self.assertFalse(self.reserve(j))
        self.assertEqual(self.state(j)["state"], "reserved")

    def test_overlapping_paths_have_one_winner_and_no_partial_claim(self):
        jobs = [job(1, path="src/Part"), job(2, path="SRC/part/item")]
        def attempt(j):
            try:
                self.assertTrue(self.reserve(j))
                return "ok"
            except InvalidEvent as exc:
                return str(exc)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt, jobs))
        self.assertCountEqual(results, ["ok", "continuity_path_conflict"])
        denied = jobs[results.index("continuity_path_conflict")]
        self.assertIsNone(self.state(denied))
        self.assertIsNone(self.store.delivery_state(denied[0]["operation_id"]))

    def test_shared_budget(self):
        j, k = job(1), job(2)
        self.assertTrue(self.reserve(j, budget_limit=5))
        self.rejects("continuity_budget_exceeded", self.reserve, k, budget_limit=5)
        self.assertIsNone(self.state(k))

    def test_shared_capacity(self):
        j, k = job(1), job(2)
        self.assertTrue(self.reserve(j, capacity_limit=1))
        self.rejects("continuity_capacity_exceeded", self.reserve, k, capacity_limit=1)
        self.assertIsNone(self.state(k))

    def test_exact_intent_and_rechecked_authorization(self):
        j = job(1)
        self.reserve(j)
        self.rejects("continuity_not_authorized", self.arm, j, authorized=False)
        self.rejects("continuity_lease_mismatch", self.arm, j, lease_id=digest("different-lease"))
        with self.assertRaises(ValueError):
            self.arm(j, authority_revision=digest("rotated"))
        bad = deepcopy(j)
        bad[0]["account_revision"] = "a2"
        with self.assertRaises(ValueError):
            self.reserve(bad)
        with self.assertRaises(ValueError):
            self.arm(j, payload_bytes=b"different")
        self.assertEqual(self.state(j)["state"], "reserved")
        self.assertTrue(self.release(j, "revoked", now=13))

    def test_unknown_survives_restart_and_holds_path(self):
        j = job(1, path="src/lib")
        self.reserve(j)
        self.assertTrue(self.arm(j))
        self.reopen()
        projection = self.state(j, now=99)
        self.assertEqual((projection["state"], projection["reason"]), ("unknown", "armed_outcome_unknown"))
        self.assertIs(projection["retry_allowed"], False)
        with self.assertRaises(ValueError):
            self.arm(j, now=99)
        for reason in ("expired", "cancelled", "revoked", "definitive_non_execution"):
            with self.subTest(reason=reason), self.assertRaises(ValueError):
                self.release(j, reason, now=99)
        self.rejects("continuity_path_conflict", self.reserve, job(2, path="SRC/LIB/item"), now=99, expires_at=110)
        self.assertTrue(self.reserve(job(3), now=99, expires_at=110))

    def test_expired_unarmed_requires_explicit_coordinator_release(self):
        j = job(1)
        self.reserve(j)
        self.assertEqual(self.state(j, now=20)["reason"], "lease_expired_unarmed")
        self.rejects("continuity_lease_expired", self.arm, j, now=20)
        with self.assertRaises(ValueError):
            self.release(j, "expired", trusted_source="w1")
        self.assertTrue(self.release(j, "expired"))
        self.assertEqual(self.state(j, now=22)["state"], "released")
        fresh = deepcopy(j)
        fresh[1]["lease_id"] = digest("new-lease")
        self.assertTrue(self.reserve(fresh, now=23, expires_at=40))
        with self.assertRaises(ValueError):
            self.arm(j, now=24)
        self.assertTrue(self.arm(fresh, now=24))

    def test_cancel_before_arm_releases_local_resources_only(self):
        j, k = job(1, path="docs"), job(2, path="Docs/new")
        self.reserve(j)
        self.assertTrue(self.release(j, "cancelled", now=12))
        self.assertEqual(self.state(j)["reason"], "cancelled")
        self.assertTrue(self.reserve(k, now=13, expires_at=30))
        with self.assertRaises(ValueError):
            self.arm(j, now=14)

    def test_definitive_nonexecution_needs_strict_receipt(self):
        j = job(1)
        self.reserve(j)
        self.arm(j)
        intent = validate_intent(j[0], JOURNAL)
        receipt = dict(intent_sha256=intent.sha256, operation_id=intent.operation_id,
            source=intent.host_id, outcome="definitive_non_execution", evidence_sha256=digest("observation"))
        with self.assertRaises(ValueError):
            self.store.record_delivery_receipt(intent, receipt, trusted_source="w2",
                observed_binding=intent.binding, observed_context=intent.context_binding)
        self.assertTrue(self.store.record_delivery_receipt(intent, receipt, trusted_source=intent.host_id,
            observed_binding=intent.binding, observed_context=intent.context_binding))
        self.assertTrue(self.release(j, "definitive_non_execution"))
        with self.assertRaises(ValueError):
            self.arm(j, now=22)
        self.assertEqual(self.state(j, now=22)["state"], "released")

    def test_preexisting_legacy_claim_is_not_proof_of_nonexecution(self):
        j = job(1)
        self.assertTrue(self.store.claim_delivery(j[0], JOURNAL, trusted_source=COORD))
        with self.assertRaises(ValueError):
            self.reserve(j)
        self.assertIsNone(self.state(j))
        self.assertEqual(self.store.delivery_state(j[0]["operation_id"]), "claimed")

    def test_cancel_racing_arm_has_one_terminal_interpretation(self):
        j = job(1)
        self.reserve(j)
        def run(action):
            try:
                if action == "arm":
                    self.arm(j, now=12)
                else:
                    self.release(j, "cancelled", now=12)
                return action
            except InvalidEvent:
                return "denied"
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(run, ("arm", "cancel")))
        state = self.state(j)
        self.assertEqual(outcomes.count("denied"), 1)
        self.assertEqual(state["state"], "unknown" if "arm" in outcomes else "released")
        self.assertIs(state["retry_allowed"], False)

    def test_observed_delivery_is_not_completion_and_holds_resources(self):
        j = job(1, path="src/Lib")
        self.reserve(j, capacity_limit=1)
        self.arm(j)
        self.assertTrue(self.outcome(j, "observed"))
        self.reopen()
        projection = self.state(j, now=99)
        self.assertEqual((projection["state"], projection["reason"]), ("observed", "strict_observation"))
        self.assertIs(projection["holds_resources"], True)
        self.assertIs(projection["retry_allowed"], False)
        self.assertIs(projection["attempt_consumed"], True)
        self.assertEqual(self.store.delivery_state(j[0]["operation_id"]), "observed")
        for reason in ("cancelled", "revoked", "expired", "definitive_non_execution"):
            with self.subTest(reason=reason):
                self.rejects("continuity_hold_unknown", self.release, j, reason, now=99)
        for code, k in (
            ("continuity_path_conflict", job(2, path="SRC/lib/item")),
            ("continuity_principal_busy", job(3, slot=1)),
            ("continuity_capacity_exceeded", job(2)),
        ):
            with self.subTest(code=code):
                self.rejects(code, self.reserve, k, capacity_limit=1, now=99, expires_at=110)
                self.assertIsNone(self.state(k, now=99))
                self.assertIsNone(self.store.delivery_state(k[0]["operation_id"]))
        with self.assertRaises(ValueError):
            self.arm(j, now=99)
        self.assertIs(self.state(j, now=99)["holds_resources"], True)

    def test_transport_delivery_ack_keeps_outcome_unknown(self):
        j = job(1)
        self.reserve(j)
        self.arm(j)
        self.assertTrue(self.outcome(j, "delivered"))
        self.assertFalse(self.outcome(j, "delivered"))
        self.reopen()
        projection = self.state(j, now=99)
        self.assertEqual((projection["state"], projection["reason"]), ("unknown", "armed_outcome_unknown"))
        self.assertEqual(self.store.delivery_state(j[0]["operation_id"]), "unknown")
        self.assertIs(projection["holds_resources"], True)
        self.assertIs(projection["retry_allowed"], False)
        self.rejects("continuity_hold_unknown", self.release, j, "cancelled", now=99)
        self.rejects("continuity_path_conflict", self.reserve, job(2, path="ssfx/unit1/item"),
            now=99, expires_at=110)
        self.assertTrue(self.outcome(j, "observed"))
        self.assertIs(self.state(j, now=99)["holds_resources"], True)

    def test_continuity_first_blocks_legacy_receipts_until_arm(self):
        j = job(1)
        self.reserve(j)
        self.assertFalse(self.store.claim_delivery(j[0], JOURNAL, trusted_source=COORD))
        for status in ("delivered", "observed", "unknown", "definitive_non_execution"):
            with self.subTest(status=status):
                self.rejects("continuity_not_armed", self.outcome, j, status)
                self.assertEqual(self.store.delivery_state(j[0]["operation_id"]), "claimed")
                self.assertEqual(self.state(j)["state"], "reserved")
        self.assertTrue(self.arm(j))
        self.assertTrue(self.outcome(j, "delivered"))
        self.assertEqual(self.state(j)["state"], "unknown")

    def test_definitive_nonexecution_releases_holds_not_charged_budget(self):
        j = job(1)
        self.reserve(j, budget_limit=5, capacity_limit=1)
        self.arm(j)
        self.assertTrue(self.outcome(j, "definitive_non_execution"))
        self.assertTrue(self.state(j)["holds_resources"])
        self.assertTrue(self.release(j, "definitive_non_execution"))
        self.assertIs(self.state(j, now=22)["holds_resources"], False)
        self.reopen()
        # Same path and a full capacity slot are local resources released;
        # spent budget cannot be refunded by a delivery-level receipt.
        k = job(2, path="SSFX/unit1")
        self.rejects("continuity_budget_exceeded", self.reserve, k, budget_limit=5,
            capacity_limit=1, now=22, expires_at=40)
        self.assertIsNone(self.state(k, now=22))
        self.assertTrue(self.reserve(job(2, path="SSFX/unit1", budget=2), budget_limit=5,
            capacity_limit=1, now=22, expires_at=40))

    def test_expiry_projection_is_pure_but_checkpoint_fences_clock(self):
        j = job(1)
        self.reserve(j)
        expired = self.state(j, now=20)
        self.assertEqual(expired["reason"], "lease_expired_unarmed")
        self.assertEqual(expired["checkpoint_at"], 10)
        before = self.state(j, now=19)
        self.assertEqual(before["reason"], "lease_active")
        self.assertEqual(before["checkpoint_at"], 10)

        def checkpoint(now, **changes):
            kwargs = dict(trusted_source=COORD, lease_id=j[1]["lease_id"], now=now)
            kwargs.update(changes)
            return self.store.checkpoint_continuity(j[0]["operation_id"], **kwargs)

        with self.assertRaises(ValueError):
            checkpoint(20, trusted_source="w1")
        with self.assertRaises(ValueError):
            checkpoint(20, lease_id=digest("wrong-lease"))
        self.assertEqual(self.state(j, now=19)["checkpoint_at"], 10)
        self.assertTrue(checkpoint(20))
        self.assertFalse(checkpoint(20))
        self.reopen()
        expired = self.state(j, now=20)
        self.assertEqual(expired["checkpoint_at"], 20)
        self.assertEqual(expired["reason"], "lease_expired_unarmed")
        self.assertIs(expired["attempt_consumed"], False)
        self.assertIs(expired["holds_resources"], True)
        self.rejects("continuity_clock_rollback", checkpoint, 19)
        self.rejects("continuity_clock_rollback", self.arm, j, now=19)
        self.rejects("continuity_lease_expired", self.arm, j, now=20)
        self.assertTrue(self.release(j, "expired", now=20))

    def test_one_shot_arm_is_atomic(self):
        j = job(1)
        self.reserve(j)
        def arm(_):
            try:
                self.arm(j)
                return "armed"
            except InvalidEvent as exc:
                return str(exc)
        with ThreadPoolExecutor(max_workers=4) as pool:
            outcomes = list(pool.map(arm, range(4)))
        self.assertEqual(outcomes.count("armed"), 1)
        self.assertEqual(self.state(j)["state"], "unknown")


if __name__ == "__main__":
    unittest.main()
