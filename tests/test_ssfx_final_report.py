"""C17 offline report acceptance fixtures. No real services or account data."""
import copy
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from ssfx.final_report import render_reports as _render_reports


REPO = "https://github.com/nurislamtagirov444-wq/hydrac/"
BASE = "a" * 40
JOURNAL_REV = "b" * 40
OBSERVED_AT = "2026-12-23T12:00:00Z"


def render_reports(journal, index, audit, *, expected_base=BASE,
                   journal_revision=JOURNAL_REV, observed_at=OBSERVED_AT):
    return _render_reports(journal, index, audit, expected_base=expected_base,
                           journal_revision=journal_revision, observed_at=observed_at)
FULL = "multibrain-full-report.html"
SHORT = "multibrain-short-summary.html"
OUTPUTS = {FULL, SHORT}
AUDIT = "Технический аудит. Контрольная метка: спектрометр."
VISUAL = REPO + "actions/runs/123/artifacts/456"
ROOT = Path(__file__).resolve().parents[1]


def fixture():
    journal = {"schema": 1, "tasks": []}
    index = {"schema": "ssfx.z17.evidence.v1", "base_sha": BASE, "tasks": []}
    for i in range(1, 18):
        link = REPO + "commit/" + format(i, "040x")
        journal["tasks"].append({
            "number": i, "title": f"Задача {i}", "reported": i < 17,
            "implementation": "tested" if i < 17 else "in_progress",
            "acceptance": "partial" if i < 17 else "pending",
            "evidence": [link], "remaining": "Нужна отдельная проверка.",
        })
        index["tasks"].append({
            "number": i, "short_title": f"Раздел {i}",
            "summary": f"Краткое описание задачи {i}.",
            "evidence": [{"label": "Исходная ревизия", "url": link,
                          "kind": "source", "availability": "reported"}],
            "visual_status": "no_visual", "visual": [],
            "limitations": ["Только тестовый снимок."],
        })
    return journal, index


class Page(HTMLParser):
    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.cards = {}
        self.card_hrefs = {}
        self.hrefs = []
        self.tags = []
        self.text = []
        self.current = None
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        a = dict(attrs)
        if tag == "article" and "data-task" in a:
            key = int(a["data-task"])
            if key in self.cards:
                raise AssertionError("duplicate task card")
            self.current = key
            self.cards[key] = []
            self.card_hrefs[key] = []
        if tag == "a" and "href" in a:
            self.hrefs.append(a["href"])
            if self.current is not None:
                self.card_hrefs[self.current].append(a["href"])

    def handle_endtag(self, tag):
        if tag == "article":
            self.current = None

    def handle_data(self, data):
        self.text.append(data)
        if self.current is not None:
            self.cards[self.current].append(data)

    def card(self, number):
        return " ".join(self.cards[number]).casefold()


