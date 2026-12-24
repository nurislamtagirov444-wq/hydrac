"""Contract tests for pure SSFX cloud task profile selection."""

import unittest

from ssfx.cloud_task_profile import select_profile


MODEL = "gpt-6.3-astra"
SUCCESS = "exact_supported_profile"


class StringSubclass(str):
    pass


class ListSubclass(list):
    pass


class CoercionTrap:
    """Fail if the selector tries to coerce or compare this object."""

    def unexpected(self, *args):
        raise AssertionError("Unexpected coercion or comparison")

    __bool__ = unexpected
    __eq__ = unexpected
    __ne__ = unexpected
    __hash__ = unexpected
    __iter__ = unexpected
    __len__ = unexpected


class CloudTaskProfileTests(unittest.TestCase):
    def choose(self, task_complexity="routine", **overrides):
        options = {
            "catalog_model": MODEL,
            "catalog_efforts": ["high", "xhigh"],
            "owner_authorized": True,
            "supports_send": True,
            "prior_outcome": "none",
        }
        options.update(overrides)
        return select_profile(task_complexity, **options)

    def assertDecision(self, reason, effort=None, **options):
        result = self.choose(**options)
        planned = effort is not None
        expected = {
            "status": "planned" if planned else "blocked",
            "reason": reason,
            "model": MODEL if planned else None,
            "effort": effort,
            "dispatch": False,
            "authority_granted": False,
            "runtime_attested": False,
            "actual_tokens": None,
        }
        self.assertIs(type(result), dict)
        self.assertEqual(result, expected)
        for key in ("dispatch", "authority_granted", "runtime_attested"):
            self.assertIs(result[key], False)
        self.assertIsNone(result["actual_tokens"])

    def test_routine_defaults_to_high(self):
        self.assertDecision(SUCCESS, "high")

    def test_complex_defaults_to_xhigh(self):
        self.assertDecision(SUCCESS, "xhigh", task_complexity="complex")

    def test_settled_prior_outcome_permits_planning(self):
        self.assertDecision(SUCCESS, "high", prior_outcome="settled")

    def test_explicit_none_uses_default(self):
        self.assertDecision(
            SUCCESS, "xhigh", task_complexity="complex", requested_effort=None
        )

    def test_explicit_choices_are_preserved(self):
        for complexity in ("routine", "complex"):
            for effort in ("high", "xhigh"):
                with self.subTest(complexity=complexity, effort=effort):
                    self.assertDecision(
                        SUCCESS,
                        effort,
                        task_complexity=complexity,
                        requested_effort=effort,
                        catalog_efforts=[effort],
                    )

    def test_full_valid_catalog_is_accepted(self):
        self.assertDecision(
            SUCCESS,
            "high",
            catalog_efforts=["xhigh", "medium", "low", "minimal", "none", "high",
                             "max", "ultra", "persistent"],
        )

    def test_observed_astra63_catalog_keeps_high_and_xhigh(self):
        catalog = ["low", "medium", "high", "xhigh", "max", "ultra", "persistent"]
        self.assertDecision(SUCCESS, "high", catalog_efforts=catalog)
        self.assertDecision(SUCCESS, "xhigh", task_complexity="complex",
                            catalog_efforts=catalog)

    def test_missing_default_effort_never_substitutes(self):
        for complexity, available in (
            ("routine", ["xhigh"]),
            ("complex", ["high"]),
        ):
            with self.subTest(complexity=complexity):
                self.assertDecision(
                    "effort_unavailable",
                    task_complexity=complexity,
                    catalog_efforts=available,
                )

    def test_missing_explicit_effort_never_substitutes(self):
        for requested, available in (("xhigh", ["high"]), ("high", ["xhigh"])):
            with self.subTest(requested=requested):
                self.assertDecision(
                    "effort_unavailable",
                    requested_effort=requested,
                    catalog_efforts=available,
                )

    def test_empty_or_insufficient_catalog_blocks(self):
        for catalog in ([], ["low"], ["minimal", "medium"]):
            with self.subTest(catalog=catalog):
                self.assertDecision("effort_unavailable", catalog_efforts=catalog)

    def test_invalid_complexity_blocks_even_with_explicit_effort(self):
        for value in (
            None, True, 1, "", "Routine", "complex ", "unknown",
            StringSubclass("routine"), [], CoercionTrap(),
        ):
            with self.subTest(value=value):
                self.assertDecision(
                    "invalid_task_complexity",
                    task_complexity=value,
                    requested_effort="high",
                )

    def test_invalid_explicit_effort_blocks(self):
        for value in (
            "none", "minimal", "low", "medium", "ultra", "HIGH", "xhigh ",
            "", False, 0, 1, [], StringSubclass("high"), CoercionTrap(),
        ):
            with self.subTest(value=value):
                self.assertDecision("invalid_requested_effort", requested_effort=value)

    def test_unknown_or_malformed_prior_outcome_holds(self):
        for value in (
            "unknown", "pending", "failed", "NONE", "Settled", "settled ",
            "", None, False, 0, [], StringSubclass("none"), CoercionTrap(),
        ):
            with self.subTest(value=value):
                self.assertDecision("prior_outcome_hold", prior_outcome=value)

    def test_owner_authorization_requires_literal_true(self):
        for value in (False, None, 0, 1, 1.0, "true", [True], CoercionTrap()):
            with self.subTest(value=value):
                self.assertDecision(
                    "owner_authorization_required", owner_authorized=value
                )

    def test_send_support_requires_literal_true(self):
        for value in (False, None, 0, 1, 1.0, "true", [True], CoercionTrap()):
            with self.subTest(value=value):
                self.assertDecision("send_unsupported", supports_send=value)

    def test_required_runtime_attestation_blocks(self):
        self.assertDecision(
            "runtime_attestation_unavailable", require_runtime_attestation=True
        )

    def test_literal_false_attestation_flag_permits_planning(self):
        self.assertDecision(SUCCESS, "high", require_runtime_attestation=False)

    def test_malformed_attestation_flag_blocks(self):
        for value in (None, 0, 1, 0.0, "", "false", [], CoercionTrap()):
            with self.subTest(value=value):
                self.assertDecision(
                    "invalid_attestation_flag", require_runtime_attestation=value
                )

    def test_catalog_model_requires_exact_builtin_string(self):
        for value in (
            None, True, 1, "", "gpt-6.3", MODEL.upper(), MODEL + " ",
            StringSubclass(MODEL), [], CoercionTrap(),
        ):
            with self.subTest(value=value):
                self.assertDecision("catalog_model_mismatch", catalog_model=value)

    def test_catalog_requires_builtin_list(self):
        for value in (
            None, True, 1, "high", ("high",), {"high"}, {"high": True},
            iter(["high"]), ListSubclass(["high"]), CoercionTrap(),
        ):
            with self.subTest(value=value):
                self.assertDecision("invalid_catalog_efforts", catalog_efforts=value)

    def test_invalid_catalog_entry_blocks_even_after_exact_match(self):
        for value in (
            None, True, 1, "", "HIGH", "high ", "unsupported-label", "unknown",
            [], {}, StringSubclass("xhigh"), CoercionTrap(),
        ):
            with self.subTest(value=value):
                self.assertDecision(
                    "invalid_catalog_efforts", catalog_efforts=["high", value]
                )

    def test_duplicate_catalog_entries_block(self):
        for catalog in (["high", "high"], ["low", "high", "low"]):
            with self.subTest(catalog=catalog):
                self.assertDecision("invalid_catalog_efforts", catalog_efforts=catalog)

    def test_oversized_catalog_blocks(self):
        self.assertDecision(
            "invalid_catalog_efforts", catalog_efforts=["high"] * 10000
        )

    def test_failure_precedence_is_deterministic(self):
        failures = (
            ("prior_outcome", "unknown", "prior_outcome_hold"),
            ("owner_authorized", False, "owner_authorization_required"),
            ("supports_send", False, "send_unsupported"),
            ("require_runtime_attestation", True, "runtime_attestation_unavailable"),
            ("task_complexity", "invalid", "invalid_task_complexity"),
            ("requested_effort", "low", "invalid_requested_effort"),
            ("catalog_model", "other", "catalog_model_mismatch"),
            ("catalog_efforts", ["low", "low"], "invalid_catalog_efforts"),
        )
        options = {}
        for field, value, reason in reversed(failures):
            options[field] = value
            with self.subTest(first_failure=field):
                self.assertDecision(reason, **options)

    def test_malformed_attestation_precedes_profile_validation(self):
        self.assertDecision(
            "invalid_attestation_flag",
            require_runtime_attestation=0,
            task_complexity="invalid",
            catalog_model=None,
        )

    def test_inputs_are_unchanged_and_results_are_independent(self):
        for catalog in (["xhigh", "low", "high"], ["high", "high"]):
            with self.subTest(catalog=catalog):
                original = catalog.copy()
                first = self.choose(catalog_efforts=catalog)
                second = self.choose(catalog_efforts=catalog)
                self.assertEqual(catalog, original)
                self.assertEqual(first, second)
                self.assertIsNot(first, second)
                first.clear()
                self.assertEqual(second, self.choose(catalog_efforts=catalog))
                self.assertEqual(catalog, original)


if __name__ == "__main__":
    unittest.main()
