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
    criteria = [
        {"id": name, "kind": name, "expected": f"{name} succeeds",
         "predicate": ({"op": "gte", "value": 30} if name == "performance" else
                       {"op": "reviewed", "value": True} if name == "visual" else
                       {"op": "eq", "value": "ok"})}
        for name in kinds
    ]
    return {
        "schema": 1, "id": "test-project", "revision": 1, "baseline": BASE,
        "kind": kind, "target": TARGET, "goal": "Deliver an installable product",
        "non_goals": ["No production deployment"], "constraints": ["Offline test"],
        "assumptions": [{"text": "Test device available", "blocking": False}],
        "alternatives": ["Reuse existing engine", "Replace existing engine"],
        "decision": "Reuse existing engine", "coordinator": "D1", "reviewer": "QA1",
        "budget": 10, "minimum_real_flows": 2, "artifact_min_bytes": 100_000_000, "criteria": criteria,
        "tasks": [
            {"id": "T1", "owner": "D2", "depends_on": [], "paths": ["src/core.py"],
             "criteria": ["build", "functional"], "budget": 4},
            {"id": "T2", "owner": "D3", "depends_on": ["T1"], "paths": ["tests/check.py"],
             "criteria": [item["id"] for item in criteria[2:]], "budget": 5},
        ],
    }


def make_review(plan):
    return {"plan_digest": plan_digest(plan), "reviewer": "QA1", "result": "PASS",
            "ref": "review-001", "findings": [], "at_utc": "2026-12-24T10:00:00Z"}


PROOF_KIND = {
    "build": "build_log", "install": "installation_log", "visual": "render",
    "performance": "metric", "functional": "execution_log", "recovery": "execution_log",
    "security": "security_report", "protocol": "protocol_trace",
}


