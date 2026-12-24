"""Contract tests for the structural quality harness (no external attestation)."""
import copy
import unittest

from ssfx.quality_harness import assess_plan, assess_release, plan_digest


BASE = "a" * 40
SOURCE = "b" * 40
ARTIFACT = "c" * 64
TARGET = "Android API 35 arm64 test device"


def make_plan(kind="game"):
    extras = {
        "game": ["install", "visual", "performance"], "app": ["install", "visual"],
        "site": ["visual", "performance"], "cli": [], "orchestration": ["protocol"],
    }
    kinds = ["build", "functional", "recovery", "security"] + extras[kind]
    criteria = [{"id": name, "kind": name, "expected": f"{name} succeeds"} for name in kinds]
    return {
        "schema": 1, "id": "test-project", "revision": 1, "baseline": BASE,
        "kind": kind, "target": TARGET, "goal": "Deliver an installable product",
        "non_goals": ["No production deployment"], "constraints": ["Offline test"],
        "assumptions": [{"text": "Test device available", "blocking": False}],
        "alternatives": ["Reuse existing engine", "Replace existing engine"],
        "decision": "Reuse existing engine", "coordinator": "D1", "reviewer": "QA1",
        "budget": 10, "criteria": criteria,
        "tasks": [
            {"id": "T1", "owner": "D2", "depends_on": [], "paths": ["src/core.py"],
             "criteria": ["build", "functional"], "budget": 4},
            {"id": "T2", "owner": "D3", "depends_on": ["T1"], "paths": ["tests/check.py"],
             "criteria": [item["id"] for item in criteria[2:]], "budget": 5},
        ],
    }


def make_review(plan):
    return {"plan_digest": plan_digest(plan), "reviewer": "QA1", "result": "PASS",
            "ref": "review-001", "findings": []}


def make_release(plan, review):
    common = {"source_sha": SOURCE, "artifact_sha256": ARTIFACT, "target": plan["target"],
              "mode": "REAL", "status": "PASS", "observer": "QA2", "at_utc": "2026-12-24T11:00:00Z"}
    return {
        "plan_digest": plan_digest(plan), "source_sha": SOURCE, "artifact_sha256": ARTIFACT,
        "target": plan["target"], "artifact_name": "release.apk", "artifact_bytes": 200_000_000,
        "build_id": "build-1", "toolchain": "Godot 4.7.2", "producer": "D2", "verifier": "QA2",
        "review_ref": review["ref"], "critical_change": False, "prototype_ref": "prototype-1",
        "defects": [],
        "evidence": [
            dict(common, criterion_id=c["id"], run_id=f"evidence-{idx}", expected=c["expected"],
                 actual=c["expected"], ref=f"proof-{idx}") for idx, c in enumerate(plan["criteria"])
        ],
        "flows": [
            dict(common, run_id="flow-1", scenario="Fresh install and complete goal", ref="flow-proof-1"),
            dict(common, run_id="flow-2", scenario="Resume saved game and complete goal", ref="flow-proof-2"),
        ],
    }


