"""Independent offline contract tests for the distinction between request and execution.

No provider access, account credentials or network. A synthetic upstream response is
deliberately identical for different requested levels.
"""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from agentdesk.gemini_account import API, BILL, GeminiError, GoogleUserBackend, _generation_config
from ssfx.google_queue import GoogleQueue, QueueError
from ssfx.task_protocol import compile_task, validate_receipt


MODEL = "gemini-4-neon"
FREE_MODEL = "gemini-3.1-flash-lite"
PROJECT = "z7-test-project"
META = {"name": "models/" + FREE_MODEL, "supportedGenerationMethods": ["generateContent"]}
BILLING = {"projectId": PROJECT, "name": "projects/" + PROJECT + "/billingInfo",
           "billingEnabled": False}


def fake_reply():
    return {
        "responseId": "fixture-only",
        "modelVersion": FREE_MODEL,
        "usageMetadata": {"thoughtsTokenCount": 57, "totalTokenCount": 99},
        "candidates": [{
            "finishReason": "STOP",
            "content": {"parts": [
                {"thought": True, "text": "synthetic summary", "thoughtSignature": "NOT-EVIDENCE"},
                {"text": "The selected model and XHigh were verified."},
            ]},
        }],
    }


class GoogleTruthTests(unittest.TestCase):
    def generate_fixture(self, level, reply):
        wire = Mock(side_effect=[META, BILLING, reply])
        result = GoogleUserBackend(PROJECT, wire).send(FREE_MODEL, level, "fixture", confirmed=True)
        self.assertEqual([c.args for c in wire.call_args_list], [
            ("GET", API + "/" + FREE_MODEL),
            ("GET", BILL + PROJECT + "/billingInfo"),
            ("POST", API + "/" + FREE_MODEL + ":generateContent"),
        ])
        config = wire.call_args.kwargs["json"]["generationConfig"]["thinkingConfig"]
        self.assertEqual(config["thinkingLevel"], level.upper())
        return result

    def test_indistinguishable_free_fixture_outputs_prove_neither_level(self):
        for level in ("low", "high"):
            with self.subTest(level=level):
                result = self.generate_fixture(level, fake_reply())
                self.assertEqual(result["requested_effort"], level)
                self.assertEqual(result["reported_model_version"], FREE_MODEL)
                self.assertIs(result["effort_attested"], False)
                self.assertNotIn("synthetic summary", result["text"])

    def test_neon_high_xhigh_paid_only_blocks_before_any_request(self):
        for level in ("high", "xhigh"):
            with self.subTest(level=level):
                self.assertEqual(_generation_config(level)["thinkingConfig"]["thinkingLevel"], level.upper())
                wire = Mock()
                with self.assertRaises(GeminiError):
                    GoogleUserBackend(PROJECT, wire).send(MODEL, level, "fixture", confirmed=True)
                wire.assert_not_called()

    def test_missing_model_version_is_not_filled_from_request_or_prose(self):
        reply = fake_reply()
        del reply["modelVersion"]
        try:
            result = self.generate_fixture("high", reply)
        except GeminiError:
            return  # Rejecting an incomplete upstream answer is equally safe.
        self.assertIsNone(result["reported_model_version"])
        self.assertIs(result["effort_attested"], False)

    def test_disagreeing_version_never_promoted_to_requested_version(self):
        reply = {**fake_reply(), "modelVersion": "another-reported-version"}
        try:
            result = self.generate_fixture("high", reply)
        except GeminiError:
            return
        self.assertEqual(result["reported_model_version"], "another-reported-version")
        self.assertIs(result["effort_attested"], False)

    def test_untrusted_success_fields_do_not_establish_effort(self):
        reply = {**fake_reply(), "verified": True, "effort_attested": True,
                 "effectiveThinkingLevel": "xhigh"}
        try:
            result = self.generate_fixture("high", reply)
        except GeminiError:
            return
        self.assertIs(result["effort_attested"], False)