def make_release(plan, review):
    common = {"plan_digest": plan_digest(plan), "source_sha": SOURCE, "artifact_sha256": ARTIFACT, "target": plan["target"],
              "mode": "REAL", "status": "PASS", "observer": "QA2", "at_utc": "2026-12-24T11:00:00Z"}
    return {
        "plan_digest": plan_digest(plan), "source_sha": SOURCE, "artifact_sha256": ARTIFACT,
        "target": plan["target"], "artifact_name": "release.apk", "artifact_bytes": 200_000_000,
        "build_id": "build-1", "toolchain": "Godot 4.7.2", "producer": "D2", "verifier": "QA2",
        "release_review": {
            "plan_digest": plan_digest(plan), "source_sha": SOURCE, "artifact_sha256": ARTIFACT,
            "verifier": "QA2", "status": "PASS", "ref": "release-review-1",
            "at_utc": "2026-12-24T11:10:00Z", "execution_id": "release-review-exec-1",
        },
        "critical_change": False,
        "prototype": (dict(common, proof_kind="render", ref="prototype-1", execution_id="proto-exec-1", at_utc="2026-12-24T10:30:00Z")
                      if any(c["kind"] == "visual" for c in plan["criteria"]) else None),
        "defects": [],
        "evidence": [
            dict(common, criterion_id=c["id"], run_id=f"evidence-{idx}", expected=c["expected"],
                 actual=c["expected"], ref=f"proof-{idx}", execution_id=f"evidence-exec-{idx}",
                 observed=c["predicate"]["value"], proof_kind=PROOF_KIND[c["kind"]]) for idx, c in enumerate(plan["criteria"])
        ],
        "flows": [
            dict(common, run_id="flow-1", execution_id="flow-exec-1", scenario="Fresh install and complete goal", ref="flow-proof-1"),
            dict(common, run_id="flow-2", execution_id="flow-exec-2", scenario="Resume saved game and complete goal", ref="flow-proof-2"),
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
        third = dict(self.release["flows"][0], run_id="flow-3", execution_id="flow-exec-3", ref="flow-proof-3",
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
        for field in ("schema", "revision", "budget", "artifact_min_bytes", "minimum_real_flows"):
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
        self.release["prototype"] = None
        self.release_verdict("PARTIAL")

    def test_invalid_release_boolean_and_size_prevent_pass(self):
        self.release["critical_change"] = 1
        self.release_verdict("PARTIAL")
        self.release = make_release(self.plan, self.review)
        self.release["artifact_bytes"] = True
        self.release_verdict("PARTIAL")

    def test_numeric_below_threshold_even_labeled_pass_is_fail(self):
        next(e for e in self.release["evidence"] if e["criterion_id"] == "performance")["observed"] = 29
        self.release_verdict("FAIL")

    def test_artifact_below_minimum_is_fail(self):
        self.release["artifact_bytes"] = self.plan["artifact_min_bytes"] - 1
        self.release_verdict("FAIL")

    def test_stale_evidence_plan_digest_is_partial(self):
        self.release["evidence"][0]["plan_digest"] = "e" * 64
        self.release_verdict("PARTIAL")

    def test_stale_failed_plan_digest_is_partial_not_fail(self):
        self.release["evidence"][0].update(plan_digest="e" * 64, status="FAIL")
        self.release_verdict("PARTIAL")

    def test_same_execution_distinct_nominal_flows_are_not_independent(self):
        self.release["flows"][1]["execution_id"] = self.release["flows"][0]["execution_id"]
        self.release_verdict("PARTIAL")

    def test_prototype_concept_fixture_not_valid_visual_proof(self):
        self.release["prototype"]["mode"] = "FIXTURE"
        self.release_verdict("PARTIAL")

    def test_release_review_must_not_reuse_plan_review_ref(self):
        self.release["release_review"]["ref"] = self.review["ref"]
        self.release_verdict("PARTIAL")

    def test_release_review_must_pin_final_artifact(self):
        self.release["release_review"]["artifact_sha256"] = "e" * 64
        self.release_verdict("PARTIAL")

    def test_stale_plan_review_does_not_hide_exact_real_failure(self):
        self.review["plan_digest"] = "e" * 64
        self.release["evidence"][0]["status"] = "FAIL"
        self.release_verdict("FAIL")

    def test_malformed_sibling_does_not_hide_open_p1(self):
        self.release["defects"] = [None, {"severity": "P1", "text": "Data loss", "open": True}]
        self.release_verdict("FAIL")

    def test_malformed_evidence_does_not_hide_known_exact_failure(self):
        self.release["evidence"].insert(0, None)
        self.release["evidence"][1]["status"] = "FAIL"
        self.release_verdict("FAIL")

    def test_producer_can_report_failure_but_cannot_independently_certify_pass(self):
        self.release["evidence"][0]["observer"] = self.release["producer"]
        self.release_verdict("PARTIAL")
        self.release["evidence"][0]["status"] = "FAIL"
        self.release_verdict("FAIL")

    def test_unsafe_git_or_nonrelative_paths_block_plan(self):
        for path in (".git/config", "src/../../outside", "/absolute", "C:\\outside"):
            with self.subTest(path=path):
                self.plan = make_plan()
                self.plan["tasks"][0]["paths"] = [path]
                self.plan_verdict("BLOCKED", make_review(self.plan))

    def test_invalid_assumption_flag_blocks_plan(self):
        self.plan["assumptions"][0]["blocking"] = 0
        self.plan_verdict("BLOCKED", make_review(self.plan))

    def test_plan_three_flows_required_even_if_no_critical_change(self):
        self.plan["minimum_real_flows"] = 3
        self.review = make_review(self.plan)
        self.release = make_release(self.plan, self.review)
        self.release_verdict("PARTIAL")
        self.release["flows"].append(dict(
            self.release["flows"][0], run_id="flow-3", execution_id="flow-exec-3",
            scenario="Recover from interrupted session", ref="flow-proof-3"))
        self.release_verdict("PASS")

    def test_criteria_may_share_run_and_execution_with_distinct_proofs(self):
        for field in ("run_id", "execution_id"):
            self.release["evidence"][1][field] = self.release["evidence"][0][field]
        self.release_verdict("PASS")

    def test_wrong_proof_kind_is_partial(self):
        next(e for e in self.release["evidence"] if e["criterion_id"] == "visual")["proof_kind"] = "build_log"
        self.release_verdict("PARTIAL")

    def test_final_release_review_earlier_than_evidence_is_partial(self):
        self.release["release_review"]["at_utc"] = "2026-12-24T10:45:00Z"
        self.release_verdict("PARTIAL")

    def test_release_review_ref_cannot_reuse_flow_ref(self):
        self.release["release_review"]["ref"] = self.release["flows"][0]["ref"]
        self.release_verdict("PARTIAL")

    def test_release_review_execution_cannot_reuse_flow_or_prototype_execution(self):
        for other in (self.release["flows"][0], self.release["prototype"]):
            with self.subTest(other=other["execution_id"]):
                self.release["release_review"]["execution_id"] = other["execution_id"]
                self.release_verdict("PARTIAL")

    def test_prototype_artifact_ref_cannot_reuse_flow_ref(self):
        self.release["prototype"]["ref"] = self.release["flows"][0]["ref"]
        self.release_verdict("PARTIAL")

    def test_prototype_execution_cannot_reuse_flow_execution(self):
        self.release["prototype"]["execution_id"] = self.release["flows"][0]["execution_id"]
        self.release_verdict("PARTIAL")

    def test_evidence_before_plan_review_is_partial(self):
        self.release["evidence"][0]["at_utc"] = "2026-12-24T09:59:59Z"
        self.release_verdict("PARTIAL")

    def test_prototype_earlier_own_artifact_and_source_with_current_plan_target_is_valid(self):
        self.release["prototype"]["source_sha"] = "f" * 40
        self.release["prototype"]["artifact_sha256"] = "f" * 64
        self.release_verdict("PASS")

    def test_actual_criterion_proof_may_share_flow_execution_with_distinct_ref(self):
        self.release["evidence"][0]["execution_id"] = self.release["flows"][0]["execution_id"]
        self.release["evidence"][0]["run_id"] = self.release["flows"][0]["run_id"]
        self.release_verdict("PASS")

    def test_nonvisual_cli_malformed_prototype_is_partial(self):
        self.plan = make_plan("cli")
        self.review = make_review(self.plan)
        self.release = make_release(self.plan, self.review)
        self.release["prototype"] = {"extra": [0] * 257}
        self.release_verdict("PARTIAL")

    def test_bound_open_p0_outranks_missing_required_flows(self):
        self.release["defects"] = [{"severity": "P0", "text": "Startup crash", "open": True}]
        del self.release["flows"]
        self.release_verdict("FAIL")

    def test_unbound_malformed_envelope_open_p0_is_partial(self):
        for field in ("plan_digest", "source_sha", "artifact_sha256", "target"):
            with self.subTest(field=field):
                self.release = make_release(self.plan, self.review)
                self.release["defects"] = [{"severity": "P0", "text": "Unbound report", "open": True}]
                del self.release["flows"]
                del self.release[field]
                self.release_verdict("PARTIAL")

    def test_nonvisual_cli_null_prototype_remains_pass(self):
        self.plan = make_plan("cli")
        self.review = make_review(self.plan)
        self.release = make_release(self.plan, self.review)
        self.assertIsNone(self.release["prototype"])
        self.release_verdict("PASS")

    def test_unknown_release_field_without_failure_is_partial(self):
        self.release["unknown_extra"] = "unexpected"
        self.release_verdict("PARTIAL")


if __name__ == "__main__":
    unittest.main()
