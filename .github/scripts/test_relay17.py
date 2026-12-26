"""Synthetic fixtures only. Run locally with python3 -I -B .github/scripts/test_relay17.py."""
from pathlib import Path
import runpy
import unittest

check = runpy.run_path(str(Path(__file__).with_name("check_relay17.py")))
source = check["SKILL"].read_text(encoding="utf-8")
guide = check["public_guide"](source)
issue = dict(number=17, state="open", user={"login": check["OWNER"]},
             html_url=check["ISSUE_URL"], body=guide)


class PublicRelay(unittest.TestCase):
    def test_exact_issue_and_normalized_newlines(self):
        check["verify"](issue, guide)
        check["verify"](dict(issue, body=guide.replace("\n", "\r\n") + "\r\n"), guide)

    def test_wrong_target_or_closed(self):
        for changes in ({"number": 18}, {"html_url": "other"}, {"state": "closed"},
                        {"user": {"login": "someone-else"}}, {"pull_request": {}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                check["verify"](dict(issue, **changes), guide)

    def test_untrusted_edit_is_not_logged(self):
        for body in (None, "", guide + "\n::warning::untrusted", guide.replace("focus", "save")):
            with self.assertRaises(ValueError) as failure:
                check["verify"](dict(issue, body=body), guide)
            self.assertNotIn("untrusted", str(failure.exception))

    def test_incomplete_or_oversized_guide(self):
        for edited in (source.replace("name: relay-17", "name: wrong"),
                       source.replace("CODEX-RELAY-17-V1", "unknown"),
                       source.replace("synced=True", "synced=False"), source + "x" * 2001):
            with self.assertRaises(ValueError):
                check["public_guide"](edited)


if __name__ == "__main__":
    unittest.main()