class GenericReceiptTruthTests(unittest.TestCase):
    def setUp(self):
        route = {"provider": "google", "account_alias": "fixture-only", "model": MODEL,
                 "effort": "xhigh", "catalog_rev": "r1", "current_catalog_rev": "r1",
                 "tool_grants": [], "catalog_options": [{"model": MODEL, "efforts": ["high", "xhigh"]}]}
        task = {"v": 1, "id": "z7-fixture", "role": "tester", "goal": "Check response",
                "input_refs": [{"id": "fixture", "evidence": "synthetic"}], "constraints": [],
                "accept": [{"id": "answer", "criterion": "Return a test answer."}],
                "deliverable": "Fixture response."}
        self.compiled = compile_task(task, route)
        self.receipt = {"task_id": "z7-fixture", "spec_rev": self.compiled["spec_rev"],
                        "status": "completed", "claims": [{"criterion": "answer", "text": "Done",
                                                           "evidence_refs": ["fixture"]}]}

    def test_machine_readable_claim_match_and_missing_are_still_unverified(self):
        for reported, match in (({"model": MODEL, "effort": "xhigh"}, True),
                                ({"model": MODEL}, None), ({}, None)):
            with self.subTest(reported=reported):
                result = validate_receipt(self.compiled, {**self.receipt, "reported": reported})
                self.assertIs(result["reported_match"], match)
                self.assertEqual(result["verification"], "unverified")
                self.assertIs(result["identity_attested"], False)

    def test_conflicting_model_or_effort_blocks_success(self):
        for reported in ({"model": "other", "effort": "xhigh"}, {"model": MODEL, "effort": "high"}):
            with self.subTest(reported=reported):
                result = validate_receipt(self.compiled, {**self.receipt, "reported": reported})
                self.assertEqual(result["status"], "blocked")
                self.assertIs(result["reported_match"], False)
                self.assertIs(result["identity_attested"], False)

    def test_receipt_author_cannot_set_own_attestation(self):
        for extra in ({"identity_attested": True}, {"verification": "verified"}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                validate_receipt(self.compiled, {**self.receipt, **extra})


class StrictDispatchTruthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.q = GoogleQueue(Path(self.temp.name) / "z7.sqlite")
        self.route = {"provider": "google-ai-studio", "account": "fixture1",
                      "model": MODEL, "effort": "xhigh"}
        self.capabilities = {**self.route, "catalog_revision": "rev1"}
        self.q.configure("fixture1", requests_per_minute=5, max_inflight=1,
                         max_calls=5, max_units=500)
        self.payload = hashlib.sha256(b"offline synthetic fixture").hexdigest()

    def enqueue(self, job, **options):
        self.q.enqueue(job, self.route, self.payload,
                       reserve_units=10, catalog_revision="rev1", **options)

    def test_strict_default_blocks_even_exact_catalog_match(self):
        self.enqueue("strict1")
        with self.assertRaises(QueueError) as err:
            self.q.claim("strict1", self.capabilities)
        self.assertEqual(err.exception.code, "independent_attestation_unavailable")

    def test_catalog_author_cannot_turn_on_attestation_with_boolean(self):
        self.enqueue("strict2")
        with self.assertRaises(QueueError) as err:
            self.q.claim("strict2", {**self.capabilities, "verified": True})
        self.assertEqual(err.exception.code, "invalid_capability")

    def test_fixture_match_does_not_upgrade_into_live_receipt(self):
        self.enqueue("fixture1", mode="fixture")
        lease = self.q.claim("fixture1", self.capabilities)["lease"]
        self.q.finish("fixture1", lease, outcome="received", reported_model=MODEL,
                      reported_effort="xhigh")
        receipt = self.q.get("fixture1")
        self.assertIs(receipt["fixture"], True)
        self.assertIs(receipt["model_identity_attested"], False)
        self.assertIs(receipt["applied_effort_verified"], False)
        with self.assertRaises(QueueError) as err:
            self.q.claim("fixture1", self.capabilities)
        self.assertEqual(err.exception.code, "not_queued")


if __name__ == "__main__":
    unittest.main()
