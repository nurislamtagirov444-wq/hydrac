"""Test-only reproducible package of exact public Relay fixture source.

All archive, manifest, extracted source, and synthetic DB files live only in
TemporaryDirectory. No checkout mutation, install, upload, network, credentials,
or actual account. This is intentionally NOT a general ZIP extraction tool.
"""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
from contextlib import closing
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile


ROOT = Path(__file__).resolve().parents[1]
BASE = "4cd80e066011aa7ba745573c93b9ef5d729f2d0c"
PROFILE = "relay-readonly-fixture-v1"
MODULE = "ssfx.relay_vnext.stdio_fixture_launcher"
MANIFEST_NAME = "MANIFEST.json"
TIMEOUT = 15
FIXED_DATE = (1980, 1, 1, 0, 0, 0)
MODE = stat.S_IFREG | 0o644
SCOPE = {"project": "relay-demo", "queue": "local"}
META = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientCapabilities": {}}
# path, exact byte length, git blob SHA-1, content SHA-256 at BASE.
PINNED = (
    ("ssfx/__init__.py", 40,
     "4cc10cb19ff2c7e06ce6af04c95e7d948fda65f3",
     "246f1b24012ba5e30528fd9b94b5c2b27dfebcb6582667a0a5ed680d41093053"),
    ("ssfx/coordination.py", 13451,
     "42874e5bd23531d41dd1a10c437b8d9365bbab1d",
     "63dc22652c9b4893f12580d6b50d66f6da8d76f9113fc34161c721a8a83ec283"),
    ("ssfx/task_protocol.py", 9214,
     "ed04487b971312625ed631acd78f6e7594be215f",
     "b8850211d1562b4feccc68f6442a0594a594de4881d66b70089e65f50b8537c3"),
    ("ssfx/relay_vnext/__init__.py", 104,
     "b9701f1cbc6eeb7f2a03cdc6b42cae695231bc7d",
     "94f2ee0a026b6258dc7c87d87e0f8da3e96aa63160282c9c594f6583d562f6be"),
    ("ssfx/relay_vnext/mcp.py", 19238,
     "f0a0831d5df1775da98319e4e6f970222645e131",
     "0938f0374af709990d655c70637bdc50a7a0f48e21485c0b645081a450e65741"),
    ("ssfx/relay_vnext/results.py", 9119,
     "61904f2c59ba6533ee6c99585c0dd73150e3780c",
     "8908ea85a82cab255495bb8e0ad131e8b79a8b3324ba073a6502b571a5118f16"),
    ("ssfx/relay_vnext/security.py", 5964,
     "8934615aba6606ec09b5ebd4fe639a53c3a4d112",
     "7a0da73a8930331b731fa31113e06a0b994e9aa584fa248699599fc8993baf8e"),
    ("ssfx/relay_vnext/service.py", 18945,
     "8fc216c7fe8d0588bd750e41fe89fc5183696a60",
     "bc06b5988821e89737fc70449761182bcfa7bef52841881b2923549ef81c1609"),
    ("ssfx/relay_vnext/stdio_fixture.py", 8160,
     "c029267220444dcfca8449655262705a5ef23c0e",
     "fe1a11d878ed47066f7487fbd68163341ddf42a553ca0e17fccfd505157cfcd7"),
    ("ssfx/relay_vnext/stdio_fixture_launcher.py", 11262,
     "5af6f1cfbadecbbd2e182bd5a7c0090aeb595396",
     "66a1c36a42ed5e86469dc0303506c67787f99ba7066de53f8b9ad4c3702399ee"),
    ("ssfx/relay_vnext/store.py", 13937,
     "ac269451c5ed96544f3bfd2068fd1aeb93d07bd2",
     "09a3630d0866ca2199468820980802d539892c94880eccca8a5f9e70c24cf3fb"),
)
BY_NAME = {name: (size, blob, sha256) for name, size, blob, sha256 in PINNED}
MEMBERS = tuple(sorted((*BY_NAME, MANIFEST_NAME)))
SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", re.ASCII)


def _require(ok, reason="invalid fixed fixture package"):
    if not ok:
        raise ValueError(reason)


def _safe_name(name):
    _require(type(name) is str and name in MEMBERS)
    path = PurePosixPath(name)
    _require(not path.is_absolute() and path.as_posix() == name
             and all(SEGMENT.fullmatch(part) and not part.startswith(".")
                     and part not in (".", "..") for part in path.parts))
    return path


