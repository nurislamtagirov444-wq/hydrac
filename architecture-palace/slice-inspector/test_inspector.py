"""Independent acceptance tests for the frozen Palace Slice/1 CLI.

Run with the trusted pinned Relay source on PYTHONPATH. Missing upstream or
missing inspector is a failure, never a skip. The temporary fixture harness is
the only writer. All CLI inspections must be logically read-only; the test does
not claim OS-level isolation or live task/account execution.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import copy
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest

from ssfx.relay_vnext import stdio_fixture_launcher as relay
from ssfx.relay_vnext.security import HostIdentity, SecurityError
from ssfx.relay_vnext.service import FixtureService


SCRIPT = Path(__file__).resolve().with_name("inspector.py")
EXAMPLE = SCRIPT.parent.parent / "profile-cli" / "profiles.example.json"
PALACE_SOURCE = "29219a236a0acc2db95086da7c5fc13bf2f9f09b"
RELAY_SOURCE = "9a1bf6aa1ee90c5205038c740fab435abc6b9288"
TASK = "fixture-task"
FIXTURE_FLAGS = {"fixture_only": True, "external_execution_verified": False}
# Independent formulas from CONTRACT.md and the public P01 profile schema.
# Do not import inspector or its helper functions to make expected outputs.
def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True,
                      separators=(",", ":"), allow_nan=False).encode("ascii")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def namespace(profile):
    identity = [profile[key] for key in ("id", "provider", "auth", "credential_ref")]
    return sha(encoded(identity))[:32]


def rpc(tool="read", arguments=None):
    if arguments is None:
        arguments = {"item": "manual"}
    return {"jsonrpc": "2.0", "id": "slice-test-1", "method": "tools/call",
            "params": {"name": tool, "arguments": arguments}}


def expected_row(state, epoch, revision):
    return dict(FIXTURE_FLAGS, task_id=TASK, state=state, epoch=epoch,
                revision=revision, held=state in ("CLAIMED", "UNKNOWN", "CONFLICT"),
                spent=state in ("UNKNOWN", "RELEASED", "CONFLICT"))


# Actual pinned service commits the synthetic arm then exits without sending
# a receipt. This is not a simulated crash during SQLite commit or an external
# launch. The next inspector must observe the existing UNKNOWN hold.
DIE_AFTER_ARM = """
import json, os, sys
from ssfx.relay_vnext.service import FixtureService
from ssfx.relay_vnext.security import HostIdentity
r={"v":1,"method":"report.arm","project":"relay-demo","queue":"local",
   "task":"fixture-task","key":"arm-one","version":2}
s=FixtureService(sys.argv[1])
s.handle(json.dumps(r).encode("ascii"),{"epoch":1},HostIdentity("adapter",1,"internal"))
os._exit(73)
"""

# Separate subprocess instrumentation, independent of the inspector's private
# names. Watch existing module interfaces, forbid child launches and network
# activity, and optionally corrupt the *actual* pinned fixture's wire reply or
# simulate a marker drift after that read. The fixture itself is unchanged.
GUARDED = """
import atexit, copy, io, os, runpy, sys
from pathlib import Path
from ssfx.relay_vnext import stdio_fixture_launcher as launcher

fault = sys.argv[1]
wanted = int(sys.argv[2])
script = sys.argv[3]
sys.argv = sys.argv[3:]
sys.path.insert(0, str(Path(script).parent))
count = 0
returned = False
serve = launcher.serve
preflight = launcher._preflight

def wire(root, member, reader, writer):
    global returned
    output = io.BytesIO()
    serve(root, member, reader, output)
    data = output.getvalue()
    if fault == "bad-wire":
        data += b"{}\\n"
    writer.write(data)
    returned = True

def drift(root):
    path, marker = preflight(root)
    if fault == "marker-drift" and returned:
        marker = copy.deepcopy(marker)
        marker["instance"] = ("0" if marker["instance"][0] != "0" else "1") + marker["instance"][1:]
    return path, marker

def audit(event, _args):
    if event in ("subprocess.Popen", "os.system", "os.fork", "os.forkpty",
                 "os.posix_spawn", "os.exec", "_winapi.CreateProcess",
                 "socket.connect", "socket.bind", "socket.getaddrinfo"):
        os._exit(79)

def trace(frame, event, _arg):
    global count
    if event != "call":
        return
    filename = Path(frame.f_code.co_filename).name
    name = frame.f_code.co_name
    if (filename, name) in (("palace.py", "selected"),
                           ("broker.py", "call"), ("process.py", "start")):
        os._exit(79)
    if (filename, name) == ("palace_relay.py", "status"):
        count += 1
        if count > wanted:
            os._exit(79)

def check():
    if count != wanted:
        os._exit(79)

