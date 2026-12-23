"""Offline regression fixtures; no provider credentials or network."""
import unittest
from copy import deepcopy
from dataclasses import replace

from ssfx.google_provider import MODEL, GoogleEvidence, run_fixture, run_compiled_fixture
from ssfx.task_protocol import compile_task


def good():
    return {"provider": "google", "mode": "fixture", "status_code": 200,
            "body": {"modelVersion": MODEL, "responseId": "fixture-id",
                     "usageMetadata": {"thoughtsTokenCount": 99},
                     "candidates": [{"finishReason": "STOP", "content": {
                         "role": "model", "parts": [{"text": "synthetic reply"}]}}]}}


class TestGoogleProvider(unittest.TestCase):
    def assert_blocked(self, result, reason):
        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.reason, reason)
        self.assertEqual(result.verification, "unverified")
        self.assertIsNone(result.reported_effort)
        self.assertIsNone(result.effort_match)
        self.assertFalse(result.verified_live)
        self.assertFalse(result.identity_attested)
        self.assertEqual(result.evidence_kind, "synthetic_fixture")

    def fixture(self, reply):
        calls = []
        def transport(req):
            calls.append(deepcopy(req))
            return reply
        result = run_fixture(MODEL, "high", "fixture", transport, require_verified_pair=False)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["body"]["generationConfig"]["thinkingConfig"]["thinkingLevel"], "HIGH")
        self.assertEqual(calls[0]["mode"], "fixture")
        return result

    def never(self, _):
        self.fail("transport must not be invoked")

    def test_strict_preflight(self):
        self.assert_blocked(run_fixture(MODEL, "high", "fixture", self.never),
                            "effective_effort_unattestable")

    def test_exact_route_validation(self):
        for model, effort in (("Neon", "high"), ("gemini-4-neon-latest", "high"),
                              (MODEL, "ultra"), (MODEL, ""), (MODEL, "High")):
            with self.subTest(model=model, effort=effort):
                with self.assertRaises(ValueError):
                    run_fixture(model, effort, "fixture", self.never, require_verified_pair=False)

    def test_matching_response_never_attests_effort(self):
        d = good()
        d["body"]["thinkingLevel"] = "HIGH"
        result = self.fixture(d)
        self.assert_blocked(result, "effective_effort_unattested")
        self.assertEqual(result.reported_model_version, MODEL)
        self.assertTrue(result.model_match)
        self.assertTrue(result.response_id_present)

    def test_fixture_evidence_cannot_be_promoted_by_constructor_or_replace(self):
        result = self.fixture(good())
        forbidden = dict(status="completed", verification="verified",
                         identity_attested=True, verified_live=True,
                         reported_effort="high", effort_match=True,
                         evidence_kind="provider")
        for key, value in forbidden.items():
            with self.subTest(field=key), self.assertRaises(ValueError):
                replace(result, **{key: value})
            with self.subTest(constructor_field=key), self.assertRaises(TypeError):
                GoogleEvidence(MODEL, "high", **{key: value})
        self.assert_blocked(result, "effective_effort_unattested")

    def test_fixture_model_metadata_is_consistent_with_reason(self):
        result = self.fixture(good())
        for patch in (dict(reported_model_version="other"),
                      dict(model_match=False), dict(model_match=1),
                      dict(response_id_present=False), dict(response_id_present=1),
                      dict(reason="model_version_mismatch"),
                      dict(reason="arbitrary raw response")):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                replace(result, **patch)
        with self.assertRaises(ValueError):
            GoogleEvidence(MODEL, "high", reported_model_version=MODEL,
                           model_match=True, response_id_present=True,
                           reason="response_id_missing")
        with self.assertRaises(ValueError):
            GoogleEvidence(MODEL, "high", reported_model_version=MODEL,
                           model_match=False, reason="model_version_mismatch")

    def test_wrong_version(self):
        d = good()
        d["body"]["modelVersion"] = "gemini-4-hydrogen"
        result = self.fixture(d)
        self.assert_blocked(result, "model_version_mismatch")
        self.assertFalse(result.model_match)

    def test_missing_version_and_response_id(self):
        for field, reason in (("modelVersion", "model_version_missing_or_invalid"),
                              ("responseId", "response_id_missing")):
            with self.subTest(field=field):
                d = good()
                del d["body"][field]
                self.assert_blocked(self.fixture(d), reason)

    def test_reject_partial_or_safety(self):
        for val in ("MAX_TOKENS", "SAFETY", None):
            with self.subTest(finish=val):
                d = good()
                d["body"]["candidates"][0]["finishReason"] = val
                self.assert_blocked(self.fixture(d), "incomplete_or_filtered")
        d = good()
        d["body"]["promptFeedback"] = {"blockReason": "SAFETY"}
        self.assert_blocked(self.fixture(d), "blocked_prompt")

    def test_reject_bad_transport(self):
        for patch, reason in (({"provider": "wrong"}, "unexpected_transport"),
                              ({"mode": "live"}, "unexpected_transport"),
                              ({"status_code": 429}, "quota_limited"),
                              ({"status_code": 403}, "transport_refused"),
                              ({"body": []}, "malformed_response")):
            with self.subTest(patch=patch):
                self.assert_blocked(self.fixture(dict(good(), **patch)), reason)

    def test_no_final_content_or_tool_calls(self):
        for parts, reason in (([{"text": "thought", "thought": True}], "missing_final_text"),
                              ([{"functionCall": {"name": "unknown"}}], "malformed_candidate")):
            with self.subTest(parts=parts):
                d = good()
                d["body"]["candidates"][0]["content"]["parts"] = parts
                self.assert_blocked(self.fixture(d), reason)

    def test_timeout_once(self):
        calls = []
        def transport(req):
            calls.append(req)
            raise TimeoutError("do not expose the detail")
        result = run_fixture(MODEL, "high", "fixture", transport, require_verified_pair=False)
        self.assert_blocked(result, "transport_timeout")
        self.assertEqual(len(calls), 1)

    def test_compiled_adapter_checks_route(self):
        task = {"v": 1, "id": "test", "role": "reader", "goal": "fixture",
                "input_refs": [], "constraints": [], "accept": [{"id": "c", "criterion": "check"}],
                "deliverable": "fixture reply"}
        route = {"provider": "google", "account_alias": "fixture", "model": MODEL, "effort": "high",
                 "catalog_rev": "offline", "current_catalog_rev": "offline", "tool_grants": []}
        c = compile_task(task, route)
        self.assert_blocked(run_compiled_fixture(c, self.never), "effective_effort_unattestable")
        c["route"]["effort"] = "low"
        with self.assertRaises(ValueError):
            run_compiled_fixture(c, self.never)

if __name__ == "__main__":
    unittest.main()
