"""Host-local fixtures only; no real pipes, devices, remote hosts, or account calls."""
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import skill_guard as g


class LocalStagingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.file = self.root / "fixture.json"
        self.file.write_bytes(b'{"fixture":true}')

    def test_exact_regular_file_and_empty(self):
        self.assertEqual(g.read_limited(self.file), b'{"fixture":true}')
        self.file.write_bytes(b"")
        self.assertEqual(g.read_limited(str(self.file)), b"")

    def test_exact_limit_oversize_and_directory(self):
        self.file.write_bytes(b"x" * g.MAX_INPUT)
        self.assertEqual(len(g.read_limited(self.file)), g.MAX_INPUT)
        self.file.write_bytes(b"x" * (g.MAX_INPUT + 1))
        with patch.object(g.os, "open") as opening:
            with self.assertRaisesRegex(g.Reject, "^not-regular-or-oversize$"):
                g.read_limited(self.file)
            with self.assertRaisesRegex(g.Reject, "^not-regular-or-oversize$"):
                g.read_limited(self.root)
            opening.assert_not_called()

    def test_final_symlink_denied_before_open(self):
        link = self.root / "link.json"
        try:
            link.symlink_to(self.file)
        except (OSError, NotImplementedError):
            self.skipTest("local symlink creation unavailable")
        with patch.object(g.os, "open") as opening:
            with self.assertRaisesRegex(g.Reject, "^not-regular-or-oversize$"):
                g.read_limited(link)
            opening.assert_not_called()

    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX FIFO test only")
    def test_fifo_denied_before_open(self):
        node = self.root / "pipe"
        os.mkfifo(node)
        with patch.object(g.os, "open") as opening:
            with self.assertRaisesRegex(g.Reject, "^not-regular-or-oversize$"):
                g.read_limited(node)
            opening.assert_not_called()

    def test_reparse_attribute_denied_before_open(self):
        # Synthetic lstat result: regular mode alone is not sufficient.
        class Reparse:
            st_mode = stat.S_IFREG
            st_size = 1
            st_file_attributes = 0x400
        with patch.object(g.os, "lstat", return_value=Reparse()):
            with patch.object(g.os, "open") as opening:
                with self.assertRaisesRegex(g.Reject, "^not-regular-or-oversize$"):
                    g.read_limited(self.file)
                opening.assert_not_called()

    def test_windows_lexical_path_rejections_all_hosts(self):
        cases = [
            r"\\localhost\never-contact\fixture.json",
            r"//localhost/never-contact/fixture.json",
            r"\\.\pipe\fixture", r"\\?\C:\fixture.json",
            r"\??\C:\fixture.json", r"\fixture.json",
            r"C:fixture.json", r"C:\stage\fixture.json:stream",
            r"C:\stage\NUL", r"stage\con.txt", r"stage\AUX .txt",
            r"stage\LPT2", "stage\\COM\u00b9.json",
            r"stage\file.json.", r"stage\file.json ",
            r"C:\stage\..\fixture.json", "https://example.invalid/x",
            "file:///C:/fixture.json", "file\x00.json",
            "stage\\bad|name.json", ""
        ]
        for value in cases:
            with self.subTest(value=value):
                with self.assertRaisesRegex(g.Reject, "^unsafe-local-path$"):
                    g.local_path(value, windows=True)
        for value in (r"C:\stage\fixture.json", "stage/fixture.json", "fixture.json"):
            self.assertEqual(g.local_path(value, windows=True), value)

    def test_host_invalid_paths_rejected_before_io(self):
        for value in ("//localhost/never-contact/fixture.json", r"\\.\pipe\fixture",
                      "https://example.invalid/fixture.json", "file\x00.json",
                      "../fixture.json"):
            with self.subTest(value=value):
                with patch.object(g.os, "lstat") as inspecting:
                    with patch.object(g.os, "open") as opening:
                        with self.assertRaisesRegex(g.Reject, "^unsafe-local-path$"):
                            g.read_limited(value)
                        inspecting.assert_not_called()
                        opening.assert_not_called()

    def test_replacement_same_size_detected_after_open(self):
        original_open = os.open
        alternate = self.root / "replacement.json"
        alternate.write_bytes(b"X" * self.file.stat().st_size)
        # Controlled fixture replacement at the open boundary; no external file.
        def redirected(_path, flags):
            return original_open(alternate, flags)
        with patch.object(g.os, "open", side_effect=redirected):
            with self.assertRaisesRegex(g.Reject, "^file-changed$"):
                g.read_limited(self.file)

    def test_size_changed_before_open(self):
        original_open = os.open
        def grew(path, flags):
            self.file.write_bytes(b"longer" * 10)
            return original_open(path, flags)
        with patch.object(g.os, "open", side_effect=grew):
            with self.assertRaisesRegex(g.Reject, "^file-changed$"):
                g.read_limited(self.file)

    def test_read_budget_includes_at_most_one_extra_byte(self):
        self.file.write_bytes(b"x" * g.MAX_INPUT)
        total = 0
        def fake_read(_fd, count):
            nonlocal total
            total += count
            self.assertLessEqual(total, g.MAX_INPUT + 1)
            return b"x" * count
        with patch.object(g.os, "read", side_effect=fake_read):
            with self.assertRaisesRegex(g.Reject, "^size$"):
                g.read_limited(self.file)
        self.assertEqual(total, g.MAX_INPUT + 1)

    def test_missing_path_has_no_raw_path_in_error(self):
        missing = self.root / "private-placeholder-never-print.json"
        with self.assertRaisesRegex(g.Reject, "^input-unavailable$"):
            g.read_limited(missing)


if __name__ == "__main__":
    unittest.main()
