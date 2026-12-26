"""Compare the public handoff to the repository skill without executing issue text."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / ".agents/skills/relay-17/SKILL.md"
OWNER = "nurislamtagirov444-wq"
ISSUE_URL = f"https://github.com/{OWNER}/hydrac/issues/17"


def public_guide(source):
    meta, sep, body = source.partition("\n---\n")
    if (not sep or not meta.startswith("---\nname: relay-17\ndescription: ")
            or ISSUE_URL not in meta):
        raise ValueError("Check relay-17 skill metadata.")
    body = body.strip("\n")
    required = (ISSUE_URL, "CODEX-RELAY-17-V1", "-TotalCount 2",
                r"scripts\relay.py focus", "synced=True", "guide full", "Приватность")
    if len(body) > 2000 or any(part not in body for part in required):
        raise ValueError("Check the short start instructions in relay-17.")
    return body


def verify(issue, guide):
    if (not isinstance(issue, dict) or issue.get("number") != 17
            or issue.get("html_url") != ISSUE_URL or issue.get("state") != "open"
            or "pull_request" in issue or (issue.get("user") or {}).get("login") != OWNER):
        raise ValueError("Expected the owner's open issue #17.")
    # An untrusted edit could contain private data or workflow commands. Never log a diff.
    body = issue.get("body")
    if not isinstance(body, str) or body.replace("\r\n", "\n").strip("\n") != guide:
        raise ValueError("Issue #17 differs from the public relay-17 skill. Review it in GitHub.")


if __name__ == "__main__":
    try:
        verify(json.load(sys.stdin), public_guide(SKILL.read_text(encoding="utf-8")))
    except json.JSONDecodeError:
        sys.exit("Unable to read issue #17.")
    except ValueError as exc:
        sys.exit(str(exc))
    print("Issue #17 is open and matches relay-17.")
