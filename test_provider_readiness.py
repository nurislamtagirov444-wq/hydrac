"""Synthetic-only tests for native authentication metadata classification."""
import json
import unittest

from provider_readiness import classify_agy_auth, classify_claude_auth


class AgyAuthTests(unittest.TestCase):
    def test_documented_zero_exit_confirms_login_only(self):
        for text in ("", "Signed in with Google", "Logged in to Google Cloud pay-as-you-go"):
            with self.subTest(text=text):
                self.assertEqual(classify_agy_auth(0, text), "native_login_confirmed")

    def test_documented_one_exit_reports_no_login(self):
        self.assertEqual(classify_agy_auth(1, "Not signed in"), "no")

    def test_conflicting_status_is_unknown(self):
        for code, text in ((0, "Not authenticated"), (1, "Successfully logged in")):
            with self.subTest(code=code):
                self.assertEqual(classify_agy_auth(code, text), "unknown")

    def test_other_auth_mechanisms_do_not_prove_native_login(self):
        for text in ("Signed in with Gemini API key", "Authenticated via service account",
                     "Using Vertex AI"):
            self.assertEqual(classify_agy_auth(0, text), "unknown")

    def test_status_and_output_bounds(self):
        for code, text in ((True, ""), (None, ""), (2, ""), (0, None),
                           (0, "\x00"), (0, "x" * (512 * 1024 + 1))):
            self.assertEqual(classify_agy_auth(code, text), "unknown")


class ClaudeAuthTests(unittest.TestCase):
    @staticmethod
    def output(method, logged=True, **extra):
        return json.dumps(dict(authMethod=method, loggedIn=logged, **extra))

    def test_claude_ai_confirms_login_not_entitlement(self):
        for extra in ({}, {"subscriptionType": "free"}, {"subscriptionType": "max"}):
            self.assertEqual(classify_claude_auth(0, self.output("claude.ai", **extra)),
                             "native_login_confirmed")

    def test_other_documented_methods_are_segregated(self):
        for method in ("oauth_token", "api_key", "api_key_helper", "third_party"):
            with self.subTest(method=method):
                self.assertEqual(classify_claude_auth(0, self.output(method)), method)

    def test_no_login_only_on_consistent_native_result(self):
        self.assertEqual(classify_claude_auth(1, self.output("none", False)), "no")

    def test_contradictory_status_is_unknown(self):
        for code, method, logged in ((0, "none", True), (0, "none", False),
                                      (1, "claude.ai", True), (0, "claude.ai", False),
                                      (1, "api_key", False)):
            self.assertEqual(classify_claude_auth(code, self.output(method, logged)),
                             "unknown")

    def test_never_infer_unrecognized_auth_alias(self):
        for method in ("oauth", "OAuth_token", "subscription", None, ["claude.ai"]):
            self.assertEqual(classify_claude_auth(0, self.output(method)), "unknown")

    def test_wrong_boolean_or_status_type(self):
        for logged in (1, "true", None):
            self.assertEqual(classify_claude_auth(0, self.output("claude.ai", logged)),
                             "unknown")
        self.assertEqual(classify_claude_auth(False, self.output("claude.ai")), "unknown")

    def test_reject_ambiguous_malformed_or_oversized_json(self):
        for raw in ('{"loggedIn":true,"loggedIn":true,"authMethod":"claude.ai"}',
                    '{"loggedIn":true,"authMethod":"claude.ai","x":NaN}',
                    self.output("claude.ai") + "\nextra diagnostic", "[]",
                    "x" * (512 * 1024 + 1), None):
            self.assertEqual(classify_claude_auth(0, raw), "unknown")

    def test_output_is_fixed_label_not_account_data(self):
        raw = self.output("claude.ai", email="placeholder@example.invalid",
                          configDirectory="C:/synthetic-path")
        self.assertEqual(classify_claude_auth(0, raw), "native_login_confirmed")


if __name__ == "__main__":
    unittest.main()
