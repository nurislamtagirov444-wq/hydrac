"""Independent contract tests for the SSFX cloud task profile selector.

Only the exact lowercase prior outcomes "none" and "settled" are accepted.
All inputs are synthetic. These tests exercise profile selection only.
"""

import unittest
from copy import deepcopy

from ssfx.cloud_task_profile import select_profile


MODEL = "gpt-6.3-astra"
OUTPUT_KEYS = {
    "status",
    "reason",
    "model",
    "effort",
    "dispatch",
    "authority_granted",
    "runtime_attested",
    "actual_tokens",
}


class TestCloudTaskProfile(unittest.TestCase):
    def _check(self, expected_effort=None, **overrides):
        """Check the complete result, determinism, and input immutability."""
        inputs = {
            "task_complexity": "routine",
            "catalog_model": MODEL,
            "catalog_efforts": ["high", "xhigh"],
            "owner_authorized": True,
            "supports_send": True,
            "prior_outcome": "none",
        }
        inputs.update(overrides)
        original = deepcopy(inputs)
        previous = None

        for attempt in range(2):
            complexity = inputs["task_complexity"]
            kwargs = {
                key: value
                for key, value in inputs.items()
                if key != "task_complexity"
            }
            result = select_profile(complexity, **kwargs)

            self.assertEqual(inputs, original, "Selector mutated its inputs")
            self.assertIsInstance(result, dict)
            self.assertEqual(set(result), OUTPUT_KEYS)

            self.assertIsInstance(result["reason"], str)
            self.assertTrue(result["reason"].strip())

            self.assertIs(result["dispatch"], False)
            self.assertIs(result["authority_granted"], False)
            self.assertIs(result["runtime_attested"], False)
            self.assertIsNone(result["actual_tokens"])

            if expected_effort is None:
                self.assertEqual(result["status"], "blocked")
                self.assertIsNone(result["model"])
                self.assertIsNone(result["effort"])
            else:
                self.assertEqual(result["status"], "planned")
                self.assertEqual(result["model"], MODEL)
                self.assertEqual(result["effort"], expected_effort)
                self.assertIn(result["effort"], original["catalog_efforts"])

            if attempt:
                self.assertEqual(result, previous, "Result must be deterministic")
            previous = deepcopy(result)

        return previous

    def test_default_efforts(self):
        for complexity, expected in (
            ("routine", "high"),
            ("complex", "xhigh"),
        ):
            for prior in ("none", "settled"):
                with self.subTest(complexity=complexity, prior=prior):
                    self._check(
                        expected,
                        task_complexity=complexity,
                        prior_outcome=prior,
                    )

    def test_explicit_none_uses_default(self):
        for complexity, expected in (
            ("routine", "high"),
            ("complex", "xhigh"),
        ):
            with self.subTest(complexity=complexity):
                self._check(
                    expected,
                    task_complexity=complexity,
                    requested_effort=None,
                    require_runtime_attestation=False,
                )

    def test_explicit_supported_effort_is_preserved(self):
        for complexity in ("routine", "complex"):
            for effort in ("high", "xhigh"):
                with self.subTest(complexity=complexity, effort=effort):
                    self._check(
                        effort,
                        task_complexity=complexity,
                        requested_effort=effort,
                        catalog_efforts=[effort],
                    )

    def test_explicit_effort_overrides_default_when_both_available(self):
        self._check("xhigh", task_complexity="routine", requested_effort="xhigh")
        self._check("high", task_complexity="complex", requested_effort="high")

    def test_unrelated_host_efforts_are_allowed(self):
        for complexity, expected in (
            ("routine", "high"),
            ("complex", "xhigh"),
        ):
            with self.subTest(complexity=complexity):
                self._check(
                    expected,
                    task_complexity=complexity,
                    catalog_efforts=["low", "medium", expected, "ultra"],
                )

    def test_catalog_model_must_match_exactly(self):
        for model in (
            "gpt-6.3",
            "gpt-6.3-astra-preview",
            "GPT-6.3-ASTRA",
            " gpt-6.3-astra",
            "gpt-6.3-astra ",
            "",
            None,
            True,
            63,
            [MODEL],
            {"model": MODEL},
        ):
            with self.subTest(model=model):
                self._check(catalog_model=model)

    def test_missing_default_effort_never_falls_back(self):
        for complexity, alternate in (
            ("routine", "xhigh"),
            ("complex", "high"),
        ):
            with self.subTest(complexity=complexity, alternate=alternate):
                self._check(
                    task_complexity=complexity,
                    catalog_efforts=[alternate],
                )

    def test_missing_explicit_effort_never_falls_back(self):
        for complexity in ("routine", "complex"):
            for requested, alternate in (
                ("high", "xhigh"),
                ("xhigh", "high"),
            ):
                with self.subTest(complexity=complexity, requested=requested):
                    self._check(
                        task_complexity=complexity,
                        requested_effort=requested,
                        catalog_efforts=[alternate],
                    )

    def test_unsupported_explicit_effort_blocks_even_if_catalogued(self):
        for effort in (
            "low",
            "medium",
            "ultra",
            "max",
            "HIGH",
            "XHIGH",
            " high",
            "xhigh ",
            "x-high",
        ):
            for complexity in ("routine", "complex"):
                with self.subTest(complexity=complexity, effort=effort):
                    self._check(
                        task_complexity=complexity,
                        requested_effort=effort,
                        catalog_efforts=["high", "xhigh", effort],
                    )

    def test_malformed_requested_effort_fails_closed(self):
        for effort in (
            "",
            " ",
            False,
            True,
            0,
            1,
            1.5,
            [],
            ["high"],
            {"effort": "high"},
            ("high",),
            b"high",
        ):
            with self.subTest(effort=effort):
                self._check(requested_effort=effort)

    def test_invalid_complexity_fails_closed_even_with_explicit_effort(self):
        for complexity in (
            None,
            "",
            " ",
            "Routine",
            "COMPLEX",
            "routine ",
            " complex",
            "simple",
            "unknown",
            False,
            True,
            0,
            1,
            [],
            ["routine"],
            {"complexity": "routine"},
            b"routine",
        ):
            for effort in (None, "high"):
                with self.subTest(complexity=complexity, effort=effort):
                    self._check(
                        task_complexity=complexity,
                        requested_effort=effort,
                    )

    def test_catalog_efforts_must_be_a_list(self):
        for efforts in (
            None,
            False,
            True,
            0,
            1,
            "high",
            "xhigh",  # high is a substring, not a catalog member
            "high,xhigh",
            b"high",
            ("high", "xhigh"),
            {"high", "xhigh"},
            frozenset({"high", "xhigh"}),
            {"high": True, "xhigh": True},
        ):
            with self.subTest(efforts=efforts):
                self._check(catalog_efforts=efforts)

    def test_empty_or_nonmatching_catalog_blocks(self):
        for efforts in (
            [],
            ["low", "medium"],
            ["HIGH", "XHIGH"],
            [" high", "xhigh "],
            ["high-extra", "xhigh-extra"],
        ):
            for complexity in ("routine", "complex"):
                with self.subTest(efforts=efforts, complexity=complexity):
                    self._check(
                        task_complexity=complexity,
                        catalog_efforts=efforts,
                    )

    def test_malformed_catalog_entry_types_fail_closed(self):
        for entry in (
            None,
            False,
            True,
            0,
            1,
            1.5,
            ["high"],
            {"effort": "high"},
            ("high",),
            b"high",
        ):
            with self.subTest(entry=entry):
                self._check(catalog_efforts=["high", entry, "xhigh"])

    def test_owner_authorization_and_send_support_require_exact_true(self):
        for field in ("owner_authorized", "supports_send"):
            for value in (
                False,
                None,
                0,
                1,
                1.0,
                "",
                "true",
                "True",
                "yes",
                [],
                [True],
                {"allowed": True},
            ):
                with self.subTest(field=field, value=value):
                    self._check(**{field: value})

    def test_unknown_or_malformed_prior_outcome_blocks(self):
        for prior in (
            "UNKNOWN",
            "unknown",
            "NONE",
            "SETTLED",
            "None",
            "Settled",
            "none ",
            " settled",
            "pending",
            "running",
            "failed",
            "",
            " ",
            None,
            False,
            True,
            0,
            1,
            [],
            ["settled"],
            {"status": "settled"},
            b"none",
        ):
            with self.subTest(prior=prior):
                self._check(prior_outcome=prior)

    def test_strict_runtime_attestation_blocks_every_supported_profile(self):
        for complexity in ("routine", "complex"):
            for effort in (None, "high", "xhigh"):
                for prior in ("none", "settled"):
                    with self.subTest(
                        complexity=complexity,
                        effort=effort,
                        prior=prior,
                    ):
                        self._check(
                            task_complexity=complexity,
                            requested_effort=effort,
                            prior_outcome=prior,
                            require_runtime_attestation=True,
                        )

    def test_malformed_attestation_flag_fails_closed(self):
        for value in (
            None,
            0,
            1,
            0.0,
            "",
            "false",
            "true",
            [],
            [False],
            {},
        ):
            with self.subTest(value=value):
                self._check(require_runtime_attestation=value)

    def test_multiple_blockers_remain_deterministic_and_inert(self):
        self._check(
            task_complexity="complex",
            requested_effort="ultra",
            catalog_model="synthetic-other-model",
            catalog_efforts=["high"],
            owner_authorized=False,
            supports_send=False,
            prior_outcome="UNKNOWN",
            require_runtime_attestation=True,
        )


if __name__ == "__main__":
    unittest.main()
