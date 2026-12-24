"""Capture a real Linux Godot viewport from a trusted project."""
import argparse
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import subprocess
import tempfile
import time

from pixel_stats import inspect_png

ROOT = Path(__file__).resolve().parent
PREFIX = 'NOVEL_RENDER_CAPTURE'
DRIVERS = {'gl_compatibility': ('opengl3', 'opengl3_es', 'opengl3_angle'),
           'mobile': ('vulkan',)}
LIMIT = 2 * 1024 * 1024


def distinct(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('duplicate marker key')
    return obj


def marker(log, wanted):
    rows = [line.strip() for line in log.splitlines() if line.strip().startswith(PREFIX)]
    if len(rows) != 1 or not rows[0].startswith(PREFIX + ' '):
        raise ValueError('expected one capture marker')
    m = json.loads(rows[0][len(PREFIX):], object_pairs_hook=distinct)
    if type(m) is not dict or m.get('renderer') != wanted or wanted not in DRIVERS:
        raise ValueError('effective renderer mismatch')
    for key in ('adapter', 'engine', 'display', 'driver'):
        v = m.get(key)
        if type(v) is not str or not v.isprintable() or v.strip().lower() in (
                '', 'dummy', 'headless', 'null', 'unknown'):
            raise ValueError('invalid ' + key)
    if m['display'].lower() not in ('x11', 'wayland') or m['driver'] not in DRIVERS[wanted]:
        raise ValueError('unsupported display or driver')
    if not re.match(r'^4\.\d+\b', m['engine']):
        raise ValueError('invalid engine version')
    for key in ('width', 'height'):
        if type(m.get(key)) is not int or m[key] <= 0:
            raise ValueError('invalid dimensions')
    return m


def version(log):
    versions = [s.strip() for s in log.splitlines()
                if re.fullmatch(r'4\.\d+(?:\.[\w+-]+)+', s.strip())]
    if len(versions) != 1:
        raise ValueError('expected one Godot 4 version')
    return versions[0]


def run_logged(argv, cwd, dest, env, seconds, history):
    deadline = time.monotonic() + seconds
    history[dest.name] = None
    with dest.open('xb') as log:
        p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             start_new_session=True)
        try:
            with p.stdout:
                while True:
                    left = deadline - time.monotonic()
                    if left <= 0 or not select.select([p.stdout], [], [], left)[0]:
                        raise RuntimeError(dest.name + ' timed out')
                    block = os.read(p.stdout.fileno(), 65536)
                    if not block:
                        break
                    if log.tell() + len(block) > LIMIT:
                        raise RuntimeError(dest.name + ' log limit exceeded')
                    log.write(block)
                p.wait(timeout=max(0, deadline - time.monotonic()))
        finally:
            if p.returncode is None:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            history[dest.name] = p.wait(timeout=5)
    if p.returncode:
        raise RuntimeError(f'{dest.name} exit {p.returncode}')
    return dest.read_text(encoding='utf-8', errors='replace')


def safe_scene(project, scene):
    rel = scene[6:]
    if (not scene.startswith('res://') or not rel.endswith('.tscn')
            or any(s in ('', '.', '..') for s in rel.split('/'))
            or any(c in rel for c in '\\:\x00')):
        raise ValueError('expected a project-local res:// scene')
    path = (project / rel).resolve()
    if not path.is_relative_to(project.resolve()) or path.suffix != '.tscn' or not path.is_file():
        raise ValueError('scene missing or outside project')
    return scene


def check_frame(stats, meta, fixture):
    dims = stats['width'], stats['height']
    if dims != (meta['width'], meta['height']) or (fixture and dims != (640, 360)):
        raise ValueError('PNG dimensions mismatch')
    if not stats['nonblank']:
        raise ValueError('blank or negligible variation')


def capture(a, out, report, temp):
    exe = shutil.which(a.godot)
    if not exe:
        raise ValueError('Godot executable not found')
    exe = str(Path(exe).absolute())
    project = a.project
    script = ROOT / 'capture.gd'
    if project is None:
        project = temp / 'fixture'
        project.mkdir()
        for name in ('project.godot', 'smoke.tscn'):
            shutil.copyfile(ROOT / 'fixture' / name, project / name)
        script = Path(shutil.copyfile(script, project / 'capture.gd'))
    scene = safe_scene(project, a.scene or 'res://smoke.tscn')
    env = dict(os.environ, TMPDIR=str(temp), XDG_CACHE_HOME=str(temp / 'cache'),
               XDG_DATA_HOME=str(temp / 'data'), XDG_CONFIG_HOME=str(temp / 'config'))
    history = report['exit_codes']
    log = run_logged([exe, '--version'], project, out / 'version.log', env, 8, history)
    report['engine_version'] = version(log)
    cmd = [exe, '--path', str(project), '--script', str(script), '--audio-driver', 'Dummy',
           '--rendering-method', a.renderer, '--windowed']
    if a.project is None:
        cmd += ['--resolution', '640x360']
    if a.xvfb:
        runner = shutil.which('xvfb-run')
        if not runner or not shutil.which('Xvfb'):
            raise ValueError('missing xvfb-run or Xvfb')
        cmd = [str(Path(runner).absolute()), '-a'] + cmd + ['--display-driver', 'x11']
    png = out / 'capture.png'
    if os.path.lexists(png):
        raise ValueError('stale output')
    cmd += ['--', '--scene', scene, '--output', str(png)]
    log = run_logged(cmd, project, out / 'capture.log', env, a.timeout, history)
    meta = report['capture'] = marker(log, a.renderer)
    if a.xvfb and meta['display'].lower() != 'x11':
        raise ValueError('expected X11 for Xvfb')
    if not png.is_file() or png.is_symlink():
        raise ValueError('missing or linked PNG')
    stats = report['pixels'] = inspect_png(png)
    check_frame(stats, meta, a.project is None)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--godot', required=True)
    ap.add_argument('--renderer', choices=DRIVERS, default='gl_compatibility')
    ap.add_argument('--output-dir', type=Path, required=True)
    ap.add_argument('--project', type=Path)
    ap.add_argument('--scene')
    ap.add_argument('--timeout', type=int, default=30)
    ap.add_argument('--xvfb', action='store_true')
    a = ap.parse_args(argv)
    if not 1 <= a.timeout <= 120 or (a.project is None) != (a.scene is None) or a.scene == '':
        ap.error('timeout 1..120, supply --project and --scene together')
    out = a.output_dir.absolute()
    if a.project:
        a.project = a.project.resolve()
        if not (a.project / 'project.godot').is_file() or out.resolve().is_relative_to(a.project):
            ap.error('require project.godot and output outside project')
    try:
        out.mkdir(mode=0o700, exist_ok=False)
    except OSError as exc:
        ap.error('cannot create fresh output directory: ' + exc.strerror)
    report = dict(status='FAIL', requested_renderer=a.renderer, exit_codes={})
    try:
        with tempfile.TemporaryDirectory(prefix='novel-render-') as tmp:
            capture(a, out, report, Path(tmp).resolve())
        report['status'] = 'PASS'
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        report['error'] = str(exc)
    text = json.dumps(report, sort_keys=True)
    (out / 'result.json').write_text(text + '\n', encoding='utf-8')
    print(text)
    return 0 if report['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
