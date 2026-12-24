"""Cross-check the Palace CLI against the real, pinned upstream fixture.

Missing upstream is a test error, not a skip. All writes below are harness-only
upstream operations on a new temporary synthetic ledger.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest

from ssfx.relay_vnext.security import HostIdentity, SecurityError
from ssfx.relay_vnext.service import FixtureService
from ssfx.relay_vnext import stdio_fixture_launcher as relay
import palace_relay as palace


SCRIPT = Path(palace.__file__).resolve()
# Commits, then dies without graceful process shutdown or telling its caller
# the outcome. It never submits externally. Directory is test-harness-owned.
DIE_AFTER_ARM = """
import json, os, sys
from ssfx.relay_vnext.service import FixtureService
from ssfx.relay_vnext.security import HostIdentity
s = FixtureService(sys.argv[1])
r = {"v":1,"method":"report.arm","project":"relay-demo","queue":"local",
     "task":"fixture-task","key":"arm-one","version":2}
s.handle(json.dumps(r).encode(), {"epoch":1}, HostIdentity("adapter",1,"internal"))
os._exit(73)
"""


class CrossCheckout(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "relay-fixture-palace"
        # Only the trusted test host initializes the single ledger.
        relay.initialize(self.root)
        self.db = self.root / relay.DB_NAME

    def cli(self, *args):
        return subprocess.run([sys.executable, "-B", str(SCRIPT), *map(str, args)],
                              capture_output=True, timeout=30)

    def snapshot(self):
        with closing(sqlite3.connect(self.db.as_uri() + "?mode=ro", uri=True)) as db:
            return tuple(db.iterdump())

    def ok(self):
        p = self.cli("status", self.root)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(p.stderr)
        row = json.loads(p.stdout)
        self.assertIs(row["fixture_only"], True)
        self.assertIs(row["external_execution_verified"], False)
        return row

    def test_repeat_and_reopen_no_second_state(self):
        before = self.snapshot()
        files = sorted(p.name for p in self.root.iterdir())
        first = self.ok()
        self.assertEqual((first["state"], first["revision"]), ("QUEUED", 1))
        self.assertEqual(first, self.ok())  # second CLI process
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), files)
        self.assertEqual(set(files), {relay.DB_NAME, relay.MARKER_NAME})

    def test_denial_is_not_a_state_or_fallback(self):
        absent = self.cli("status", self.root, "absent")
        service = FixtureService(self.db)
        service.revoke("worker-a", "relay-demo", "local")
        before = self.snapshot()
        revoked = self.cli("status", self.root)
        missing_root = self.root.with_name("relay-fixture-missing")
        badroot = self.cli("status", missing_root)
        for p in (absent, revoked, badroot, self.cli("status", self.root, "../invalid")):
            self.assertEqual((p.returncode, p.stdout, p.stderr.strip()),
                             (2, b"", b"fixture status unavailable"))
        self.assertFalse(missing_root.exists())
        self.assertEqual(self.snapshot(), before)

    def test_competing_claims_crash_after_committed_arm_preserves_hold(self):
        service = FixtureService(self.db)
        barrier = threading.Barrier(2)
        def compete(key):
            envelope = {"v":1, "method":"claim", "project":"relay-demo", "queue":"local",
                        "task":"fixture-task", "key":key, "version":1}
            barrier.wait(timeout=10)
            try:
                return service.handle(json.dumps(envelope).encode(), {}, HostIdentity("worker-a",1))["state"]
            except SecurityError as error:
                return error.code
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(compete, ("claim-one","claim-two")),
                                  ["CLAIMED", "version_conflict"])
        self.assertEqual((self.ok()["state"], self.ok()["epoch"]), ("CLAIMED",1))
        lost = subprocess.run([sys.executable, "-B", "-c", DIE_AFTER_ARM, str(self.db)],
                              capture_output=True, timeout=30)
        self.assertEqual(lost.returncode, 73, lost.stderr)
        before = self.snapshot()
        row = self.ok()
        self.assertEqual((row["state"],row["held"],row["spent"],row["revision"]),
                         ("UNKNOWN",True,True,3))
        self.assertEqual(row, self.ok())
        self.assertEqual(self.snapshot(), before)

    def test_wire_shape_drift_denied(self):
        stream = io.BytesIO()
        relay.serve(self.root, "worker-a", io.BytesIO(palace.request("fixture-task")), stream)
        wire = stream.getvalue()
        truth = palace.project(wire, "fixture-task")
        self.assertEqual(truth, self.ok())
        for wrong in (wire + wire, wire[:-1], wire.replace(b'"id":1', b'"id":true'),
                      wire.replace(b'"id":1', b'"id":1,"id":1'),
                      wire.replace(b'"external_execution_verified":false', b'"external_execution_verified":true'),
                      wire.replace(b'"held":false', b'"held":true')):
            with self.subTest(frame=wrong[:32]), self.assertRaises(palace.Unavailable):
                palace.project(wrong, "fixture-task")
        with self.assertRaises(palace.Unavailable):
            palace.project(wire, "other-task")


if __name__ == "__main__":
    unittest.main()
