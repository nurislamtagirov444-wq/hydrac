"""Offline contract checks for the D17 evidence index; no network or Git access.

The fixture run/artifact pairs below were checked against GitHub metadata.
These tests do not attest artifact contents or current availability.
"""
import json
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "research" / "Z17_EVIDENCE.json"
JOURNAL = ROOT / "coordination" / "task-journal.json"
PREFIX = "https://github.com/nurislamtagirov444-wq/hydrac/"
MAX_BYTES = 262144
SHA = re.compile(r"[a-f0-9]{40}", re.ASCII)
NUM = r"[1-9][0-9]*"
CI = re.compile(rf"actions/runs/({NUM})(?:/job/{NUM})?", re.ASCII)
ART = re.compile(rf"actions/runs/({NUM})/artifacts/({NUM})", re.ASCII)
ISSUE = re.compile(rf"(?:issues|pull)/{NUM}(?:#issuecomment-{NUM})?", re.ASCII)
COMMIT = re.compile(r"commit/[a-f0-9]{40}", re.ASCII)
SEGMENT = re.compile(r"[A-Za-z0-9_.-]+", re.ASCII)
PRIVATE = re.compile(
    r"(?:^|/)(?:\.env(?:[./_-]|$)|\.ssh(?:/|$)|credentials?(?:[./_-]|$)|"
    r"secrets?(?:[./_-]|$)|private[-_]keys?(?:[./_-]|$))|"
    r"gh[pousr]_|github_pat_|(?:^|[^A-Za-z0-9])(?:sk-|glpat-|xox[baprs]-)",
    re.ASCII | re.IGNORECASE,
)
ROW_KEYS = {"number", "short_title", "summary", "evidence",
            "visual_status", "visual", "limitations"}
LINK_KEYS = {"label", "url", "kind", "availability"}
KINDS = {"source", "ci", "artifact", "receipt", "other"}
GRADES = {"verified_metadata", "reported"}
KNOWN_VISUALS = {
    4: {("51267241409", "17635505141"), ("51267241409", "17634402667")},
    5: {("51268509153", "17634693673")},
    6: {("51349030071", "17669536679")},
    12: {("51409336270", "17695346384"), ("51411448566", "17696751198")},
}


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def bad_constant(_):
    raise ValueError("nonstandard JSON constant")


def read_json(path):
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("oversized JSON")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                      parse_constant=bad_constant)


def tail_of(url):
    if (type(url) is not str or len(url) > 1024 or not url.startswith(PREFIX)
            or not url.isascii() or any(ord(c) < 33 or ord(c) == 127 for c in url)):
        raise ValueError("invalid repository link")
    tail = url[len(PREFIX):]
    if PRIVATE.search(tail):
        raise ValueError("private or credential-shaped path")
    if any(pattern.fullmatch(tail) for pattern in (CI, ART, ISSUE, COMMIT)):
        return tail
    parts = tail.split("/")
    if (parts[0] in {"tree", "blob"} and len(parts) >= (3 if parts[0] == "blob" else 2)
            and all(p not in {".", ".."} and SEGMENT.fullmatch(p) for p in parts[1:])):
        return tail
    raise ValueError("unsupported repository link")


