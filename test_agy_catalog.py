import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agy_catalog import parse_models, parse_usage, refresh_agy

PIN = "a"*64


class ParsingTests(unittest.TestCase):
    def test_exact_neon_ids_only(self):
        raw = """Available models:
- gemini-4-neon   Gemini Neon
* gemini-4-neon-xhigh  Gemini Neon XHigh
gemini-4-neon-xhigh-beta
gemini-4-neonish
Use gemini-4-neon in your request
account user@example.test
"""
        self.assertEqual(parse_models(raw),{
            "gemini-4-neon":["high"],"gemini-4-neon-xhigh":["xhigh"]})

    def test_explicit_effort_table(self):
        text = """| Model ID | Reasoning effort | Availability |
| --- | --- | --- |
| claude-sonnet-example | high, xhigh | available |
| gemini-example | high | unavailable |
| gpt-example | medium | enabled |
| person-name-example | high | available |
| gemini-4-neon | low | available |
"""
        self.assertEqual(parse_models(text),{
            "claude-sonnet-example":["high","xhigh"],"gpt-example":["medium"]})

    def test_explicit_row_labels_and_ansi(self):
        text = ("\x1b[32m✓\x1b[0m gemini-4-neon-xhigh\n"
                "claude-opus-example reasoning effort: high\n"
                "gpt-example display label high\n"
                "gemini-example (High)\n"
                "gemini-4-neon - not available\n"
                "another-account effort: xhigh\n"
                "gemini-other effort: highish\n")
        self.assertEqual(parse_models(text),
                         {"claude-opus-example":["high"],"gemini-4-neon-xhigh":["xhigh"]})

    def test_negative_duplicate_and_auth_error(self):
        self.assertEqual(parse_models("gemini-4-neon\n gemini-4-neon disabled"),{})
        self.assertEqual(parse_models("Not logged in.\ngemini-4-neon"),{})
        self.assertEqual(parse_models(None),{})

    def test_unavailable_section_variant_and_ambiguous_effort(self):
        text = ("Available models:\n"
                "gemini-4-neon:experimental\n"
                "gemini-4-neon-xhigh reasoning effort: unknown\n"
                "Unavailable models:\n"
                "gemini-4-neon\n"
                "gemini-4-neon-xhigh\n")
        self.assertEqual(parse_models(text),{})
        self.assertEqual(parse_models("gemini-4-neon is not a valid model"),{})
        self.assertEqual(parse_models("Available models:\ngemini-4-neon\nInactive models:\ngemini-4-neon"),{})

    def test_usage_known_and_no_inference(self):
        quota=parse_usage(json.dumps({"usedPercent":35,"remainingPercent":65,"resetAt":"2026-12-28T10:00:00Z"}))
        self.assertEqual(quota["state"],"known")
        self.assertEqual(quota["unit"],"percent")
        self.assertEqual(quota["used_percent"],35)
        self.assertEqual(quota["remaining_percent"],65)
        self.assertEqual(quota["reset_at"],"2026-12-28T10:00:00Z")
        only=parse_usage('{"remaining_percent":72.5}')
        self.assertEqual(only["state"],"known")
        self.assertNotIn("used_percent",only)

    def test_unknown_usage_does_not_leak_or_guess(self):
        raws=['{"used":12,"reset":12345}','{"remainingFraction":0.7}',
              '{"usedPercent":true}','{"usedPercent":101}','{"usedPercent":NaN}',
              '{"usedPercent":20,"remainingPercent":40}',
              '{"usedPercent":25,"resetAt":123456789}',
              '{"usedPercent":25,"resetAt":"tomorrow"}',
              '{"usedPercent":25,"email":"user@example.test"}',
              '{"usedPercent":12,"usedPercent":45}',
              '{"quota": {"unknown": 2}}','account user@example.test','']
        for raw in raws:
            with self.subTest(raw=raw):
                out=parse_usage(raw)
                self.assertEqual(out["state"],"unknown")
                self.assertIsNone(out["unit"])
                self.assertNotIn("user@example.test",json.dumps(out))


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        exe=Path(self.temp.name).resolve()/"agy.exe"
        exe.write_bytes(b"synthetic executable not run")
        self.route={"provider":"agy","executable":str(exe),"sha256":PIN}
        self.exe=str(exe)

    def test_denied_auth_never_probes_models_or_usage(self):
        for state in ("no","unknown","not_subscription","no_or_unavailable",None):
            with self.subTest(state=state), patch("agent_cli._sha",return_value=PIN), \
                 patch("agent_cli._auth_status",return_value=state) as auth, \
                 patch("agent_cli._probe") as probe:
                r=refresh_agy(self.route)
                auth.assert_called_once_with("agy",self.exe)
                probe.assert_not_called()
                self.assertEqual(r["state"],"blocked")
                self.assertEqual(r["models"],{})

    def test_invalid_pin_blocks_auth_and_probes(self):
        with patch("agent_cli._sha",return_value="b"*64), \
             patch("agent_cli._auth_status") as auth, patch("agent_cli._probe") as probe:
            self.assertEqual(refresh_agy(self.route)["state"],"blocked")
            auth.assert_not_called()
            probe.assert_not_called()

    def test_read_only_probe_commands_and_sanitized_output(self):
        with patch("agent_cli._sha",return_value=PIN), \
             patch("agent_cli._auth_status",return_value="subscription"), \
             patch("agent_cli._probe",side_effect=[
                 (0,"gemini-4-neon-xhigh\nAccount: user@example.test"),
                 (0,'{"remainingPercent":58}')]) as probe:
            out=refresh_agy(self.route)
            self.assertEqual(out["state"],"ok")
            self.assertEqual(out["models"],{"gemini-4-neon-xhigh":["xhigh"]})
            self.assertEqual(out["quota"]["remaining_percent"],58)
            self.assertNotIn("user@example.test",json.dumps(out))
            self.assertEqual([x.args[0] for x in probe.call_args_list],
                             [[self.exe,"models"],[self.exe,"usage","--json"]])

    def test_unknown_usage_keeps_model_evidence(self):
        with patch("agent_cli._sha",return_value=PIN), \
             patch("agent_cli._auth_status",return_value="subscription"), \
             patch("agent_cli._probe",side_effect=[(0,"gemini-4-neon"),(None,"")]):
            out=refresh_agy(self.route)
            self.assertEqual(out["state"],"ok")
            self.assertEqual(out["quota"]["state"],"unknown")

    def test_pin_changed_before_usage_stops_and_drops_catalog(self):
        with patch("agent_cli._sha",side_effect=[PIN,PIN,"b"*64]), \
             patch("agent_cli._auth_status",return_value="subscription"), \
             patch("agent_cli._probe",return_value=(0,"gemini-4-neon")) as probe:
            out=refresh_agy(self.route)
            self.assertEqual(out["state"],"blocked")
            self.assertEqual(out["models"],{})
            self.assertEqual(probe.call_count,1)

    def test_no_confirmed_model_is_unknown(self):
        with patch("agent_cli._sha",return_value=PIN), \
             patch("agent_cli._auth_status",return_value="subscription"), \
             patch("agent_cli._probe",side_effect=[(0,"only prose"),(0,'{"usedPercent":10}')]):
            out=refresh_agy(self.route)
            self.assertEqual(out["state"],"unknown")
            self.assertEqual(out["models"],{})


if __name__=="__main__":
    unittest.main()