launcher.serve = wire
launcher._preflight = drift
atexit.register(check)
sys.addaudithook(audit)
sys.setprofile(trace)
runpy.run_path(script, run_name="__main__")
"""


class InspectorContract(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "relay-fixture-slice"
        relay.initialize(self.root)
        self.db = self.root / relay.DB_NAME
        self.manifest_path = self.base / "manifest.json"
        self.config_path = self.base / "profiles.json"
        self.request_path = self.base / "request.json"
        self.config = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        self.instance = json.loads((self.root / relay.MARKER_NAME).read_text(
            encoding="utf-8"))["instance"]
        self.prepare()

    def prepare(self, *, config=None, profile="fixture-a", server="catalog",
                tool="read", request=None, config_bytes=None, request_bytes=None):
        config = copy.deepcopy(self.config if config is None else config)
        row = next(p for p in config["profiles"] if p["id"] == profile)
        if request is None:
            request = rpc(tool, {"target": "debug"} if server == "build" else {"item": "manual"})
        if config_bytes is None:
            config_bytes = encoded(config)
        if request_bytes is None:
            request_bytes = encoded(request)
        self.config_path.write_bytes(config_bytes)
        self.request_path.write_bytes(request_bytes)
        self.manifest = {
            "schema": "palace-slice/1",
            "mode": "fixture-plan-only",
            "palace_source": PALACE_SOURCE,
            "relay_source": RELAY_SOURCE,
            "fixture_instance": self.instance,
            "project": "relay-demo",
            "queue": "local",
            "task": TASK,
            "reader": "worker-a",
            "profile": profile,
            "profile_config_sha256": sha(config_bytes),
            "profile_sha256": sha(encoded(row)),
            "namespace": namespace(row),
            "server": server,
            "tool": tool,
            "request_sha256": sha(request_bytes),
            "expected_relay_revision": 1,
            "expected_relay_epoch": 0,
        }
        self.write_manifest()

    def write_manifest(self, **replace):
        doc = dict(self.manifest, **replace)
        self.manifest_path.write_bytes(encoded(doc))
        return doc

    def snapshot(self):
        """Detect changed rows/schema, changed input bytes and new files/DBs.

        P03 trusted constructors can execute DDL: compare SQLite *logical*
        content, not a purported immutable physical page-by-page image.
        """
        records = []
        for path in sorted(self.base.rglob("*")):
            key = path.relative_to(self.base).as_posix()
            if path.is_dir():
                records.append((key, "directory"))
            elif path.name == relay.DB_NAME:
                with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                    records.append((key, db.execute("PRAGMA application_id").fetchone(),
                                    db.execute("PRAGMA user_version").fetchone(),
                                    tuple(db.iterdump())))
            else:
                records.append((key, path.read_bytes()))
        return records

    def cli(self, *, root=None, guard=None, reads=1):
        before = self.snapshot()
        args = [str(SCRIPT), str(self.manifest_path), str(self.config_path),
                str(self.root if root is None else root), str(self.request_path)]
        if guard is not None:
            args = ["-c", GUARDED, guard, str(reads)] + args
        result = subprocess.run([sys.executable, "-B", *args],
                                cwd=self.base, capture_output=True, timeout=90)
        self.assertEqual(self.snapshot(), before, "inspector changed fixture or created files")
        self.assertNotEqual(result.returncode, 79, "forbidden call, launch, or read count")
        self.assertFalse(result.stderr, result.stderr)
        self.assertNotIn(os.fsencode(str(self.base)), result.stdout)
        self.assertNotIn(b"secret-fixture-value", result.stdout)
        self.assertLessEqual(len(result.stdout), 8192)
        out = json.loads(result.stdout)
        self.assertIs(type(out), dict)
        self.assertIs(out.get("executes"), False)
        self.assertIs(out.get("fixture_only"), True)
        self.assertIs(out.get("external_execution_verified"), False)
        self.assertFalse({"result", "receipt", "reply", "args", "arguments", "credential_ref"}
                         & set(out))
        return result.returncode, out, result.stdout

    def good(self, *, state="QUEUED", epoch=0, revision=1, guard=None):
        rc, out, raw = self.cli(guard=guard)
        self.assertEqual(rc, 0)
        plan = "compatible_fixture" if (state, epoch, revision) == ("QUEUED", 0, 1) else "blocked"
        self.assertEqual(out, dict(FIXTURE_FLAGS, executes=False, inspection="ok",
                                  plan=plan, relay=expected_row(state, epoch, revision),
                                  binding_sha256=sha(encoded(self.manifest))))
        # JSON object comparison alone would treat True==1. Pin wire types too.
        self.assertIs(type(out["relay"]["epoch"]), int)
        self.assertIs(type(out["relay"]["revision"]), int)
        self.assertIs(type(out["relay"]["held"]), bool)
        self.assertIs(type(out["relay"]["spent"]), bool)
        self.assertIs(out["relay"]["fixture_only"], True)
        self.assertIs(out["relay"]["external_execution_verified"], False)
        return raw

    def reject(self, expected, **kwargs):
        rc, out, _ = self.cli(**kwargs)
        self.assertEqual(rc, 2)
        self.assertEqual(out, dict(FIXTURE_FLAGS, executes=False,
                                  inspection=expected, relay=None, plan="not_evaluated"))

    def call_harness(self, method, version, key, payload, subject, channel="member"):
        route = {"v": 1, "method": method, "project": "relay-demo", "queue": "local",
                 "task": TASK, "key": key, "version": version}
        return FixtureService(self.db).handle(encoded(route), payload,
                                                HostIdentity(subject, 1, channel))

    # Two distinct capabilities, fresh CLI process on each read. A→build→A
    # returns the original catalog binding, without a stored "last result".
    def test_normal_catalog_restart(self):
        first = self.good()
        self.assertEqual(first, self.good(guard="none"))

    def test_normal_build_then_catalog_no_fallback(self):
        original = self.good()
        self.prepare(server="build", tool="inspect")
        self.assertNotEqual(original, self.good(guard="none"))
        self.prepare()
        self.assertEqual(original, self.good())

    def test_wrong_manifest_pins_and_shape_denied_before_status(self):
        wrong = [
            {"schema": "palace-slice/2"}, {"mode": "dispatch"},
            {"palace_source": "0"*40}, {"relay_source": "0"*40},
            {"project": "other"}, {"queue": "remote"}, {"task": "other-task"},
            {"reader": "worker-b"}, {"profile": "fixture-b"},
            {"fixture_instance": "z"*32}, {"profile_config_sha256": "0"*64},
            {"profile_sha256": "0"*64}, {"namespace": "0"*32},
            {"request_sha256": "0"*64}, {"expected_relay_revision": True},
            {"expected_relay_revision": 2}, {"expected_relay_revision": 1.0},
            {"expected_relay_epoch": False}, {"expected_relay_epoch": 1},
            {"extra": "secret-fixture-value"},
        ]
        for change in wrong:
            with self.subTest(change=tuple(change)):
                self.write_manifest(**change)
                self.reject("denied", guard="none", reads=0)
        missing = dict(self.manifest)
        missing.pop("request_sha256")
        self.manifest_path.write_bytes(encoded(missing))
        self.reject("denied", guard="none", reads=0)

    def test_malformed_manifest_and_duplicate_keys(self):
        original = encoded(self.manifest)
        for raw in (b"", b"\xff", b"[]", b'{"value":NaN}',
                    original[:-1] + b',"schema":"palace-slice/1"}'):
            with self.subTest(length=len(raw)):
                self.manifest_path.write_bytes(raw)
                self.reject("denied", guard="none", reads=0)

    def test_raw_profile_and_request_hash_not_normalized(self):
        self.config_path.write_bytes(self.config_path.read_bytes() + b"\n")
        self.reject("denied", guard="none", reads=0)
        self.prepare()
        self.request_path.write_bytes(self.request_path.read_bytes() + b"\n")
        self.reject("denied", guard="none", reads=0)

    def test_fixture_b_is_not_the_assigned_fixture_a(self):
        # Even if this capability is independently allowed by the P01/P02
        # fixture tables, B cannot be bound to the task assigned worker-a.
        self.prepare(profile="fixture-b")
        self.reject("denied", guard="none", reads=0)

    def test_nonfixture_profile_even_with_matching_hashes(self):
        for changes in ({"model": "other"}, {"effort": "high"},
                        {"provider": "not-fixture", "auth": "api_key",
                         "credential_ref": "env:FIXTURE_SECRET_VALUE"}):
            with self.subTest(changes=tuple(changes)):
                cfg = copy.deepcopy(self.config)
                cfg["profiles"][0].update(changes)
                self.prepare(config=cfg)
                self.reject("denied", guard="none", reads=0)

    def test_scope_revocation_and_nonfixture_capability_denied(self):
        cfg = copy.deepcopy(self.config)
        cfg["profiles"][0]["servers"]["catalog"] = []
        self.prepare(config=cfg)
        self.reject("denied", guard="none", reads=0)
        # A local declaration alone cannot grant an unimplemented write.
        cfg["profiles"][0]["servers"]["catalog"] = ["read", "write"]
        self.prepare(config=cfg, tool="write", request=rpc("write"))
        self.reject("denied", guard="none", reads=0)

    def test_request_schema_id_and_capability_mismatch(self):
        bad = [
            rpc("inspect", {"target": "debug"}),
            rpc("read", {"item": "other"}),
            rpc("read", {"item": "manual", "extra": "secret-fixture-value"}),
            dict(rpc(), id=True),
            dict(rpc(), id="UPPERCASE"),
            dict(rpc(), method="tools/list"),
            dict(rpc(), extra="secret-fixture-value"),
            rpc("READ"),
            rpc("read", {"item": "manual", "server":"build"}),
        ]
        for req in bad:
            with self.subTest(req=req["method"], name=req["params"]["name"]):
                self.prepare(request=req)
                self.reject("denied", guard="none", reads=0)

    def test_malformed_request_with_matching_raw_hash(self):
        original = encoded(rpc())
        for raw in (b"", b"\xff", b"[]", b'{"x":Infinity}',
                    original[:-1] + b',"id":"slice-test-1"}',
                    original + b" "*1025):
            with self.subTest(length=len(raw)):
                self.prepare(request_bytes=raw)
                self.reject("denied", guard="none", reads=0)

    def test_duplicate_profile_field_with_matching_raw_hash(self):
        original = encoded(self.config)
        raw = original.replace(b'"provider":"fixture"',
                               b'"provider":"fixture","provider":"fixture"', 1)
        self.assertNotEqual(raw, original)
        self.prepare(config_bytes=raw)
        self.reject("denied", guard="none", reads=0)

    def test_missing_and_foreign_fixture_read_is_unavailable(self):
        missing = self.base / "relay-fixture-missing"
        self.reject("unavailable", root=missing)
        self.assertFalse(missing.exists())
        foreign = self.base / "relay-fixture-foreign"
        foreign.mkdir()
        (foreign / relay.MARKER_NAME).write_bytes((self.root / relay.MARKER_NAME).read_bytes())
        with closing(sqlite3.connect(foreign / relay.DB_NAME)) as db, db:
            db.execute("CREATE TABLE unrelated (secret TEXT)")
            db.execute("INSERT INTO unrelated VALUES (?)", ("secret-fixture-value",))
        self.reject("unavailable", root=foreign)

    def test_valid_different_instance_with_same_task_cannot_bind(self):
        other = self.base / "relay-fixture-other"
        relay.initialize(other)
        self.reject("unavailable", root=other)
        self.good()

    def test_bad_wire_and_marker_drift_are_unavailable(self):
        self.good(guard="none")
        self.reject("unavailable", guard="bad-wire")
        self.reject("unavailable", guard="marker-drift")
        self.good()

    def test_revoked_reader_unavailable_not_an_unknown_row(self):
        self.good()
        FixtureService(self.db).revoke("worker-a", "relay-demo", "local")
        self.reject("unavailable")
        self.reject("unavailable")  # restart cannot restore reader grant

    def test_competing_claim_then_committed_arm_crash_unknown_restart(self):
        barrier = threading.Barrier(2)
        service = FixtureService(self.db)

        def compete(key):
            frame = {"v": 1, "method": "claim", "project": "relay-demo",
                     "queue": "local", "task": TASK, "key": key, "version": 1}
            barrier.wait(timeout=10)
            try:
                return service.handle(encoded(frame), {}, HostIdentity("worker-a", 1))["state"]
            except SecurityError as error:
                return error.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(compete, ("claim-one", "claim-two")),
                                  ["CLAIMED", "version_conflict"])
        self.good(state="CLAIMED", epoch=1, revision=2, guard="none")
        lost = subprocess.run([sys.executable, "-B", "-c", DIE_AFTER_ARM, str(self.db)],
                              cwd=self.base, capture_output=True, timeout=30)
        self.assertEqual(lost.returncode, 73, lost.stderr)
        row = self.good(state="UNKNOWN", epoch=1, revision=3, guard="none")
        self.assertEqual(row, self.good(state="UNKNOWN", epoch=1, revision=3))
        # Authorization failure while the real UNKNOWN exists is still a read
        # failure, not a new task state or an excuse to release/retry.
        FixtureService(self.db).revoke("worker-a", "relay-demo", "local")
        self.reject("unavailable")

    def test_released_not_completion_and_conflict_still_blocked(self):
        self.call_harness("claim", 1, "claim-one", {}, "worker-a")
        self.call_harness("report.arm", 2, "arm-one", {"epoch": 1}, "adapter", "internal")
        self.call_harness("report.receipt", 3, "not-executed",
                          {"fact": "N", "evidence_sha256": "b"*64}, "observer", "internal")
        self.call_harness("report.receipt", 4, "no-late-start",
                          {"fact": "L", "evidence_sha256": "c"*64}, "observer", "internal")
        self.good(state="RELEASED", epoch=1, revision=5)
        self.call_harness("report.receipt", 5, "conflict",
                          {"fact": "X", "evidence_sha256": "d"*64}, "observer", "internal")
        self.good(state="CONFLICT", epoch=1, revision=6)


if __name__ == "__main__":
    unittest.main()
