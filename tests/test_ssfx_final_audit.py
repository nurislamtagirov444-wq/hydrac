"""Synthetic, offline contract tests; no URL below is fetched or treated as a receipt."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from ssfx.final_audit import AuditError, validate_final_audit


REPO = "https://github.com/nurislamtagirov444-wq/hydrac"
BASE = "a" * 40
HISTORICAL = "b" * 40
ACCEPTANCE = (
    "not_accepted", "report_delivered", "partial", "fixture_only", "partial",
    "report_delivered", *(["partial"] * 10), "pending",
)


def reference(kind="source", availability="reported", suffix=None):
    if suffix is None:
        suffix = "/blob/" + HISTORICAL + "/coordination/task-journal.json"
    return {"label": "Synthetic reference", "url": REPO + suffix,
            "kind": kind, "availability": availability}


def documents():
    journal = {"schema": 1, "tasks": []}
    index = {"schema": "ssfx.z17.evidence.v1", "base_sha": BASE, "tasks": []}
    for number, acceptance in enumerate(ACCEPTANCE, 1):
        title = f"Synthetic task {number}"
        source = reference()
        journal["tasks"].append({
            "number": number, "title": title, "reported": number < 17,
            "implementation": "tested" if number < 17 else "in_progress",
            "acceptance": acceptance, "evidence": [source["url"]],
            "remaining": "Synthetic limitation: no product acceptance verified.",
        })
        index["tasks"].append({
            "number": number, "short_title": title,
            "summary": "Synthetic historical evidence; not live verification.",
            "evidence": [source], "visual_status": "no_visual", "visual": [],
            "limitations": ["Synthetic fixture only."],
        })
    return index, journal


class FinalAuditTests(unittest.TestCase):
    def setUp(self):
        self.index, self.journal = documents()

    def validate(self):
        return validate_final_audit(self.index, self.journal, expected_base=BASE)

    def rejected(self):
        with self.assertRaises(AuditError) as caught:
            self.validate()
        self.assertIn(caught.exception.code, {
            "invalid_base", "invalid_index", "invalid_row", "invalid_link",
            "invalid_visual", "invalid_journal",
        })
        # Avoid echoing raw input, which could include sensitive metadata.
        self.assertEqual(str(caught.exception), caught.exception.code)

    def test_summary_from_exact_seventeen_numbered_tasks(self):
        result = self.validate()
        self.assertEqual(17, result["task_count"])
        self.assertEqual(16, result["reported_count"])
        self.assertEqual(17, result["next_unreported"])
        self.assertEqual({
            "not_accepted": 1, "report_delivered": 2, "partial": 12,
            "fixture_only": 1, "pending": 1,
        }, result["acceptance_counts"])
        self.assertEqual(0, result["visual_link_count"])
        self.assertEqual(17, result["no_visual_count"])

    def test_historical_references_are_not_live_attestation_or_dispatch(self):
        before = deepcopy((self.index, self.journal))
        with patch("socket.getaddrinfo", side_effect=AssertionError("network")), \
             patch("socket.socket.connect", side_effect=AssertionError("network")), \
             patch("subprocess.Popen", side_effect=AssertionError("dispatch")):
            result = self.validate()
        self.assertEqual(BASE, result["source_base"])
        for flag in ("dispatch", "latest_verified", "product_acceptance_verified"):
            self.assertIs(result[flag], False)
        self.assertEqual(before, (self.index, self.journal))

    def test_acceptance_changes_only_with_the_journal(self):
        self.journal["tasks"][2]["acceptance"] = "fixture_only"
        result = self.validate()
        self.assertEqual(11, result["acceptance_counts"]["partial"])
        self.assertEqual(2, result["acceptance_counts"]["fixture_only"])
        self.assertEqual(16, result["reported_count"])
        self.assertIs(result["product_acceptance_verified"], False)

    def test_no_second_state_ledger_or_extra_claim_fields(self):
        for target, key, value in (
            ("top", "latest_verified", True), ("row", "reported", True),
            ("row", "acceptance", "accepted"), ("row", "implementation", "tested"),
            ("reference", "proof", "live"),
        ):
            with self.subTest(target=target, key=key):
                self.index, self.journal = documents()
                row = self.index["tasks"][0]
                obj = {"top": self.index, "row": row, "reference": row["evidence"][0]}[target]
                obj[key] = value
                self.rejected()

    def test_exact_pinned_base_and_schema(self):
        for key, value in (
            ("schema", 1), ("schema", "ssfx.z17.evidence.v2"),
            ("base_sha", "a" * 39), ("base_sha", "g" * 40),
            ("base_sha", HISTORICAL), ("base_sha", None),
        ):
            with self.subTest(key=key, value=value):
                self.index, self.journal = documents()
                self.index[key] = value
                self.rejected()

    def test_malformed_expected_base_is_not_a_wildcard(self):
        for value in (None, "", "a" * 39, "main", True):
            with self.subTest(value=value), self.assertRaises(AuditError):
                validate_final_audit(self.index, self.journal, expected_base=value)

    def test_no_hidden_loss_duplicate_or_reordering_in_either_document(self):
        for side in ("index", "journal", "both"):
            for change in ("drop", "extra", "duplicate", "swap"):
                with self.subTest(side=side, change=change):
                    self.index, self.journal = documents()
                    for obj in ((self.index, self.journal) if side == "both" else
                                (self.index,) if side == "index" else (self.journal,)):
                        rows = obj["tasks"]
                        if change == "drop":
                            rows.pop()
                        elif change == "extra":
                            row = deepcopy(rows[-1])
                            row["number"] = 18
                            rows.append(row)
                        elif change == "duplicate":
                            rows[3]["number"] = 3
                        else:
                            rows[1], rows[2] = rows[2], rows[1]
                    self.rejected()

    def test_malformed_journal_fails_even_if_index_is_well_formed(self):
        for key, value in (
            ("reported", 1), ("number", True), ("evidence", []),
            ("implementation", "in_progress"), ("acceptance", []),
        ):
            with self.subTest(key=key):
                self.index, self.journal = documents()
                self.journal["tasks"][0][key] = value
                self.rejected()

    def test_ill_typed_and_unbounded_rows_do_not_pass(self):
        for key, value in (
            ("number", True), ("number", "1"), ("short_title", None),
            ("summary", ""), ("summary", "X" * 100000), ("limitations", {}),
            ("limitations", "not a list"), ("limitations", [""]),
            ("evidence", "metadata"), ("evidence", [reference()] * 4097),
            ("visual", {}), ("visual_status", "available"),
        ):
            with self.subTest(key=key, type=type(value).__name__):
                self.index, self.journal = documents()
                self.index["tasks"][0][key] = value
                self.rejected()

    def test_missing_required_fields(self):
        for key in ("number", "short_title", "summary", "evidence",
                    "visual_status", "visual", "limitations"):
            with self.subTest(key=key):
                self.index, self.journal = documents()
                del self.index["tasks"][0][key]
                self.rejected()

    def test_source_reference_required_for_every_task(self):
        for refs in ([], [reference("other")], [reference("ci", suffix="/actions/runs/123")]):
            with self.subTest(refs=refs):
                self.index["tasks"][0]["evidence"] = refs
                self.rejected()

    def test_bad_reference_shape_and_enums(self):
        template = reference()
        for bad in (
            None, {}, {**template, "kind": "execution"},
            {**template, "availability": "verified_live"},
            {**template, "label": ""}, {**template, "url": False},
            {k: v for k, v in template.items() if k != "availability"},
        ):
            with self.subTest(bad=bad):
                self.index["tasks"][0]["evidence"] = [bad]
                self.rejected()

    def test_links_remain_within_the_public_repository(self):
        good = reference()["url"]
        unsafe = (
            good.replace("https:", "http:", 1),
            good.replace("github.com", "github.com.example.invalid", 1),
            good.replace("github.com", "name@github.com", 1),
            good.replace("/hydrac/", "/hydrac-copy/", 1),
            good.replace("/hydrac/", "/different/", 1),
            good + "?download=1", REPO + "/../other/blob/" + BASE + "/foo",
            REPO + "/%2e%2e/other", REPO + "/blob/" + BASE + "/..%2fother",
            "file:///synthetic/path", "//github.com/nurislamtagirov444-wq/hydrac",
        )
        for url in unsafe:
            with self.subTest(url=url):
                self.index["tasks"][0]["evidence"][0]["url"] = url
                self.rejected()

    def test_visual_metadata_is_counted_not_treated_as_acceptance(self):
        row = self.index["tasks"][0]
        row["visual_status"] = "artifact_link"
        row["visual"] = [reference("artifact", "verified_metadata",
                                   "/actions/runs/123/artifacts/456")]
        result = self.validate()
        self.assertEqual(1, result["visual_link_count"])
        self.assertEqual(16, result["no_visual_count"])
        self.assertIs(result["product_acceptance_verified"], False)

    def test_no_orphan_missing_or_nonartifact_visual_metadata(self):
        artifact = reference("artifact", "verified_metadata", "/actions/runs/123/artifacts/456")
        for status, refs in (
            ("no_visual", [artifact]), ("artifact_link", []),
            ("artifact_link", [reference()]),
            ("artifact_link", [{**artifact, "availability": "reported"}]),
            ("artifact_link", [{**artifact, "url": REPO + "/actions/runs/123"}]),
            ("artifact_link", [{**artifact, "url": "https://example.invalid/synthetic.png"}]),
        ):
            with self.subTest(status=status, refs=refs):
                row = self.index["tasks"][0]
                row.update(visual_status=status, visual=refs)
                self.rejected()

    def test_z17_preliminary_and_later_evidence_do_not_replace_journal(self):
        row = self.index["tasks"][-1]
        self.assertEqual(["source"], [ref["kind"] for ref in row["evidence"]])
        self.assertEqual("no_visual", row["visual_status"])
        self.assertEqual(17, self.validate()["next_unreported"])
        row["limitations"] = []
        self.rejected()
        row["limitations"] = ["Integration evidence is metadata only."]
        # These represent a later D1 integration update, not proof of actual CI.
        row["evidence"].append(reference("ci", "verified_metadata", "/actions/runs/123"))
        row["visual_status"] = "artifact_link"
        row["visual"] = [reference("artifact", "verified_metadata", "/actions/runs/123/artifacts/456")]
        result = self.validate()
        self.assertEqual(17, result["next_unreported"])
        self.assertEqual(16, result["reported_count"])
        self.assertEqual(1, result["acceptance_counts"]["pending"])
        self.assertEqual(1, result["visual_link_count"])
        self.assertEqual(16, result["no_visual_count"])
        self.assertIs(result["latest_verified"], False)
        self.assertIs(result["product_acceptance_verified"], False)


if __name__ == "__main__":
    unittest.main()
