"""Offline strict numbered journal regression tests."""
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from ssfx.task_journal import main, validate


def journal():
    return {"schema": 1, "tasks": [
        {"number": 1, "reported": True, "implementation": "tested",
         "evidence": ["fixture-1"]},
        {"number": 2, "reported": False, "implementation": "in_progress",
         "evidence": ["fixture-2"]},
    ]}


class StrictJournalTests(unittest.TestCase):
    def test_exact_schema_type(self):
        for schema in (True, 1.0, "1", [], None):
            with self.subTest(schema=schema), self.assertRaises(ValueError):
                validate(dict(journal(), schema=schema))

    def test_malformed_implementation_evidence(self):
        for field, values in (
            ("implementation", ([], {}, 1, True, None)),
            ("evidence", ([None], [{}], [1], [True], [""], ["  "],
                          ["reference\nsecond"], ["x" * 2049], ["fixture"] * 65)),
        ):
            for value in values:
                data = journal()
                data["tasks"][0][field] = value
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    validate(data)

    def test_valid_next_task(self):
        self.assertEqual(validate(journal()), 2)


    def check_cli_file(self, raw, *, reject=False, expected=None):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "journal.json"
            path.write_bytes(raw)
            output = io.StringIO()
            with redirect_stdout(output):
                if reject:
                    with self.assertRaises(ValueError):
                        main([str(path)])
                else:
                    main([str(path)])
            self.assertEqual(path.read_bytes(), raw)
            if reject:
                self.assertEqual(output.getvalue(), "")
            else:
                result = json.loads(output.getvalue())
                self.assertEqual(set(result), {"next_unreported", "launches_agents"})
                self.assertEqual(result["next_unreported"], expected)
                self.assertIs(result["launches_agents"], False)

    def test_cli_rejects_duplicate_members_before_validation(self):
        # Each last-wins interpretation is valid. Schema validation alone
        # cannot accidentally make this regression pass.
        raw = json.dumps(journal(), separators=(",", ":"))
        for old, new in (
            ('"schema":1', '"schema":1,"schema":1'),
            ('"tasks":[', '"tasks":[],"tasks":['),
            ('"number":1', '"number":1,"number":1'),
            ('"number":1', r'"number":1,"n\u0075mber":1'),
            ('"reported":true', '"reported":false,"reported":true'),
            ('"evidence":["fixture-1"]',
             '"evidence":[],"evidence":["fixture-1"]'),
        ):
            with self.subTest(field=old, replacement=new):
                self.assertIn(old, raw)
                self.check_cli_file(raw.replace(old, new, 1).encode(), reject=True)
        self.check_cli_file(b'{"schema":1,"tasks":[],"unused":{"x":1,"x":1}}',
                            reject=True)

    def test_cli_rejects_nonfinite_numbers_even_in_unused_fields(self):
        for literal in ("NaN", "Infinity", "-Infinity", "1e999", "-1e999"):
            with self.subTest(literal=literal):
                raw = '{"schema":1,"tasks":[],"unused":' + literal + '}'
                self.check_cli_file(raw.encode(), reject=True)

    def test_cli_preserves_pending_and_canonical_journals(self):
        self.check_cli_file(json.dumps(journal()).encode(), expected=2)
        canonical = Path(__file__).resolve().parents[1] / "coordination/task-journal.json"
        raw = canonical.read_bytes()
        self.check_cli_file(raw, expected=validate(json.loads(raw.decode("utf-8"))))
        complete = journal()
        complete["tasks"][1].update(reported=True, implementation="tested")
        complete["extra"] = 1.25  # Finite optional metadata is still accepted.
        self.check_cli_file(json.dumps(complete).encode(), expected=None)

    def test_module_and_direct_script_cli(self):
        root = Path(__file__).resolve().parents[1]
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "journal.json"
            for entrypoint in (["-m", "ssfx.task_journal"],
                               [str(root / "ssfx" / "task_journal.py")]):
                with self.subTest(entrypoint=entrypoint):
                    raw = json.dumps(journal()).encode()
                    path.write_bytes(raw)
                    result = subprocess.run(
                        [sys.executable, "-B", *entrypoint, str(path)],
                        cwd=root, capture_output=True, text=True, timeout=15)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(json.loads(result.stdout),
                                     {"next_unreported": 2, "launches_agents": False})
                    self.assertEqual(path.read_bytes(), raw)
                    bad = b'{"schema":1,"schema":1,"tasks":[]}'
                    path.write_bytes(bad)
                    result = subprocess.run(
                        [sys.executable, "-B", *entrypoint, str(path)],
                        cwd=root, capture_output=True, text=True, timeout=15)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(path.read_bytes(), bad)


if __name__ == "__main__":
    unittest.main()
