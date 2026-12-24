"""P04: OpenCode 2.6.6 offline requests and bounded diagnostics. Python 3.11+."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile


VERSION = "2.6.6"
UPSTREAM = "bd15a6c20e7fc1af357e209f5627f184e644c40c"
ARCHIVE = "opencode-windows-x64.zip"
ARCHIVE_SHA256 = "27c459b7507a9d1c9177130113ddfc030dd2002a6377492a619eb0d8719bed02"
PROFILES = ("fixture-a", "fixture-b")
VERSION_CMD = ("--version",)
PATH_CMD = ("debug", "paths", "db")
EFFORT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", re.ASCII)
MODEL = re.compile(r"openai/[A-Za-z0-9][A-Za-z0-9._-]{0,95}", re.ASCII)
SLOTS = ("home", "config", "cache", "data", "state", "sessions", "work", "tmp", "roaming", "local")


class Denied(ValueError):
    """Public static reason only; never quote process output, paths or supplied secrets."""


def select(alias: str) -> str:
    if alias not in PROFILES:
        raise Denied("unknown_profile")
    return alias


def preview(alias: str, model: str, effort: str) -> dict:
    alias = select(alias)
    if not MODEL.fullmatch(model) or not EFFORT.fullmatch(effort):
        raise Denied("invalid_catalog_selector")
    return {
        "schema": "p04.preview/1", "release_pin": VERSION, "profile": alias,
        "namespace": "p04/" + alias, "mode": "offline_preview",
        "requested": {"model": model, "variant": effort},
        "observed": {"provider_account": None, "model": None, "effort": None, "session": None},
        "cli_options_only": ["run", "--standalone", "--model", model + "#" + effort],
        "dispatchable": False, "reason": "live_authorization_and_catalog_unverified",
        "provider_calls": 0, "can_auto_retry": False, "can_rotate": False,
    }


def layout(scratch: Path, alias: str) -> dict[str, Path]:
    """Internal API: scratch is an exclusively owned NEW temporary directory."""
    root = scratch / select(alias)
    root.mkdir(mode=0o700, exist_ok=False)
    entries = {name: root / name for name in SLOTS}
    for path in entries.values():
        path.mkdir(mode=0o700)
    entries["db"] = entries["sessions"] / "opencode.db"
    return entries


def native_env(paths: dict[str, Path]) -> dict[str, str]:
    # Construct, do not copy, the process environment. No inherited proxy, PATH,
    # API keys, auth override, provider plugin setting or production DB path.
    mapping = {
        "HOME": "home", "USERPROFILE": "home", "XDG_DATA_HOME": "data",
        "XDG_CONFIG_HOME": "config", "XDG_STATE_HOME": "state", "XDG_CACHE_HOME": "cache",
        "TEMP": "tmp", "TMP": "tmp", "TMPDIR": "tmp", "APPDATA": "roaming",
        "LOCALAPPDATA": "local", "OPENCODE_DB": "db",
    }
    out = {k: str(paths[name]) for k, name in mapping.items()}
    if os.name == "nt":
        # The trusted host supplies the actual Windows installation directory.
        systemroot = os.environ.get("SystemRoot")
        if not systemroot or not Path(systemroot).is_absolute():
            raise Denied("system_root_unavailable")
        out["SystemRoot"] = systemroot
    return out


def rehearse() -> dict:
    """Two fake markers, deliberately not OpenCode session files."""
    with tempfile.TemporaryDirectory(prefix="p04-demo-") as tmp:
        spaces = {alias: layout(Path(tmp), alias) for alias in PROFILES}
        for alias, paths in spaces.items():
            (paths["work"] / "fixture-marker.txt").write_text(alias, encoding="ascii")
        route = [PROFILES[0], PROFILES[1], PROFILES[0]]
        readback = [(spaces[a]["work"] / "fixture-marker.txt").read_text(encoding="ascii") for a in route]
        if readback != route or spaces[PROFILES[0]]["db"] == spaces[PROFILES[1]]["db"]:
            raise Denied("fixture_namespace_mismatch")
        return {"schema": "p04.rehearsal/1", "route": readback, "fixture_path_check": "pass",
                "actual_opencode_started": False, "provider_calls": 0,
                "account_isolation_proven": False}


def stage_binary(archive: Path, scratch: Path) -> Path:
    """Use one open handle for digest and ZIP member. No arbitrary extraction."""
    if archive.name != ARCHIVE or not archive.is_file() or archive.is_symlink():
        raise Denied("official_archive_required")
    with archive.open("rb") as src:
        status = os.fstat(src.fileno())
        if not stat.S_ISREG(status.st_mode) or not 1 <= status.st_size <= 160 * 1024**2:
            raise Denied("archive_size_or_type")
        # Make an immutable-to-the-input private copy: the source could be changed
        # while read. The exact staged bytes, not a separately opened path, are checked.
        with tempfile.TemporaryFile(dir=scratch) as staged:
            remaining = status.st_size
            digest = hashlib.sha256()
            while remaining:
                chunk = src.read(min(1024**2, remaining))
                if not chunk:
                    raise Denied("archive_changed")
                digest.update(chunk)
                staged.write(chunk)
                remaining -= len(chunk)
            if src.read(1) or digest.hexdigest() != ARCHIVE_SHA256:
                raise Denied("archive_digest_mismatch")
            staged.seek(0)
            with zipfile.ZipFile(staged) as package:
                matches = [z for z in package.infolist() if z.filename.split("/")[-1] == "opencode.exe"]
                if len(matches) != 1 or not 0 < matches[0].file_size <= 600 * 1024**2:
                    raise Denied("unexpected_executable_member")
                dest = scratch / "opencode.exe"
                with package.open(matches[0]) as inp, dest.open("xb") as out:
                    shutil.copyfileobj(inp, out, length=1024**2)
                return dest


def invoke(exe: Path, argv: tuple[str, ...], paths: dict[str, Path]) -> str:
    if argv not in (VERSION_CMD, PATH_CMD):
        raise Denied("diagnostic_not_allowed")
    try:
        # CLI output is never logged. Pinning the executable and exact command
        # limits this to short path/version output, no provider or interactive I/O.
        run = subprocess.run(
            [str(exe), *argv], shell=False, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=native_env(paths),
            timeout=15, cwd=paths["work"], check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Denied("probe_start_or_timeout") from exc
    if run.returncode or not 0 < len(run.stdout) <= 8192:
        raise Denied("probe_failed")
    try:
        text = run.stdout.decode("utf-8").removesuffix("\n").removesuffix("\r")
    except UnicodeError as exc:
        raise Denied("invalid_probe_output") from exc
    if not text or any(ord(char) < 32 for char in text):
        raise Denied("invalid_probe_output")
    return text


def check_paths(version_output: str, path_output: str, expected_db: Path) -> None:
    if version_output != VERSION:
        raise Denied("version_mismatch")
    if not os.path.isabs(path_output) or os.path.normcase(path_output) != os.path.normcase(str(expected_db)):
        raise Denied("db_selector_mismatch")


def probe(archive: Path) -> dict:
    if sys.platform != "win32" or os.environ.get("PROCESSOR_ARCHITECTURE", "").upper() != "AMD64":
        raise Denied("windows_x64_required")
    with tempfile.TemporaryDirectory(prefix="p04-check-") as tmp:
        scratch = Path(tmp).resolve()
        exe = stage_binary(archive, scratch)
        spaces = {alias: layout(scratch, alias) for alias in PROFILES}
        for alias in (PROFILES[0], PROFILES[1], PROFILES[0]):
            paths = spaces[alias]
            version = invoke(exe, VERSION_CMD, paths)
            if version != VERSION:
                raise Denied("version_mismatch")
            path = invoke(exe, PATH_CMD, paths)
            check_paths(version, path, paths["db"])
        return {"schema": "p04.native-probe/1", "version_observed": VERSION,
                "archive_sha256": ARCHIVE_SHA256, "route": ["fixture-a", "fixture-b", "fixture-a"],
                "db_path_selection_observed": True, "account_isolation_proven": False,
                "session_created": False, "provider_calls_requested": 0,
                "model_observed": None, "effort_observed": None}


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = cli.add_subparsers(dest="action", required=True)
    p = sub.add_parser("preview", allow_abbrev=False)
    p.add_argument("--profile", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--effort", required=True)
    sub.add_parser("rehearse")
    p = sub.add_parser("probe-win", allow_abbrev=False)
    p.add_argument("--archive", required=True, type=Path)
    args = cli.parse_args()
    try:
        if args.action == "preview":
            result = preview(args.profile, args.model, args.effort)
        elif args.action == "rehearse":
            result = rehearse()
        else:
            result = probe(args.archive)
    except Denied as exc:
        print(json.dumps({"error": str(exc), "dispatchable": False}), file=sys.stderr)
        return 2
    except (OSError, zipfile.BadZipFile):
        print('{"error":"local_io_failure","dispatchable":false}', file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