def _reparse(info):
    return bool(getattr(info, "st_file_attributes", 0) &
                getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _git_blob(data):
    header = ("blob " + str(len(data))).encode("ascii") + b"\0"
    # Object addressing of publicly pinned source, not a cryptographic
    # access-control primitive. Separately verify SHA-256.
    return hashlib.sha1(header + data, usedforsecurity=False).hexdigest()


def _validate_source(name, data):
    size, blob, digest = BY_NAME[name]
    _require(len(data) == size and _git_blob(data) == blob and _digest(data) == digest,
             "pinned source bytes differ")


def _source(root, name):
    rel = _safe_name(name)
    _require(name in BY_NAME)
    current = root
    for part in rel.parts[:-1]:
        current = current / part
        info = current.lstat()
        _require(stat.S_ISDIR(info.st_mode) and not _reparse(info)
                 and current.resolve(strict=True) == current)
    path = current / rel.name
    info = path.lstat()
    size = BY_NAME[name][0]
    _require(stat.S_ISREG(info.st_mode) and not _reparse(info)
             and info.st_nlink == 1 and path.resolve(strict=True) == path
             and info.st_size == size, "unexpected file type/size")
    with path.open("rb") as stream:
        data = stream.read(size + 1)
    _validate_source(name, data)
    return data


def _manifest():
    value = {"schema": 1, "pack": "relay-readonly-fixture-source",
             "source_revision": BASE, "members": [
                 {"path": name, "bytes": BY_NAME[name][0],
                  "git_blob": BY_NAME[name][1], "sha256": BY_NAME[name][2]}
                 for name in sorted(BY_NAME)]}
    return (json.dumps(value, ensure_ascii=True, sort_keys=True,
                       separators=(",", ":")) + "\n").encode("ascii")


def _collect(root):
    root = root.resolve(strict=True)  # root is trusted test checkout or temp
    _require(len(BY_NAME) == len(PINNED) == 11)
    sources = {name: _source(root, name) for name in sorted(BY_NAME)}
    sources[MANIFEST_NAME] = _manifest()
    return sources


def _info(name, mode=MODE):
    info = zipfile.ZipInfo(name, date_time=FIXED_DATE)
    info.create_system = 3
    info.external_attr = mode << 16
    info.compress_type = zipfile.ZIP_STORED
    return info


def _write_archive(path, sources):
    # Caller only supplies paths within its own test-only temp directory.
    _require(tuple(sorted(sources)) == MEMBERS and not path.exists())
    for name in MEMBERS:
        _safe_name(name)
        _require(type(sources[name]) is bytes)
        if name == MANIFEST_NAME:
            _require(sources[name] == _manifest())
        else:
            _validate_source(name, sources[name])
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_STORED) as archive:
        for name in MEMBERS:
            archive.writestr(_info(name), sources[name])


def _verify_archive(path):
    # Reject oversized/mismatched member descriptors before reading data;
    # no extraction of unverified entries, even if names look plausible.
    limit = sum(size for _, size, _, _ in PINNED) + len(_manifest()) + 8192
    _require(path.is_file() and path.stat().st_size <= limit)
    with zipfile.ZipFile(path, "r") as archive:
        infos = archive.infolist()
        _require(tuple(i.filename for i in infos) == MEMBERS and not archive.comment)
        for info in infos:
            name = info.filename
            _safe_name(name)
            size = len(_manifest()) if name == MANIFEST_NAME else BY_NAME[name][0]
            _require(not info.is_dir() and info.create_system == 3
                     and info.external_attr >> 16 == MODE
                     and info.date_time == FIXED_DATE and not info.extra and not info.comment
                     and info.compress_type == zipfile.ZIP_STORED
                     and info.flag_bits == 0 and info.file_size == size
                     and info.compress_size == size)
        _require(archive.testzip() is None)
        sources = {info.filename: archive.read(info) for info in infos}
    _require(sources[MANIFEST_NAME] == _manifest())
    for name in BY_NAME:
        _validate_source(name, sources[name])
    return sources


