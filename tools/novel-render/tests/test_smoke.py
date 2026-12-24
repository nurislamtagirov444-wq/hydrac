import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import smoke

GL = 'gl_compatibility'
META = dict(display='X11', driver='opengl3', adapter='llvmpipe', engine='4.8-stable',
            renderer=GL, width=640, height=360)


def line(**changes):
    return smoke.PREFIX + ' ' + json.dumps(dict(META, **changes))


class SmokeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_version_with_warning(self):
        ver = '4.8.stable.official.6b1d9928d'
        self.assertEqual(smoke.version('Fontconfig error\n' + ver + '\n'), ver)
        with self.assertRaises(ValueError):
            smoke.version(ver + '\n' + ver)

    def test_valid_markers(self):
        self.assertEqual(smoke.marker('startup\n' + line(), GL), META)
        log = line(display='Wayland', renderer='mobile', driver='vulkan')
        self.assertEqual(smoke.marker(log, 'mobile')['driver'], 'vulkan')

    def test_malformed_or_multiple(self):
        for log in ('', smoke.PREFIX + ' {', smoke.PREFIX + ' []',
                    line() + '\n' + line(), line() + '\n' + smoke.PREFIX,
                    line()[:-1] + ', "height": 360}'):
            with self.subTest(log=log), self.assertRaises(ValueError):
                smoke.marker(log, GL)

    def test_dummy_and_fallback(self):
        for key, value in [('display', 'headless'), ('display', 'Dummy'),
                           ('driver', 'dummy'), ('driver', 'vulkan'), ('adapter', ''),
                           ('engine', 'unknown'), ('width', True), ('height', 0)]:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                smoke.marker(line(**{key: value}), GL)
        with self.assertRaises(ValueError):
            smoke.marker(line(), 'mobile')

    def test_frame_must_match_and_be_nonblank(self):
        for w, h, ok in [(640, 360, False), (640, 361, True)]:
            with self.assertRaises(ValueError):
                smoke.check_frame(dict(width=w, height=h, nonblank=ok), META, False)
        small = dict(width=32, height=32, nonblank=True)
        with self.assertRaises(ValueError):
            smoke.check_frame(small, small, True)

    def test_scene_containment(self):
        project = self.root / 'demo'
        project.mkdir()
        (project / 'ok.tscn').touch()
        (project / 'bad.scn').touch()
        outside = self.root / 'external.tscn'
        outside.touch()
        (project / 'link.tscn').symlink_to(outside)
        self.assertEqual(smoke.safe_scene(project, 'res://ok.tscn'), 'res://ok.tscn')
        for rel in ('link.tscn', '../external.tscn', 'bad.scn', '/ok.tscn',
                    './ok.tscn', 'missing.tscn', '..\\external.tscn'):
            with self.subTest(rel=rel), self.assertRaises(ValueError):
                smoke.safe_scene(project, 'res://' + rel)

    def test_existing_output(self):
        old = self.root / 'capture.png'
        old.write_bytes(b'old')
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as e:
            smoke.main(['--godot', 'missing', '--output-dir', str(self.root)])
        self.assertEqual(e.exception.code, 2)
        self.assertEqual(old.read_bytes(), b'old')

    def test_missing_executable(self):
        out = self.root / 'out'
        with contextlib.redirect_stdout(io.StringIO()):
            rc = smoke.main(['--godot', str(self.root / 'absent'), '--output-dir', str(out)])
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads((out / 'result.json').read_text())['status'], 'FAIL')

    def test_process_failure(self):
        codes = {}
        with self.assertRaisesRegex(RuntimeError, 'exit 9'):
            smoke.run_logged([sys.executable, '-c', 'raise SystemExit(9)'], self.root,
                             self.root / 'failed', None, 3, codes)
        self.assertEqual(codes, {'failed': 9})

    def test_timeout(self):
        codes = {}
        with self.assertRaisesRegex(RuntimeError, 'timed out'):
            smoke.run_logged([sys.executable, '-c', 'import time; time.sleep(5)'],
                             self.root, self.root / 'slow', None, 0.2, codes)
        self.assertLess(codes['slow'], 0)
