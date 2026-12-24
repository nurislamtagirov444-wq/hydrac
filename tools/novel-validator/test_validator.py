import errno
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import validator as v

D = "data/dialogue.json"
M = "data/assets.json"
A = "art/room.bin"
SCRIPT = Path(__file__).resolve().with_name("validator.py")
KEYS = ("intro", "listen", "shelter", "win_listen", "win_shelter", "loss")


class ValidatorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "root"
        (self.root / "data").mkdir(parents=True)
        (self.root / "art").mkdir()
        (self.root / A).write_bytes(b"\xff")
        self.lines = {k: [{"speaker": "Голос", "text": "Тест", "extra": 1}]
                      for k in KEYS}
        self.asset = dict(path=A, license="sample", source_url="https://example.invalid/a")
        self.write(D, self.lines)
        self.write(M, {"assets": [self.asset]})

    def write(self, name, obj):
        (self.root / name).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")

    def errors(self, d=D, m=M):
        return v.validate(self.root, d, m)

    def cli(self, *extra):
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--root", str(self.root),
             "--dialogue", D, "--manifest", M, *extra],
            cwd=self.base, capture_output=True, text=True, timeout=10)

    def test_valid_offline_metadata_only(self):
        opened = []
        original = Path.open

        def track(path, *args, **kwargs):
            opened.append(path)
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", track), patch.object(socket, "getaddrinfo") as dns, \
                patch.object(socket.socket, "connect") as connect:
            self.assertEqual(self.errors(), [])
            self.assertEqual(opened, [self.root / D, self.root / M])
            dns.assert_not_called()
            connect.assert_not_called()

    def test_six_branches(self):
        for key in KEYS:
            rest = self.lines.copy()
            del rest[key]
            self.write(D, rest)
            self.assertTrue(self.errors()[0].startswith(key + ":"))
            for value in ([], None, {}, "text", [1], [{}],
                          [{"speaker": "\t", "text": "x"}],
                          [{"speaker": "x", "text": " "}],
                          [{"speaker": False, "text": 1}]):
                with self.subTest(key=key, value=value):
                    self.write(D, {**rest, key: value})
                    self.assertTrue(self.errors()[0].startswith(key))

    def test_strict_json_both_inputs(self):
        for name in (D, M):
            path = self.root / name
            good = path.read_bytes()
            for bad in (b"{", b"\xff", b"[]", b"null", b"{}", b"[" * 2000,
                        b'{"a":1,"a":2}', b'{"a":{"b":1,"\\u0062":2}}',
                        b'{"a":"\\ud800"}', b"NaN", b"Infinity", b"-Infinity",
                        b"1e999", b"9" * 400):
                with self.subTest(name=name, bad=bad[:20]):
                    data = good[:-1] + b',"extra":' + bad + b"}"
                    if bad in (b"[]", b"null", b"{}"):
                        data = bad
                    path.write_bytes(data)
                    errors = self.errors()
                    self.assertTrue(errors)
                    if bad != b"{}":
                        self.assertIn("JSON", errors[0])
            path.write_bytes(good)

    def test_size_limit(self):
        path = self.root / D
        data = path.read_bytes().ljust(1 << 20)
        path.write_bytes(data)
        self.assertFalse(self.errors())
        path.write_bytes(data + b" ")
        self.assertIn("JSON", self.errors()[0])

    def test_manifest_schema(self):
        for obj in ({}, {"assets": []}, {"assets": {}}, {"assets": [None]},
                    {"assets": [{}]}, {"assets": [dict(self.asset, license=False)]},
                    {"assets": [dict(self.asset, path=23)]}):
            self.write(M, obj)
            self.assertTrue(self.errors())

    def test_urls(self):
        for url in ("HTTP://localhost:8080", "https://[::1]/test",
                    "https://пример.рф/тест?q=%20", "https://example.invalid:443/a"):
            self.assertTrue(v.valid_url(url), url)
        for url in (None, 1, "", "//x", "ftp://host", "https:///nohost",
                    "https://user@host", "https://:pass@host", "http://@host",
                    "http://x:", "http://x:-1", "http://x:65536", "http://x:bad",
                    "http://x/a b", "http://x\\y", "\nhttp://x", "http://x/\x7f",
                    "http://x/\u202e", "http://[::1]bad", "https://[broken",
                    "https://a..b", "http://-host", "http://x/%zz"):
            self.assertFalse(v.valid_url(url), url)

    def test_portable_paths_and_missing_files(self):
        (self.base / "outside").write_bytes((self.root / D).read_bytes())
        for part in ("con.txt", "LPT¹.bin", "NUL .x", "a.", "a ", "x:y", "x\\y",
                     "a\x7f", "x|y", "x*y", "x?y", 'x"y', "x<y", "x>y"):
            if os.name == "posix":
                (self.root / part).write_bytes(b"x")
            self.write(M, {"assets": [dict(self.asset, path=part)]})
            self.assertIn("assets[0].path", self.errors()[0])
        for name in ("../outside", str(self.root / A), "C:/x", "\\\\host\\share",
                     "art//room.bin", "./" + A, "art/../" + A, "", "art", "missing"):
            self.write(M, {"assets": [dict(self.asset, path=name)]})
            self.assertIn("assets[0].path", self.errors()[0])
        self.write(M, {"assets": [self.asset]})
        for name in ("../outside", str(self.root / D), "./" + D, "data", "missing"):
            self.assertIn("dialogue:", self.errors(d=name)[0])
        self.assertIn("manifest:", self.errors(m="data//assets.json")[0])
        self.assertTrue(v.validate(self.root / A, D, M))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFO unsupported")
    def test_fifo(self):
        os.mkfifo(self.root / "pipe")
        self.assertIn("dialogue:", self.errors(d="pipe")[0])
        self.write(M, {"assets": [dict(self.asset, path="pipe")]})
        self.assertIn("assets[0].path", self.errors()[0])

    def test_symlinks(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "x").write_bytes((self.root / D).read_bytes())
        try:
            (self.root / "escape").symlink_to(outside, target_is_directory=True)
            (self.root / "link").symlink_to(outside / "x")
            (self.root / "inside").symlink_to(self.root / A)
        except NotImplementedError:
            self.skipTest("symlinks unsupported")
        except OSError as exc:
            if exc.errno in (errno.ENOSYS, errno.EOPNOTSUPP) or getattr(exc, "winerror", 0) == 1314:
                self.skipTest("symlinks unavailable")
            raise
        for name in ("escape/x", "link", "inside"):
            self.write(M, {"assets": [dict(self.asset, path=name)]})
            self.assertIn("assets[0].path", self.errors()[0])
            self.assertIn("dialogue: invalid,", self.errors(d=name)[0])

    def test_aliases_and_hardlinks(self):
        for first, second in ((A, A), (A, "art/ROOM.bin"), ("é", "e\u0301"),
                              ("Straße", "STRASSE")):
            for name in (first, second):
                (self.root / name).touch()
            self.write(M, {"assets": [dict(self.asset, path=p) for p in (first, second)]})
            self.assertIn("assets[1].path", self.errors()[0])
        if (self.root / A).stat().st_ino:
            os.link(self.root / A, self.root / "alias")
            self.write(M, {"assets": [self.asset, dict(self.asset, path="alias")]})
            self.assertIn("assets[1].path", self.errors()[0])

    def test_cli_order_redaction_and_no_writes(self):
        def snapshot():
            return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.root.rglob("*")
                    if p.is_file()}

        before = snapshot()
        good = self.cli()
        self.assertEqual((good.returncode, good.stdout, good.stderr), (0, "", ""))
        self.assertEqual(snapshot(), before)
        self.write(D, {**self.lines, "intro": [{}]})
        self.write(M, {"assets": [dict(path="../SECRET", license=" ",
                                       source_url="https://u:SECRET@host/SECRET")]})
        before = snapshot()
        one, two = self.cli(), self.cli()
        self.assertEqual((one.returncode, two.returncode, one.stdout), (1, 1, ""))
        self.assertEqual(one.stderr, two.stderr)
        self.assertNotIn("SECRET", one.stderr)
        self.assertNotIn(str(self.root), one.stderr)
        self.assertEqual([s.split(":")[0] for s in one.stderr.splitlines()],
                         ["intro[0].speaker", "intro[0].text", "assets[0].path",
                          "assets[0].license", "assets[0].source_url"])
        self.assertEqual(snapshot(), before)
        bad = self.cli("--SECRET")
        self.assertEqual(bad.returncode, 2)
        self.assertNotIn("SECRET", bad.stderr)


if __name__ == "__main__":
    unittest.main()