def _extract_verified(path, destination):
    sources = _verify_archive(path)
    destination.mkdir(mode=0o700, exist_ok=False)
    for name in MEMBERS:
        rel = _safe_name(name)
        target = destination.joinpath(*rel.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(sources[name])
    return sources


def _frame(method, params=None, *, rid=1):
    return json.dumps({"jsonrpc": "2.0", "id": rid, "method": method,
                       "params": {"_meta": META, **(params or {})}},
                      separators=(",", ":"), allow_nan=False).encode("ascii") + b"\n"


def _tool(name, args, rid):
    return _frame("tools/call", {"name": name, "arguments": args}, rid=rid)


# Fixed test harness checks import provenance and blocks regular Python
# socket entrypoints. This is an observable guard, not an OS network sandbox.
CHILD = """
import importlib.util
from pathlib import Path
import runpy
import socket
import sys
root = Path(sys.argv.pop(1)).resolve(strict=True)
sys.path.insert(0, str(root))
def blocked(*args, **kwargs):
    raise AssertionError("network forbidden in local package test")
socket.socket = blocked
socket.create_connection = blocked
socket.getaddrinfo = blocked
socket.socketpair = blocked
module = "ssfx.relay_vnext.stdio_fixture_launcher"
spec = importlib.util.find_spec(module)
if spec is None or Path(spec.origin).resolve() != root / "ssfx/relay_vnext/stdio_fixture_launcher.py":
    raise SystemExit(3)
runpy.run_module(module, run_name="__main__", alter_sys=True)
"""


def _launch(extracted, *args, input=b""):
    env = {k: os.environ[k] for k in ("SystemRoot", "SYSTEMROOT", "WINDIR",
                                       "TEMP", "TMP", "TMPDIR") if k in os.environ}
    return subprocess.run([sys.executable, "-I", "-S", "-B", "-u", "-c",
                           CHILD, str(extracted), *map(str, args)],
                          cwd=extracted, env=env, input=input,
                          capture_output=True, timeout=TIMEOUT, check=False)


def _fixture_rows(fixture):
    # Only the just-created temporary synthetic database.
    names = ("control", "approvals", "tasks", "outbox", "facts",
             "service_grants", "service_assignments", "service_claims",
             "service_replies", "service_cursors", "fixture_results",
             "fixture_result_verdicts", "launcher_fixture_marker")
    path = fixture / "fixture.sqlite"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return {name: sorted(db.execute("SELECT * FROM " + name).fetchall(), key=repr)
                for name in names}

def _broken_zip(path, sources, *, rename=None, link=None, corrupt=None):
    """Build deliberately invalid bounded *synthetic test* ZIP, no extraction."""
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_STORED) as archive:
        for name in MEMBERS:
            out = rename[1] if rename and name == rename[0] else name
            mode = (stat.S_IFLNK | 0o777) if name == link else MODE
            data = sources[name]
            if name == corrupt:
                data = bytes([data[0] ^ 1]) + data[1:]
            archive.writestr(_info(out, mode), data)


class RelayLauncherPackageTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.temp = Path(td.name).resolve()
        self.sources = _collect(ROOT)

    def test_exact_pins_and_deterministic_zip_and_manifest(self):
        a, b = self.temp / "a.zip", self.temp / "b.zip"
        _write_archive(a, self.sources)
        _write_archive(b, _collect(ROOT))
        self.assertEqual(a.read_bytes(), b.read_bytes())
        self.assertEqual(_digest(a.read_bytes()), _digest(b.read_bytes()))
        verified = _verify_archive(a)
        self.assertEqual(verified, self.sources)
        manifest = json.loads(verified[MANIFEST_NAME])
        self.assertEqual(manifest["source_revision"], BASE)
        self.assertEqual(len(manifest["members"]), 11)
        self.assertEqual({row["path"] for row in manifest["members"]}, set(BY_NAME))
        self.assertEqual(set(verified), set(MEMBERS))

    def test_changed_source_and_unlisted_files_never_exported(self):
        copy = self.temp / "copy"
        copy.mkdir()
        for name, data in self.sources.items():
            if name == MANIFEST_NAME:
                continue
            path = copy / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        # Dummy data outside the explicit source whitelist is never included.
        (copy / ".unrelated").write_bytes(b"synthetic excluded")
        (copy / "fixture.sqlite").write_bytes(b"synthetic excluded")
        self.assertEqual(_collect(copy), self.sources)
        path = copy / "ssfx/__init__.py"
        original = path.read_bytes()
        path.write_bytes(bytes([original[0] ^ 1]) + original[1:])
        with self.assertRaises(ValueError):
            _collect(copy)

    @unittest.skipUnless(os.name == "posix", "POSIX symlink fixture")
    def test_symlink_source_rejected_even_with_matching_bytes(self):
        copy = self.temp / "tree"
        copy.mkdir()
        for name, data in self.sources.items():
            if name == MANIFEST_NAME:
                continue
            path = copy / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        path = copy / "ssfx/__init__.py"
        target = self.temp / "same-bytes.py"
        target.write_bytes(path.read_bytes())
        path.unlink()
        path.symlink_to(target)
        with self.assertRaises(ValueError):
            _collect(copy)

    def test_bad_archive_rejected_before_destination_is_created(self):
        file = "ssfx/__init__.py"
        scenarios = (
            {"rename": (file, "ssfx/.hidden.py")},
            {"rename": (file, "unlisted.txt")},
            {"rename": (file, "ssfx/coordination.py")},  # duplicate member
            {"link": file},
            {"corrupt": file},
            {"corrupt": MANIFEST_NAME},
        )
        import warnings
        for index, kwargs in enumerate(scenarios):
            with self.subTest(case=index):
                bad = self.temp / ("bad-%d.zip" % index)
                target = self.temp / ("reject-%d" % index)
                with warnings.catch_warnings():
                    warnings.filterwarnings("ignore", message="Duplicate name:", category=UserWarning)
                    _broken_zip(bad, self.sources, **kwargs)
                with self.assertRaises(ValueError):
                    _extract_verified(bad, target)
                self.assertFalse(target.exists())

    def test_extracted_source_only_launches_local_fixture_and_checks_a_b(self):
        package = self.temp / "fixture-package.zip"
        extracted = self.temp / "extracted"
        fixture = self.temp / "relay-fixture-package"
        _write_archive(package, self.sources)
        original_archive = _digest(package.read_bytes())
        self.assertEqual(_extract_verified(package, extracted), self.sources)
        init = _launch(extracted, "init", PROFILE, fixture)
        self.assertEqual((init.returncode, init.stdout, init.stderr), (0, b"", b""))
        self.assertTrue((fixture / "fixture.sqlite").is_file())
        before = _fixture_rows(fixture)
        payload = (_frame("server/discover", rid=1) + _frame("tools/list", rid=2) +
                   _tool("relay_whoami", SCOPE, 3) +
                   _tool("relay_status", dict(SCOPE, task="fixture-task"), 4) +
                   _tool("relay_claim", {}, 5))
        for member in ("worker-a", "worker-b"):
            with self.subTest(member=member):
                proc = _launch(extracted, "serve", PROFILE, fixture, member, input=payload)
                self.assertEqual((proc.returncode, proc.stderr), (0, b""))
                self.assertTrue(proc.stdout.endswith(b"\n"))
                replies = [json.loads(line) for line in proc.stdout.splitlines()]
                self.assertEqual([x["id"] for x in replies], [1, 2, 3, 4, 5])
                self.assertEqual(replies[0]["result"]["supportedVersions"], ["2026-07-28"])
                tools = replies[1]["result"]["tools"]
                self.assertEqual(len(tools), 2)
                self.assertEqual({t["name"] for t in tools}, {"relay_whoami", "relay_status"})
                who = replies[2]["result"]["structuredContent"]
                self.assertEqual(who["subject"], member)
                self.assertIs(who["fixture_only"], True)
                self.assertIs(who["external_execution_verified"], False)
                status = replies[3]["result"]
                if member == "worker-a":
                    self.assertIs(status["isError"], False)
                    data = status["structuredContent"]
                    self.assertEqual((data["state"], data["revision"], data["held"], data["spent"]),
                                     ("QUEUED", 1, False, False))
                else:
                    self.assertIs(status["isError"], True)
                    self.assertNotIn("structuredContent", status)
                    self.assertEqual(status["content"], [
                        {"type": "text", "text": "Access denied or object unavailable."}])
                self.assertEqual(replies[4]["error"]["code"], -32602)
                self.assertEqual(_fixture_rows(fixture), before)
        self.assertEqual(_digest(package.read_bytes()), original_archive)
        self.assertEqual(_collect(extracted), self.sources)
        extracted_files = {p.relative_to(extracted).as_posix()
                           for p in extracted.rglob("*") if p.is_file()}
        self.assertEqual(extracted_files, set(MEMBERS))
        self.assertEqual((extracted / MANIFEST_NAME).read_bytes(), _manifest())
        self.assertEqual(_verify_archive(package), self.sources)
        self.assertEqual(_collect(ROOT), self.sources)


if __name__ == "__main__":
    unittest.main()
