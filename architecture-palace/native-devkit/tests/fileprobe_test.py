"""Fileprobe acceptance suite. Stdlib only; no downloads."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

LIMIT = 1024 * 1024

def fnv1a32(payload):
    value = 0x811C9DC5
    for byte in payload:
        value = ((value ^ byte) * 0x01000193) & 0xFFFFFFFF
    return value

class ReferenceVectors(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(fnv1a32(b""), 0x811C9DC5)

    def test_ascii_foobar(self):
        self.assertEqual(fnv1a32(b"foobar"), 0xBF9CF968)

    def test_ascii_hello(self):
        self.assertEqual(fnv1a32(b"hello"), 0x4F9F2CAB)

class CliTests(unittest.TestCase):
    executable = None
    workdir = None

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="probe-", dir=self.workdir)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def invoke(self, *args):
        return subprocess.run(
            [str(self.executable), *map(str, args)],
            cwd=self.root, stdin=subprocess.DEVNULL,
            capture_output=True, timeout=5, check=False,
        )

    def assert_error(self, result, code):
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertTrue(result.stderr)

    def assert_success(self, payload, name="fixture.bin"):
        fixture = self.root / name
        fixture.write_bytes(payload)
        first = self.invoke(fixture)
        second = self.invoke(fixture)
        expected = f"bytes={len(payload)}\nfnv1a32={fnv1a32(payload):08x}\n".encode("ascii")
        for result in (first, second):
            self.assertEqual(result.returncode, 0, result.stderr)
            # Windows CRT may emit CRLF.
            self.assertEqual(result.stdout.replace(b"\r\n", b"\n"), expected)
            self.assertEqual(result.stderr, b"")
        # No writes or side artifacts.
        self.assertEqual(fixture.read_bytes(), payload)
        self.assertEqual(list(self.root.iterdir()), [fixture])

    def test_no_argument(self):
        self.assert_error(self.invoke(), 2)

    def test_extra_argument(self):
        self.assert_error(self.invoke("a.bin", "b.bin"), 2)

    def test_missing(self):
        self.assert_error(self.invoke(self.root / "missing.bin"), 3)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_directory(self):
        self.assert_error(self.invoke(self.root), 3)

    def test_empty(self):
        self.assert_success(b"")

    def test_ascii(self):
        self.assert_success(b"foobar")

    def test_binary(self):
        self.assert_success(bytes(range(256)) + b"\x00\xff\r\n")

    def test_relative_path(self):
        p = self.root / "a.bin"
        p.write_bytes(b"hello")
        result = self.invoke("a.bin")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.replace(b"\r\n", b"\n"),
                         b"bytes=5\nfnv1a32=4f9f2cab\n")

    def test_unicode_spaces(self):
        self.assert_success(b"abc", "fixture space \u03a9.bin")

    def test_limit_exact(self):
        self.assert_success(b"\xa5" * LIMIT)

    def test_over_limit(self):
        fixture = self.root / "large.bin"
        fixture.write_bytes(b"x" * (LIMIT + 1))
        self.assert_error(self.invoke(fixture), 4)
        self.assertEqual(fixture.stat().st_size, LIMIT + 1)

    @unittest.skipIf(os.name == "nt", "Windows symlink creation can require privileges")
    def test_final_symlink(self):
        fixture = self.root / "file.bin"
        fixture.write_bytes(b"safe")
        link = self.root / "link.bin"
        link.symlink_to(fixture)
        self.assert_error(self.invoke(link), 3)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX FIFO test only")
    def test_fifo_nonblocking(self):
        fifo = self.root / "fifo"
        os.mkfifo(fifo)
        self.assert_error(self.invoke(fifo), 3)

    @unittest.skipUnless(os.name == "nt", "Windows path filter")
    def test_windows_special_paths(self):
        for path in (r"\\.\pipe\fileprobe-test", r"\\?\C:\fileprobe-test",
                     r"\\localhost\nonexistent\file", "NUL", "COM1",
                     "file.bin:hidden"):
            with self.subTest(path=path):
                self.assert_error(self.invoke(path), 3)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reference-only", action="store_true")
    parser.add_argument("--exe", type=Path)
    parser.add_argument("--workdir", type=Path)
    args = parser.parse_args()
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ReferenceVectors)
    if args.reference_only:
        if args.exe or args.workdir:
            parser.error("--reference-only is separate from CLI execution")
        print("REFERENCE ONLY: executable is NOT tested.", flush=True)
    else:
        if not args.exe or not args.workdir:
            parser.error("provide both --exe and --workdir")
        CliTests.executable = args.exe.resolve(strict=True)
        if not CliTests.executable.is_file():
            parser.error("--exe must be a regular file")
        CliTests.workdir = args.workdir.resolve(strict=True)
        if not CliTests.workdir.is_dir():
            parser.error("--workdir must exist")
        suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(CliTests))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1

if __name__ == "__main__":
    raise SystemExit(main())
