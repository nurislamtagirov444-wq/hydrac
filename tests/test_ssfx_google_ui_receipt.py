"""Offline tests for the UI-observed receipt contract; no provider invocation."""
from dataclasses import FrozenInstanceError, asdict, replace
import hashlib
import unittest

from ssfx.google_ui_receipt import (
    UIObservationReceipt, validate_ui_preflight, inspect_ui_observation,
)

NONCE = "a" * 32
OTHER_NONCE = "b" * 32
NONCE_DIGEST = hashlib.sha256(NONCE.encode("ascii")).hexdigest()
PAYLOAD_DIGEST = hashlib.sha256(("synthetic prompt " + NONCE).encode("ascii")).hexdigest()


def preflight(**changes):
    values = dict(request_id="synthetic-01", source="studio_ui",
                  requested_model="gemini-4-neon", requested_effort="xhigh",
                  observed_model="gemini-4-neon", observed_effort_label="Extra High",
                  no_api_key_selected=True, expected_nonce_sha256=NONCE_DIGEST,
                  payload_sha256=PAYLOAD_DIGEST, policy="ui_observed",
                  ui_observation_authorized=True)
    values.update(changes)
    return validate_ui_preflight(**values)


class UIObservationTests(unittest.TestCase):
    def test_exact_selection_and_matching_response_are_ui_observation_only(self):
        plan = preflight()
        receipt = inspect_ui_observation(plan, outcome="received",
                                         response_present=True, observed_nonce=NONCE)
        self.assertEqual(receipt.state, "received_ui_observed")
        self.assertEqual(receipt.evidence_kind, "ui_observed")
        self.assertEqual(receipt.config.requested_model, "gemini-4-neon")
        self.assertEqual(receipt.config.requested_effort, "xhigh")
        self.assertEqual(receipt.config.observed_model, "gemini-4-neon")
        self.assertEqual(receipt.config.observed_effort_label, "Extra High")
        self.assertEqual(receipt.config.observed_effort, "xhigh")
        self.assertTrue(receipt.config.no_api_key_selected)
        self.assertTrue(receipt.response_present)
        self.assertTrue(receipt.nonce_match)
        self.assertIsNone(receipt.runtime_model)
        self.assertIsNone(receipt.runtime_effort)
        self.assertFalse(receipt.model_identity_attested)
        self.assertFalse(receipt.applied_effort_verified)
        self.assertFalse(receipt.additional_cost_verified)
        self.assertFalse(receipt.payload_binding_verified)
        self.assertFalse(receipt.verified_live)
        self.assertFalse(receipt.retry_allowed)

    def test_high_selection_is_distinct_from_xhigh(self):
        plan = preflight(requested_effort="high", observed_effort_label="High")
        self.assertEqual(plan.observed_effort, "high")
        for change in (dict(observed_effort_label="High"),
                       dict(observed_effort_label="extra high"),
                       dict(observed_effort_label="XHigh"),
                       dict(observed_model="Gemini Neon"),
                       dict(requested_model="neon"),
                       dict(requested_model="neon", observed_model="neon"),
                       dict(requested_effort="HIGH")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                preflight(**change)

    def test_strict_or_unapproved_lane_cannot_prepare(self):
        for change in (dict(policy="strict_attested"),
                       dict(policy="request_config_verified"),
                       dict(ui_observation_authorized=False),
                       dict(ui_observation_authorized=1),
                       dict(source="api_standard")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                preflight(**change)

    def test_no_api_key_selection_must_be_explicit_boolean(self):
        for value in (False, None, "true", 1, "synthetic-key"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                preflight(no_api_key_selected=value)

    def test_malformed_identifiers_and_digests_cannot_prepare(self):
        for change in (dict(request_id="not an id"), dict(request_id=""),
                       dict(payload_sha256="0" * 63),
                       dict(expected_nonce_sha256="g" * 64),
                       dict(expected_nonce_sha256=True)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                preflight(**change)

    def test_response_and_nonce_absence_or_mismatch_remain_unknown(self):
        cases = ((False, NONCE, "response_missing"),
                 (True, OTHER_NONCE, "nonce_mismatch"),
                 (True, None, "nonce_mismatch"),
                 (True, NONCE.upper(), "nonce_mismatch"),
                 (True, 123, "nonce_mismatch"),
                 (True, b"a" * 32, "nonce_mismatch"),
                 (True, "a" * 31, "nonce_mismatch"),
                 (True, "a" * 33, "nonce_mismatch"),
                 ("true", NONCE, "invalid_response_observation"))
        for present, nonce, reason in cases:
            with self.subTest(reason=reason, nonce=nonce):
                receipt = inspect_ui_observation(preflight(), outcome="received",
                                                 response_present=present,
                                                 observed_nonce=nonce)
                self.assertEqual(receipt.state, "unknown")
                self.assertEqual(receipt.reason, reason)
                self.assertFalse(receipt.retry_allowed)
                self.assertFalse(receipt.applied_effort_verified)

    def test_timeout_remains_unknown_even_if_observation_looks_complete(self):
        receipt = inspect_ui_observation(preflight(), outcome="unknown",
                                         response_present=True, observed_nonce=NONCE)
        self.assertEqual(receipt.state, "unknown")
        self.assertEqual(receipt.reason, "submission_outcome_unknown")
        self.assertFalse(receipt.retry_allowed)
        self.assertIsNone(receipt.nonce_match)

    def test_invalid_outcomes_are_unknown_not_retryable(self):
        for outcome in ("ok", "timeout", None, True, 1):
            with self.subTest(outcome=outcome):
                receipt = inspect_ui_observation(preflight(), outcome=outcome,
                                                 response_present=True,
                                                 observed_nonce=NONCE)
                self.assertEqual(receipt.state, "unknown")
                self.assertEqual(receipt.reason, "invalid_outcome")
                self.assertIsNone(receipt.nonce_match)
                self.assertFalse(receipt.retry_allowed)

    def test_inconsistent_receipt_state_cannot_be_constructed_or_replaced(self):
        plan = preflight()
        receipt = inspect_ui_observation(plan, outcome="received",
                                         response_present=True, observed_nonce=NONCE)
        for change in (dict(state="unknown"), dict(response_present=False),
                       dict(nonce_match=False), dict(nonce_match=1),
                       dict(reason="nonce_mismatch")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                replace(receipt, **change)
        with self.assertRaises(ValueError):
            UIObservationReceipt(plan, "received_ui_observed",
                                 "ui_response_observed", True, False)
        with self.assertRaises(ValueError):
            UIObservationReceipt(plan, "unknown", "response_missing", True, None)

    def test_digest_binding_and_evidence_flags_are_not_promoted(self):
        other = preflight(expected_nonce_sha256=hashlib.sha256(
            OTHER_NONCE.encode("ascii")).hexdigest())
        self.assertEqual(inspect_ui_observation(other, outcome="received",
                         response_present=True, observed_nonce=NONCE).state, "unknown")
        receipt = inspect_ui_observation(preflight(), outcome="received",
                                         response_present=True, observed_nonce=NONCE)
        serialized = str(asdict(receipt))
        self.assertNotIn(NONCE, serialized)
        self.assertIn(NONCE_DIGEST, serialized)
        self.assertIn(PAYLOAD_DIGEST, serialized)
        with self.assertRaises(FrozenInstanceError):
            receipt.runtime_model = "gemini-4-neon"
        forbidden = dict(runtime_model="gemini-4-neon", runtime_effort="xhigh",
                         model_identity_attested=True, applied_effort_verified=True,
                         additional_cost_verified=True, payload_binding_verified=True,
                         verified_live=True, retry_allowed=True, evidence_kind="provider")
        for key, value in forbidden.items():
            with self.subTest(field=key), self.assertRaises(ValueError):
                replace(receipt, **{key: value})
            with self.subTest(constructor_field=key), self.assertRaises(TypeError):
                UIObservationReceipt(receipt.config, receipt.state, receipt.reason,
                                     receipt.response_present, receipt.nonce_match,
                                     **{key: value})
        with self.assertRaises(ValueError):
            replace(receipt.config, observed_model="unverified_alias")


if __name__ == "__main__":
    unittest.main()