class Z17EvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = read_json(INDEX)

    def test_exact_schema_numbering_and_no_parallel_state_ledger(self):
        data = self.index
        self.assertEqual(set(data), {"schema", "base_sha", "tasks"})
        self.assertEqual(data["schema"], "ssfx.z17.evidence.v1")
        self.assertIsNotNone(SHA.fullmatch(data["base_sha"]))
        self.assertIs(type(data["tasks"]), list)
        self.assertEqual(len(data["tasks"]), 17)
        for number, row in enumerate(data["tasks"], 1):
            with self.subTest(number=number):
                self.assertEqual(set(row), ROW_KEYS)
                self.assertIs(type(row["number"]), int)
                self.assertEqual(row["number"], number)
                for key in ("short_title", "summary"):
                    self.assertIs(type(row[key]), str)
                    self.assertTrue(row[key].strip())
                self.assertIs(type(row["limitations"]), list)
                self.assertTrue(row["limitations"])
                for limitation in row["limitations"]:
                    self.assertIs(type(limitation), str)
                    self.assertTrue(limitation.strip())

    def test_evidence_records_and_repository_links(self):
        for row in self.index["tasks"]:
            with self.subTest(number=row["number"]):
                self.assertIs(type(row["evidence"]), list)
                self.assertTrue(row["evidence"])
                self.assertIn("source", {i["kind"] for i in row["evidence"]})
                for group in (row["evidence"], row["visual"]):
                    self.assertIs(type(group), list)
                    urls = []
                    for item in group:
                        self.assertEqual(set(item), LINK_KEYS)
                        self.assertIs(type(item["label"]), str)
                        self.assertTrue(item["label"].strip())
                        self.assertIn(item["availability"], GRADES)
                        self.assertIn(item["kind"], KINDS)
                        tail = tail_of(item["url"])
                        if item["kind"] == "ci":
                            self.assertIsNotNone(CI.fullmatch(tail))
                        elif item["kind"] == "artifact":
                            self.assertIsNotNone(ART.fullmatch(tail))
                        urls.append(item["url"])
                    self.assertEqual(len(urls), len(set(urls)))

    def test_prior_journal_references_preserved_under_own_task(self):
        journal = read_json(JOURNAL)
        by_number = {row["number"]: row for row in self.index["tasks"]}
        for number in range(1, 17):
            with self.subTest(number=number):
                source = journal["tasks"][number - 1]
                self.assertEqual(source["number"], number)
                kept = {item["url"] for item in by_number[number]["evidence"]}
                self.assertTrue(set(source["evidence"]) <= kept)

    def test_visuals_are_explicit_and_not_inferred_from_ci_success(self):
        used = set()
        for row in self.index["tasks"]:
            with self.subTest(number=row["number"]):
                visuals = row["visual"]
                self.assertEqual(row["visual_status"], "artifact_link" if visuals else "no_visual")
                pairs = set()
                for item in visuals:
                    self.assertEqual(item["kind"], "artifact")
                    self.assertEqual(item["availability"], "verified_metadata")
                    match = ART.fullmatch(tail_of(item["url"]))
                    self.assertIsNotNone(match)
                    pair = match.groups()
                    self.assertNotIn(pair, used)
                    used.add(pair)
                    pairs.add(pair)
                if row["number"] <= 16:
                    # Historical snapshot: shared HQ regression packages are
                    # evidence, not newly attributed distinct visual results.
                    self.assertEqual(pairs, KNOWN_VISUALS.get(row["number"], set()))

    def test_z17_preliminary_or_linked_to_its_own_integration_run(self):
        row = self.index["tasks"][16]
        evidence = row["evidence"]
        if not row["visual"]:
            self.assertEqual(row["visual_status"], "no_visual")
            self.assertEqual({i["kind"] for i in evidence}, {"source"})
            return
        runs = {CI.fullmatch(tail_of(i["url"])).group(1) for i in evidence
                if i["kind"] == "ci" and i["availability"] == "verified_metadata"}
        prior_runs = {CI.fullmatch(tail_of(i["url"])).group(1)
                      for task in self.index["tasks"][:16] for i in task["evidence"]
                      if i["kind"] == "ci"}
        self.assertTrue(runs - prior_runs)
        for item in row["visual"]:
            self.assertIn(ART.fullmatch(tail_of(item["url"])).group(1), runs - prior_runs)

    def test_android_failure_and_shared_browser_artifacts(self):
        rows = {r["number"]: r for r in self.index["tasks"]}
        evidence = {tail_of(i["url"]): i for i in rows[1]["evidence"]}
        for job, result in (("158333064085", "success"), ("158333270943", "failure")):
            item = evidence["actions/runs/51258016400/job/" + job]
            self.assertEqual((item["kind"], item["availability"]), ("ci", "verified_metadata"))
            self.assertIn(result, item["label"])
        self.assertIn("failure", evidence["actions/runs/51258016400"]["label"])
        self.assertEqual(evidence["actions/runs/51258016400/artifacts/17629958925"]["kind"], "artifact")
        self.assertEqual(rows[1]["visual"], [])
        for number, run, artifact in (
            (13, "51414073639", "17697400980"),
            (14, "51416844871", "17699230603"),
            (15, "51420446186", "17697504926"),
            (16, "51423257708", "17700479118"),
        ):
            with self.subTest(number=number):
                matches = [i for i in rows[number]["evidence"]
                           if tail_of(i["url"]) == f"actions/runs/{run}/artifacts/{artifact}"]
                self.assertEqual(len(matches), 1)
                self.assertEqual((matches[0]["kind"], matches[0]["availability"]),
                                 ("artifact", "verified_metadata"))
                self.assertEqual(rows[number]["visual"], [])

    def test_strict_parser_and_link_boundary(self):
        with self.assertRaises(ValueError):
            json.loads('{"x":1,"x":2}', object_pairs_hook=unique)
        with self.assertRaises(ValueError):
            json.loads("[NaN]", parse_constant=bad_constant)
        for url in ("http://github.com/nurislamtagirov444-wq/hydrac/issues/7",
                    PREFIX + "blob/main/../file", PREFIX + "blob/main/.env",
                    PREFIX + "actions/runs/1?view=full", PREFIX + "issues/0",
                    PREFIX + "blob/main/ghp_fixture", PREFIX + "blob/main/%2e/file", PREFIX + "blob/main/file#L1",
                    PREFIX + "actions/runs/1/attempts/2"):
            with self.subTest(), self.assertRaises(ValueError):
                tail_of(url)


if __name__ == "__main__":
    unittest.main()
