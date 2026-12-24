import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import adapter as a


class PlanTests(unittest.TestCase):
    def test_select_is_exact_and_required(self):
        for bad in ("", "Fixture-A", "../fixture-a", "other", "all", "fixture-a/../fixture-b"):
            with self.subTest(bad=bad), self.assertRaises(a.Denied):
                a.preview(bad, "openai/example", "high")

    def test_catalog_selector_is_structured(self):
        for model, effort in (("x", "high"), ("openai/-x", "high"), ("openai/m#low", "high"),
                              ("openai/m", "--login"), ("openai/m", "max\n"), ("openai/m", "a" * 33)):
            with self.subTest(model=model, effort=effort), self.assertRaises(a.Denied):
                a.preview("fixture-a", model, effort)

    def test_request_not_evidence(self):
        record = a.preview("fixture-b", "openai/example", "high")
        self.assertEqual(record["cli_options_only"], ["run", "--standalone", "--model", "openai/example#high"])
        self.assertEqual(record["requested"], {"model": "openai/example", "variant": "high"})
        self.assertTrue(all(v is None for v in record["observed"].values()))
        self.assertFalse(any(record[k] for k in ("dispatchable", "can_auto_retry", "can_rotate", "provider_calls")))

    def test_rehearsal_never_spawns(self):
        with patch.object(a.subprocess, "run", side_effect=AssertionError):
            for _ in range(3):
                outcome = a.rehearse()
                self.assertEqual(outcome["route"], ["fixture-a", "fixture-b", "fixture-a"])
                self.assertFalse(outcome["account_isolation_proven"])
                self.assertFalse(outcome["actual_opencode_started"])

    def test_fresh_layout_and_no_env_bleed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            left, right = (a.layout(root, profile) for profile in a.PROFILES)
            self.assertTrue(set(left.values()).isdisjoint(right.values()))
            self.assertTrue(all(v.is_relative_to(root / "fixture-a") for v in left.values()))
            with self.assertRaises(FileExistsError):
                a.layout(root, "fixture-a")
            with patch.dict(os.environ, {"OPENAI_API_KEY": "fixture-secret", "OPENCODE_DB": "other",
                                         "OPENCODE_CONFIG_CONTENT": "other", "HTTPS_PROXY": "other"}):
                env = a.native_env(left)
                for key in ("OPENAI_API_KEY", "OPENCODE_CONFIG_CONTENT", "HTTPS_PROXY"):
                    self.assertNotIn(key, env)
                self.assertEqual(env["OPENCODE_DB"], str(left["db"]))
                self.assertNotIn("other", env.values())
                self.assertFalse(left["db"].exists())

    def test_live_and_session_commands_not_whitelisted(self):
        for bad in (("auth", "login"), ("run",), ("session", "list"), ("debug", "config"),
                    ("debug", "paths", "db", "--extra")):
            with self.subTest(cmd=bad), self.assertRaisesRegex(a.Denied, "diagnostic_not_allowed"):
                a.invoke(Path("unused"), bad, {})

    def test_wrong_version_and_db_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            expected = (Path(tmp) / "db").resolve()
            a.check_paths("2.6.6", str(expected), expected)
            for version, path in (("2.6.60", str(expected)), ("v2.6.6", str(expected)),
                                  ("2.6.6", str(expected) + ".copy"), ("2.6.6", "db")):
                with self.subTest(v=version, path=path), self.assertRaises(a.Denied):
                    a.check_paths(version, path, expected)

    def test_modified_archive_rejected_before_unpack(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad = root / a.ARCHIVE
            bad.write_bytes(b"synthetic-not-an-upstream-release")
            with patch.object(a.zipfile, "ZipFile", side_effect=AssertionError):
                with self.assertRaisesRegex(a.Denied, "archive_digest_mismatch"):
                    a.stage_binary(bad, root)
            self.assertFalse((root / "opencode.exe").exists())

    def test_wrong_filename_and_empty_archive_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "other.zip").touch()
            with self.assertRaisesRegex(a.Denied, "official_archive_required"):
                a.stage_binary(root / "other.zip", root)
            (root / a.ARCHIVE).touch()
            with self.assertRaisesRegex(a.Denied, "archive_size_or_type"):
                a.stage_binary(root / a.ARCHIVE, root)

    def test_native_error_no_raw_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = a.layout(Path(tmp), "fixture-a")
            for output, code in ((b"multi\nline\n", 0), (b"\xff", 0), (b"x" * 8200, 0), (b"secret", 1)):
                with self.subTest(code=code), patch.object(a.subprocess, "run", return_value=
                        subprocess.CompletedProcess([], code, stdout=output)):
                    with self.assertRaises(a.Denied) as ctx:
                        a.invoke(Path("fixed"), a.VERSION_CMD, paths)
                    self.assertNotIn("secret", str(ctx.exception))

    def test_cli_fresh_processes(self):
        script = Path(a.__file__).resolve()
        for profile in ("fixture-a", "fixture-b", "fixture-a"):
            result = subprocess.run([sys.executable, "-B", str(script), "preview", "--profile", profile,
                                     "--model", "openai/example", "--effort", "high"],
                                    capture_output=True, check=True, timeout=8, text=True)
            out = json.loads(result.stdout)
            self.assertEqual(out["profile"], profile)
            self.assertEqual(out["namespace"], "p04/" + profile)
            self.assertFalse(out["dispatchable"])
        result = subprocess.run([sys.executable, "-B", str(script), "rehearse"],
                                capture_output=True, check=True, timeout=8, text=True)
        self.assertEqual(json.loads(result.stdout)["fixture_path_check"], "pass")


if __name__ == "__main__":
    unittest.main()