class FinalReportTests(unittest.TestCase):
    def setUp(self):
        self.journal, self.index = fixture()

    def render(self, audit=AUDIT):
        return render_reports(self.journal, self.index, audit)

    def test_two_distinct_standalone_reports_cover_all_tasks(self):
        outputs = self.render()
        self.assertEqual(set(outputs), OUTPUTS)
        self.assertNotEqual(outputs[FULL], outputs[SHORT])
        self.assertIn("спектрометр", outputs[FULL])
        self.assertNotIn("спектрометр", outputs[SHORT])
        for name, html in outputs.items():
            with self.subTest(name=name):
                doc = Page(html)
                self.assertEqual(set(doc.cards), set(range(1, 18)))
                self.assertIn("html", doc.tags)
                self.assertIn("title", doc.tags)
                self.assertIn("style", doc.tags)
                self.assertFalse({"script", "iframe", "embed", "object"} & set(doc.tags))
                self.assertNotIn("@import", html.casefold())
                for h in doc.hrefs:
                    self.assertTrue(h.startswith((REPO, "#")) or h in OUTPUTS, h)

    def test_active_task_not_accepted_and_reported_partial_not_accepted(self):
        for html in self.render().values():
            doc = Page(html)
            self.assertIn("частич", doc.card(1))
            self.assertIn("в работе", doc.card(17))
            self.assertNotIn("полностью принято", doc.card(17))

    def test_all_reported_snapshot_reads_new_status_only_from_journal(self):
        self.journal["tasks"][-1].update(
            reported=True, implementation="tested", acceptance="accepted"
        )
        for html in self.render().values():
            doc = Page(html)
            self.assertIn("принято", doc.card(17))
            self.assertIn("частич", doc.card(16))
            self.assertEqual(len(doc.cards), 17)

    def test_real_artifact_link_is_local_to_its_task(self):
        self.index["tasks"][1].update(
            visual_status="artifact_link",
            visual=[{"label": "Артефакт проверки", "url": VISUAL, "kind": "artifact",
                     "availability": "verified_metadata"}],
        )
        for html in self.render().values():
            doc = Page(html)
            self.assertIn(VISUAL, doc.card_hrefs[2])
            self.assertNotIn(VISUAL, doc.card_hrefs[3])
            self.assertIn("визуального подтверждения нет", doc.card(3))

    def test_benign_markup_is_text_not_dom(self):
        self.index["tasks"][0]["short_title"] = "Раздел <sample-tag>пять</sample-tag>"
        for html in self.render().values():
            doc = Page(html)
            self.assertNotIn("sample-tag", doc.tags)
            self.assertIn("<sample-tag>пять</sample-tag>", doc.card(1))

    def test_duplicate_missing_and_boolean_task_numbers_are_rejected(self):
        for idx, value in ((1, 1), (16, 18), (0, True)):
            for source in ("journal", "index"):
                with self.subTest(idx=idx, value=value, source=source):
                    j, e = fixture()
                    (j if source == "journal" else e)["tasks"][idx]["number"] = value
                    with self.assertRaises(ValueError):
                        render_reports(j, e, AUDIT)
        self.index["tasks"].pop()
        with self.assertRaises(ValueError):
            self.render()

    def test_unknown_schema_revision_and_shadow_status_are_rejected(self):
        for mutation in ("schema", "revision", "shadow", "availability", "kind"):
            with self.subTest(mutation=mutation):
                j, e = fixture()
                if mutation == "schema":
                    e["schema"] = "future"
                elif mutation == "revision":
                    e["base_sha"] = "not-a-revision"
                elif mutation == "shadow":
                    e["tasks"][0]["acceptance"] = "accepted"
                else:
                    e["tasks"][0]["evidence"][0][mutation] = "not-in-schema"
                with self.assertRaises(ValueError):
                    render_reports(j, e, AUDIT)

    def test_url_allowlist_rejects_foreign_or_unapproved_destinations(self):
        urls = [
            "https://example.invalid/evidence",
            "https://github.com/example/docs/issues/3",
            "http://github.com/nurislamtagirov444-wq/hydrac/issues/3",
            REPO + "settings",
            REPO + "issues/3?private=fixture",
        ]
        for url in urls:
            with self.subTest(url=url):
                self.index["tasks"][0]["evidence"][0]["url"] = url
                with self.assertRaises(ValueError):
                    self.render()

    def test_empty_artifact_and_inconsistent_no_visual_are_rejected(self):
        row = self.index["tasks"][0]
        row["visual_status"] = "artifact_link"
        with self.assertRaises(ValueError):
            self.render()
        row["visual_status"] = "no_visual"
        row["visual"] = [{"label": "Артефакт", "url": VISUAL, "kind": "artifact",
                          "availability": "verified_metadata"}]
        with self.assertRaises(ValueError):
            self.render()

    def test_private_audit_material_never_goes_in_public_html(self):
        for marker in ("https://fixture-hq.invalid/private-room-77",
                       "access_token=synthetic-fixture-only-77"):
            with self.subTest(marker=marker):
                try:
                    out = self.render("Общая часть\n" + marker + "\nКонец")
                except ValueError:
                    continue
                self.assertTrue(all(marker not in html for html in out.values()))

    def test_visual_must_be_verified_artifact_not_commit_or_reported(self):
        for kind, url, availability in (
            ("source", REPO + "commit/" + BASE, "verified_metadata"),
            ("artifact", REPO + "commit/" + BASE, "verified_metadata"),
            ("artifact", VISUAL, "reported"),
            ("artifact", REPO + "blob/" + BASE + "/README.md", "verified_metadata"),
        ):
            with self.subTest(kind=kind, availability=availability, url=url):
                self.index["tasks"][0].update(
                    visual_status="artifact_link",
                    visual=[{"label": "Материал", "url": url, "kind": kind,
                             "availability": availability}],
                )
                with self.assertRaises(ValueError):
                    self.render()

    def test_expected_base_and_journal_metadata_are_independent(self):
        with self.assertRaises(TypeError):
            _render_reports(self.journal, self.index, AUDIT)
        with self.assertRaises(ValueError):
            render_reports(self.journal, self.index, AUDIT, expected_base=JOURNAL_REV)
        with self.assertRaises(ValueError):
            render_reports(self.journal, self.index, AUDIT, journal_revision="latest")
        with self.assertRaises(ValueError):
            render_reports(self.journal, self.index, AUDIT, observed_at="2026-02-31T12:00:00Z")
        for html in self.render().values():
            self.assertIn(BASE, html)
            self.assertIn(JOURNAL_REV, html)
            self.assertIn(OBSERVED_AT, html)
        self.index["base_sha"] = JOURNAL_REV
        with self.assertRaises(ValueError):
            self.render()

    def test_render_is_deterministic_and_does_not_modify_inputs(self):
        j0, e0 = copy.deepcopy(self.journal), copy.deepcopy(self.index)
        first = self.render()
        self.assertEqual(first, self.render())
        self.assertEqual(self.journal, j0)
        self.assertEqual(self.index, e0)

    def test_cli_writes_both_expected_files_to_explicit_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "out").mkdir()
            (root / "journal.json").write_text(json.dumps(self.journal), encoding="utf-8")
            (root / "evidence.json").write_text(json.dumps(self.index), encoding="utf-8")
            (root / "audit.md").write_text(AUDIT, encoding="utf-8")
            env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
            cmd = [sys.executable, "-m", "ssfx.final_report", "--journal", "journal.json",
                   "--evidence", "evidence.json", "--audit", "audit.md", "--out-dir", "out",
                   "--expected-base", BASE, "--journal-revision", JOURNAL_REV,
                   "--observed-at", OBSERVED_AT]
            run = subprocess.run(cmd, cwd=root, env=env, capture_output=True,
                                 timeout=20, check=False)
            self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", "replace"))
            self.assertEqual({p.name for p in (root / "out").iterdir()}, OUTPUTS)
            self.assertEqual({p.name for p in root.iterdir()},
                             {"journal.json", "evidence.json", "audit.md", "out"})
            expected = self.render()
            for name in OUTPUTS:
                self.assertEqual((root / "out" / name).read_text(encoding="utf-8"),
                                 expected[name])
            # Both targets must be checked before either is created.
            (root / "out" / FULL).unlink()
            (root / "out" / SHORT).write_text("existing", encoding="utf-8")
            again = subprocess.run(cmd, cwd=root, env=env, capture_output=True,
                                   timeout=20, check=False)
            self.assertNotEqual(again.returncode, 0)
            self.assertFalse((root / "out" / FULL).exists())
            self.assertEqual((root / "out" / SHORT).read_text(encoding="utf-8"), "existing")


if __name__ == "__main__":
    unittest.main()
