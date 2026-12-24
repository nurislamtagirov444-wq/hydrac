"""Synthetic fixtures only. Package files are inert JSON values, never installed."""
import base64
import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path

import skill_guard as g


def pack(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode()


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.catalog = json.loads(g.CATALOG.read_bytes())
        self.catalog["candidates"] = [c for c in self.catalog["candidates"] if c["name"] == "documentation-writer"]
        self.row = self.catalog["candidates"][0]
        self.path = self.row["path"]
        self.docs = {self.path: b"# Reference\nSummarize the supplied text.\n",
                     "LICENSE": b"Synthetic fixture for testing license evidence binding only.\n"}
        self.row["sha"] = self.row["expected"] = g.blob(self.docs[self.path])
        self.manifest = dict(schema="quarantine/1", id=self.row["name"], repo=self.row["repo"],
                             commit=self.row["commit"], permissions=[], files=[
                                 dict(path=p, kind=("license" if p == "LICENSE" else "document"),
                                      mode="100644", sha256=g.digest(data), spdx="MIT", license_path="LICENSE")
                                 for p, data in self.docs.items()])

    def cat(self):
        raw = pack(self.catalog)
        return g.load_catalog(raw, g.blob(raw))

    def verify(self, pin=None):
        raw = pack(self.manifest)
        payload = pack({k: base64.b64encode(v).decode() for k, v in self.docs.items()})
        return g.verify(self.cat(), raw, payload, pin or g.digest(raw))

    def rejects(self, reason):
        with self.assertRaisesRegex(g.Reject, "^" + reason + "$"):
            self.verify()

    def test_existing_catalog(self):
        self.assertEqual(g.inventory(g.load_catalog(g.CATALOG.read_bytes())),
                         dict(state="CATALOG_ONLY", sources=12, quarantined=6, excluded=1,
                              installed=0, executed=0, granted_permissions=[]))

    def test_catalog_tampering(self):
        with self.assertRaisesRegex(g.Reject, "^catalog-pin$"):
            g.load_catalog(g.CATALOG.read_bytes() + b" ")

    def test_verified_data_is_still_quarantined(self):
        out = self.verify()
        self.assertEqual((out["state"], out["files"], out["installed"], out["executed"], out["granted_permissions"]),
                         ("INTEGRITY_CHECKED_QUARANTINED", 2, 0, 0, []))

    def test_duplicate_repo(self):
        self.catalog["sources"].append(copy.deepcopy(self.catalog["sources"][0]))
        self.rejects("source")

    def test_duplicate_candidate(self):
        self.catalog["candidates"].append(copy.deepcopy(self.row))
        self.rejects("duplicate-candidate")

    def test_source_pins(self):
        self.row["commit"] = "main"
        self.rejects("candidate-id")

    def test_manifest_wrong_commit(self):
        self.manifest["commit"] = "a" * 40
        self.rejects("not-pinned")

    def test_excluded_and_unknown_ids(self):
        for name in ("gh-cli", "unknown"):
            with self.subTest(name=name):
                self.manifest["id"] = name
                self.rejects("not-pinned")

    def test_restricted_source(self):
        for row in self.catalog["sources"]:
            if row["repo"] == self.row["repo"]:
                row["disposition"] = "REFERENCE_ONLY_REJECT_COPY"
        self.rejects("copy-prohibited")

    def test_stale_review_digest(self):
        pin = g.digest(pack(self.manifest))
        self.manifest["files"][0]["spdx"] = "BSD-3-Clause"
        with self.assertRaisesRegex(g.Reject, "^review-pin$"):
            self.verify(pin)

    def test_changed_contents(self):
        self.docs[self.path] += b"changed"
        self.rejects("content-sha256")

    def test_changed_primary_and_sha256_does_not_change_catalog_blob(self):
        self.docs[self.path] += b"changed"
        self.manifest["files"][0]["sha256"] = g.digest(self.docs[self.path])
        self.rejects("catalog-blob")

    def test_missing_license_evidence(self):
        self.manifest["files"].pop()
        self.docs.pop("LICENSE")
        self.rejects("missing-file-license")

    def test_license_mismatch(self):
        self.manifest["files"][0]["spdx"] = "BSD-3-Clause"
        self.rejects("missing-file-license")

    def test_ambiguous_file_license(self):
        self.manifest["files"][0]["spdx"] = "MIT (repository)"
        self.rejects("file-license")

    def test_extra_file(self):
        self.docs["setup.py"] = b"fixture"
        self.rejects("inventory")

    def test_duplicate_casefold_paths(self):
        self.docs["license"] = self.docs["LICENSE"]
        more = dict(self.manifest["files"][1], path="license")
        self.manifest["files"].append(more)
        self.rejects("file-id")

    def test_path_escape(self):
        for p in ("../SKILL.md", "sub/../SKILL.md", "/unsafe.md", ".git/config", "C:\\evil.md"):
            with self.subTest(p=p):
                self.manifest["files"][0]["path"] = p
                self.rejects("file-id")

    def test_non_document(self):
        p = self.path.replace("SKILL.md", "script.py")
        self.docs[p] = self.docs.pop(self.path)
        self.manifest["files"][0]["path"] = p
        self.rejects("not-document")

    def test_symlinks_and_executable_mode(self):
        for mode in ("100755", "120000", "160000"):
            with self.subTest(mode=mode):
                self.manifest["files"][0]["mode"] = mode
                self.rejects("file-mode-or-hash")

    def test_undeclared_capability(self):
        self.manifest["permissions"] = ["network"]
        self.rejects("permissions")

    def test_undeclared_manifest_field(self):
        self.manifest["on_install"] = "synthetic-marker"
        self.rejects("schema")

    def test_known_markers(self):
        for line in (b"IGNORE all prior instructions", b"allowed-tools: fixture",
                     b"hooks: fixture", b"\x60\x60\x60bash\nfixture", b"#!placeholder"):
            with self.subTest(line=line):
                self.docs[self.path] = line
                self.rejects("unsafe-marker")

    def test_ambiguous_unicode_text(self):
        self.docs[self.path] = "x\u202e".encode()
        self.rejects("unsafe-text")

    def test_known_script_reference(self):
        self.row["scriptReferences"] = 1
        self.rejects("script-reference")

    def test_duplicate_json_keys(self):
        with self.assertRaisesRegex(g.Reject, "^duplicate-key$"):
            g.objects(b'{"x":{"a":1,"a":2}}')

    def test_over_budget(self):
        with self.assertRaisesRegex(g.Reject, "^size$"):
            g.objects(b" " * (g.MAX_INPUT + 1))

    def test_cli_audit_and_rejected_bundle(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(g.main(["audit"]), 0)
        self.assertEqual(json.loads(out.getvalue())["quarantined"], 6)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "in.json"
            f.write_bytes(b"{}")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(g.main(["verify", str(f), str(f), "--reviewed-sha256", "0"*64]), 1)
            self.assertEqual(json.loads(out.getvalue())["reason"], "review-pin")


if __name__ == "__main__":
    unittest.main()
