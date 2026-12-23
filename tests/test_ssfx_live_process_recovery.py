"""Actual local OS process recovery over synthetic intents and one SQLite file.

No provider request, external dispatch, real account, or remote failover is tested.
The disposable child exits only AFTER the store has returned from its commit;
this exercises abrupt loss of the local worker, not loss during a SQLite commit
or failure of the underlying storage/host.
"""
from collections import Counter
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

# Direct child invocation of this test file and unittest discovery both use the
# exact checkout, including the existing continuity fixture builder.
ROOT = Path(__file__).resolve().parents[1]
for import_path in (str(ROOT), str(ROOT / "tests")):
    if import_path not in sys.path:
        sys.path.insert(0, import_path)

from ssfx.coordination import InvalidEvent
from ssfx.relay_protocol import RelayStore
from test_ssfx_z15_continuity import COORD, JOURNAL, REPO, ROSTER, digest, job

CRASH_EXIT = 73
POOL = "fixture-process-pool"
BUDGET = 5
CAPACITY = 2


def reserve(store, fixture, **changes):
    raw, opts = fixture
    args = dict(opts, pool=POOL, budget_limit=BUDGET, capacity_limit=CAPACITY,
                now=10, expires_at=20)
    args.update(changes)
    return store.reserve_continuity(raw, JOURNAL, **args)


def arm(store, fixture, **changes):
    raw, opts = fixture
    args = dict(opts, now=11, authorized=True)
    args.update(changes)
    return store.arm_continuity(raw, JOURNAL, **args)


def child(db_path, action, *gate_args):
    store = RelayStore(db_path, ROSTER, REPO)
    fixture = job(1, path="src/lib")
    if action in ("reserve-crash", "arm-crash"):
        if reserve(store, fixture) is not True:
            raise RuntimeError("child did not acquire the initial reservation")
        if action == "arm-crash" and arm(store, fixture) is not True:
            raise RuntimeError("child did not arm the committed reservation")
        print(f"committed:{action}:{os.getpid()}", flush=True)
        # No Python cleanup/atexit handlers. No transport is called.
        os._exit(CRASH_EXIT)

    if action != "arm-race" or len(gate_args) != 2:
        raise ValueError("unexpected child invocation")
    ready, gate = map(Path, gate_args)
    ready_tmp = ready.with_name(ready.name + ".tmp")
    ready_tmp.write_text(str(os.getpid()), encoding="ascii")
    ready_tmp.replace(ready)
    deadline = time.monotonic() + 15
    while not gate.is_file():
        if time.monotonic() >= deadline:
            raise TimeoutError("test-only start gate did not open")
        time.sleep(0.01)
    try:
        if arm(store, fixture) is not True:
            raise RuntimeError("arm returned an unexpected value")
        outcome = "armed"
    except InvalidEvent as exc:
        # Only the exact lost-race reason is accepted by the parent.
        outcome = str(exc)
    print(f"{outcome}:{os.getpid()}", flush=True)


class LiveProcessRecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.path = self.directory / "relay.db"
        self.fixture = job(1, path="src/lib")

    def command(self, action, *args):
        return [sys.executable, "-B", str(Path(__file__).resolve()),
                "--child", str(self.path), action, *map(str, args)]

    def run_crash(self, action):
        # subprocess.run kills/reaps its own child if the timeout expires.
        result = subprocess.run(self.command(action), cwd=ROOT, timeout=25,
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, CRASH_EXIT, result.stderr)
        self.assertEqual(result.stderr, "")
        prefix = f"committed:{action}:"
        marker = result.stdout.strip()
        self.assertTrue(marker.startswith(prefix), marker)
        pid = int(marker[len(prefix):])
        self.assertGreater(pid, 0)
        self.assertNotEqual(pid, os.getpid())
        self.assertTrue(self.path.is_file())
        # The parent has not opened the store before the child's abrupt exit.
        return RelayStore(self.path, ROSTER, REPO)

    def state(self, store, fixture=None, *, now=99):
        return store.continuity_state(
            (fixture or self.fixture)[0]["operation_id"], now=now)

    def release(self, store, reason, *, now):
        raw, opts = self.fixture
        return store.release_continuity(
            raw["operation_id"], trusted_source=COORD, lease_id=opts["lease_id"],
            reason=reason, now=now)

    def rejects(self, reason, operation, *args, **kwargs):
        with self.assertRaises(InvalidEvent) as ctx:
            operation(*args, **kwargs)
        self.assertEqual(str(ctx.exception), reason)

    def test_child_reserve_abrupt_exit_requires_explicit_release_before_new_lease(self):
        store = self.run_crash("reserve-crash")
        state = self.state(store, now=20)
        self.assertEqual((state["state"], state["reason"]),
                         ("reserved", "lease_expired_unarmed"))
        self.assertTrue(state["holds_resources"])
        self.assertFalse(state["attempt_consumed"])
        self.assertFalse(state["retry_allowed"])
        self.assertFalse(state["dispatch_authorized"])
        self.assertFalse(state["verified_live"])
        self.assertEqual(store.delivery_state(self.fixture[0]["operation_id"]), "claimed")
        self.rejects("continuity_lease_active", self.release, store, "expired", now=19)
        self.rejects("continuity_lease_expired", arm, store, self.fixture, now=20)

        raw, opts = self.fixture
        fresh = (raw, dict(opts, lease_id=digest("fresh-local-process-lease")))
        self.rejects("continuity_operation_collision", reserve, store, fresh,
                     now=21, expires_at=40)
        self.assertTrue(self.release(store, "expired", now=21))
        self.assertEqual(self.state(store, now=21)["state"], "released")
        self.assertTrue(reserve(store, fresh, now=22, expires_at=40))
        self.rejects("continuity_lease_mismatch", arm, store, self.fixture, now=23)
        self.assertTrue(arm(store, fresh, now=23))
        self.assertEqual(self.state(store, now=23)["state"], "unknown")
        self.assertFalse(self.state(store, now=23)["dispatch_authorized"])

    def test_child_arm_abrupt_exit_keeps_unknown_holds_budget_and_no_auto_retry(self):
        store = self.run_crash("arm-crash")
        state = self.state(store)
        self.assertEqual((state["state"], state["reason"]),
                         ("unknown", "armed_outcome_unknown"))
        self.assertTrue(state["holds_resources"])
        self.assertTrue(state["attempt_consumed"])
        self.assertFalse(state["retry_allowed"])
        self.assertFalse(state["dispatch_authorized"])
        self.assertFalse(state["verified_live"])
        self.assertEqual(store.delivery_state(self.fixture[0]["operation_id"]), "unknown")
        self.rejects("continuity_not_reserved", arm, store, self.fixture, now=99)
        raw, opts = self.fixture
        fresh = (raw, dict(opts, lease_id=digest("unsafe-repeat-must-be-denied")))
        self.rejects("continuity_operation_collision", reserve, store, fresh,
                     now=99, expires_at=110)
        for reason in ("expired", "cancelled", "revoked", "definitive_non_execution"):
            with self.subTest(reason=reason):
                self.rejects("continuity_hold_unknown", self.release, store, reason, now=99)

        overlap = job(2, path="SRC/LIB/item")
        self.rejects("continuity_path_conflict", reserve, store, overlap,
                     now=99, expires_at=110)
        self.assertIsNone(self.state(store, overlap))
        self.assertIsNone(store.delivery_state(overlap[0]["operation_id"]))
        overbudget = job(2, path="src/independent", budget=3)
        self.rejects("continuity_budget_exceeded", reserve, store, overbudget,
                     now=99, expires_at=110)
        self.assertIsNone(self.state(store, overbudget))
        self.assertIsNone(store.delivery_state(overbudget[0]["operation_id"]))
        allowed = job(2, path="src/independent", budget=2)
        self.assertTrue(reserve(store, allowed, now=99, expires_at=110))
        self.assertEqual(self.state(store, allowed)["state"], "reserved")
        self.assertEqual(self.state(store)["state"], "unknown")
        self.assertTrue(self.state(store)["holds_resources"])

    def test_parallel_fresh_processes_arm_same_local_lease_only_once(self):
        store = RelayStore(self.path, ROSTER, REPO)
        self.assertTrue(reserve(store, self.fixture))
        gate = self.directory / "start"
        ready = [self.directory / f"ready-{i}" for i in range(3)]
        children = []
        collected = set()
        try:
            for marker in ready:
                children.append(subprocess.Popen(
                    self.command("arm-race", marker, gate), cwd=ROOT,
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True))
            # All three independent processes must have opened the same real
            # database, reported readiness and be concurrently alive before
            # the parent opens the test-only barrier.
            deadline = time.monotonic() + 12
            while not all(marker.is_file() for marker in ready):
                self.assertTrue(all(proc.poll() is None for proc in children),
                                "child exited before the shared start gate")
                if time.monotonic() >= deadline:
                    self.fail("parallel child readiness timed out")
                time.sleep(0.01)
            pids = [proc.pid for proc in children]
            self.assertEqual(len(set(pids)), len(ready))
            self.assertNotIn(os.getpid(), pids)
            self.assertEqual([int(marker.read_text(encoding="ascii")) for marker in ready],
                             pids)
            self.assertTrue(all(proc.poll() is None for proc in children))
            gate.touch()
            outcomes = []
            deadline = time.monotonic() + 20
            for proc in children:
                stdout, stderr = proc.communicate(
                    timeout=max(0.1, deadline - time.monotonic()))
                collected.add(proc)
                self.assertEqual(proc.returncode, 0, stderr)
                self.assertEqual(stderr, "")
                outcome, pid = stdout.strip().split(":")
                self.assertEqual(int(pid), proc.pid)
                outcomes.append(outcome)
            self.assertEqual(Counter(outcomes),
                             Counter({"armed": 1, "continuity_not_reserved": 2}))
        finally:
            # Owned test children only; never terminate user or unrelated processes.
            for proc in children:
                if proc.poll() is None:
                    proc.kill()
            for proc in children:
                if proc not in collected:
                    proc.communicate(timeout=5)
        recovered = RelayStore(self.path, ROSTER, REPO)
        state = self.state(recovered)
        self.assertEqual(state["state"], "unknown")
        self.assertTrue(state["attempt_consumed"])
        self.assertTrue(state["holds_resources"])
        self.assertFalse(state["retry_allowed"])
        self.assertFalse(state["dispatch_authorized"])


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--child":
        child(sys.argv[2], sys.argv[3], *sys.argv[4:])
    else:
        unittest.main()