class QualityHarnessTests(unittest.TestCase):
    def setUp(self):
        self.plan = make_plan()
        self.review = make_review(self.plan)
        self.release = make_release(self.plan, self.review)

    def plan_verdict(self, expected, review=None):
        value = assess_plan(self.plan, self.review if review is None else review)
        self.assertEqual(value["verdict"], expected, value)
        self.assertIsInstance(value["issues"], list)
        if expected != "READY":
            self.assertTrue(value["issues"], value)

    def release_verdict(self, expected):
        value = assess_release(self.plan, self.review, self.release)
        self.assertEqual(value["verdict"], expected, value)
        self.assertIsInstance(value["issues"], list)
        if expected != "PASS":
            self.assertTrue(value["issues"], value)

    def test_digest_is_stable_and_bound_to_plan(self):
        self.assertRegex(plan_digest(self.plan), r"^[0-9a-f]{64}$")
        self.assertEqual(plan_digest(self.plan), plan_digest(dict(reversed(list(self.plan.items())))))
        edited = copy.deepcopy(self.plan)
        edited["revision"] += 1
        self.assertNotEqual(plan_digest(self.plan), plan_digest(edited))

    def test_valid_plan_ready_and_release_pass(self):
        self.plan_verdict("READY")
        self.release_verdict("PASS")

    def test_all_deliverable_kinds_have_valid_minimum_contract(self):
        for kind in ("game", "app", "site", "cli", "orchestration"):
            with self.subTest(kind=kind):
                plan = make_plan(kind)
                review = make_review(plan)
                self.assertEqual(assess_plan(plan, review)["verdict"], "READY")
                self.assertEqual(assess_release(plan, review, make_release(plan, review))["verdict"], "PASS")

    def test_fixture_graphics_never_certifies_real_visual_criterion(self):
        next(e for e in self.release["evidence"] if e["criterion_id"] == "visual")["mode"] = "FIXTURE"
        self.release_verdict("PARTIAL")

    def test_duplicate_flow_scenarios_never_satisfy_two_passes(self):
        self.release["flows"][1]["scenario"] = self.release["flows"][0]["scenario"]
        self.release_verdict("PARTIAL")

    def test_duplicate_flow_run_ids_never_satisfy_two_passes(self):
        self.release["flows"][1]["run_id"] = self.release["flows"][0]["run_id"]
        self.release_verdict("PARTIAL")

    def test_duplicate_flow_refs_never_satisfy_two_passes(self):
        self.release["flows"][1]["ref"] = self.release["flows"][0]["ref"]
        self.release_verdict("PARTIAL")

    def test_wrong_hash_or_target_is_not_exact_real_evidence(self):
        for field, wrong in (("source_sha", "d" * 40), ("artifact_sha256", "d" * 64), ("target", "Other device")):
            with self.subTest(field=field):
                self.release = make_release(self.plan, self.review)
                self.release["evidence"][0][field] = wrong
                self.release_verdict("PARTIAL")

    def test_third_independent_real_pass_required_after_critical_change(self):
        self.release["critical_change"] = True
        self.release_verdict("PARTIAL")
        third = dict(self.release["flows"][0], run_id="flow-3", ref="flow-proof-3",
                     scenario="Recover after interruption and complete goal")
        self.release["flows"].append(third)
        self.release_verdict("PASS")

    def test_open_p1_failure_overrides_missing_evidence(self):
        self.release["evidence"].pop()
        self.release["defects"] = [{"severity": "P1", "text": "Data loss on resume", "open": True}]
        self.release_verdict("FAIL")

    def test_exact_real_failed_criterion_overrides_other_missing_evidence(self):
        self.release["evidence"][0]["status"] = "FAIL"
        self.release["evidence"][0]["actual"] = "Build failed"
        self.release["evidence"].pop()
        self.release_verdict("FAIL")

    def test_stale_failed_criterion_not_misclassified_as_current_failure(self):
        self.release["evidence"][0]["status"] = "FAIL"
        self.release["evidence"][0]["source_sha"] = "d" * 40
        self.release_verdict("PARTIAL")

    def test_cycle_blocks_plan(self):
        self.plan["tasks"][0]["depends_on"] = ["T2"]
        self.plan_verdict("BLOCKED", make_review(self.plan))

    def test_missing_dependency_blocks_plan(self):
        self.plan["tasks"][1]["depends_on"] = ["missing"]
        self.plan_verdict("BLOCKED", make_review(self.plan))

    def test_cross_owner_normalized_paths_collision_blocks_plan(self):
        self.plan["tasks"][1]["paths"] = ["SRC\\core.py"]
        self.plan_verdict("BLOCKED", make_review(self.plan))

    def test_cross_owner_path_prefix_overlap_blocks_plan(self):
        self.plan["tasks"][0]["paths"] = ["src"]
        self.plan["tasks"][1]["paths"] = ["src/core.py"]
        self.plan_verdict("BLOCKED", make_review(self.plan))

    def test_stale_review_blocks_plan_and_prevents_release_pass(self):
        self.plan["revision"] += 1
        self.plan_verdict("BLOCKED")
        self.assertNotEqual(assess_release(self.plan, self.review, self.release)["verdict"], "PASS")

    def test_self_review_by_task_owner_blocks_plan(self):
        self.plan["reviewer"] = "D2"
        revised = make_review(self.plan)
        revised["reviewer"] = "D2"
        self.plan_verdict("BLOCKED", revised)

    def test_p1_review_finding_blocks_even_if_result_pass(self):
        self.review["findings"].append({"severity": "P1", "text": "No recovery evidence"})
        self.plan_verdict("BLOCKED")

    def test_bool_is_not_valid_plan_integer(self):
        for field in ("schema", "revision", "budget"):
            with self.subTest(field=field):
                self.plan = make_plan()
                self.plan[field] = True
                self.plan_verdict("BLOCKED", make_review(self.plan))

    def test_invalid_budget_values_or_sum_block_plan(self):
        self.plan["budget"] = 8
        self.plan_verdict("BLOCKED", make_review(self.plan))
        self.plan = make_plan()
        self.plan["tasks"][0]["budget"] = True
        self.plan_verdict("BLOCKED", make_review(self.plan))
        self.plan = make_plan()
        self.plan["tasks"][0]["budget"] = 0
        self.plan_verdict("BLOCKED", make_review(self.plan))

    def test_uncovered_criterion_blocks_plan(self):
        self.plan["tasks"][0]["criteria"].remove("functional")
        self.plan_verdict("BLOCKED", make_review(self.plan))

    def test_missing_required_kind_blocks_plan(self):
        self.plan["criteria"] = [c for c in self.plan["criteria"] if c["kind"] != "visual"]
        self.plan["tasks"][1]["criteria"].remove("visual")
        self.plan_verdict("BLOCKED", make_review(self.plan))

    def test_release_verifier_must_be_independent_of_task_owner(self):
        self.release["verifier"] = "D3"
        self.release_verdict("PARTIAL")

    def test_unsupported_evidence_modes_and_waiver_do_not_pass(self):
        for mode, status in (("SIMULATED", "PASS"), ("REAL", "WAIVED")):
            with self.subTest(mode=mode, status=status):
                self.release = make_release(self.plan, self.review)
                self.release["evidence"][0].update(mode=mode, status=status)
                self.release_verdict("PARTIAL")

    def test_missing_visual_prototype_ref_prevents_pass(self):
        self.release["prototype_ref"] = ""
        self.release_verdict("PARTIAL")

    def test_invalid_release_boolean_and_size_prevent_pass(self):
        self.release["critical_change"] = 1
        self.release_verdict("PARTIAL")
        self.release = make_release(self.plan, self.review)
        self.release["artifact_bytes"] = True
        self.release_verdict("PARTIAL")


if __name__ == "__main__":
    unittest.main()
