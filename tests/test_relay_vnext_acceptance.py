"""Black-box local SQLite acceptance. Only synthetic approvals, facts and recipients.

No provider send or account access. Process exit means loss of a local worker
after a successful store call, not power loss, remote proof, or a crash in fsync.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
MISSING_STORE = None
try:
    from ssfx.relay_vnext.store import RelayError, Store
except ModuleNotFoundError as e:
    if e.name not in {"ssfx.relay_vnext", "ssfx.relay_vnext.store"}:
        raise  # A dependency error in an existing implementation is real.
    MISSING_STORE = e.name

ROSTER = tuple(f"D{d}-{n:02}" for d, size in ((1, 7), (2, 5), (3, 5))
               for n in range(1, size + 1))


def digest(text):
    return sha256(text.encode("ascii")).hexdigest()


def intent(n, recipient="D1-01"):
    task = f"task-{n:03}"
    return (f"approval-{n:03}", task, recipient, digest("fixture:" + task))


def enqueue(s, binding):
    s.seed_fixture_approval(*binding)
    s.submit(*binding)


def armed(s, binding):
    enqueue(s, binding)
    _, task, recipient, _ = binding
    epoch = s.claim(task, recipient)["epoch"]
    if s.arm(task, epoch) is not True:
        raise AssertionError("fresh authorized claim did not win")
    return epoch


def fact(s, task, letter):
    return s.record_fact(task, letter, digest(task + ":evidence:" + letter))


def worker():
    action, db, task, arg, *extra = sys.argv[2:]
    s = Store(db)
    if action == "crash-before-arm":
        s.claim(task, arg)
        os._exit(73)
    epoch = int(arg)
    if action == "crash-after-arm":
        if s.arm(task, epoch) is not True:
            raise RuntimeError("child did not acquire the one arm")
        os._exit(74)
    if action != "contend":
        raise RuntimeError("unexpected worker action")
    ready, go = map(Path, extra)
    ready.touch()
    deadline = time.monotonic() + 30
    while not go.is_file():
        if time.monotonic() > deadline:
            raise TimeoutError("parent did not open fixture barrier")
        time.sleep(0.01)
    result = s.arm(task, epoch)
    if type(result) is not bool:
        raise AssertionError("arm must return a bool for a valid epoch")
    print("won" if result else "lost", flush=True)


class RelayAcceptance(unittest.TestCase):
    def setUp(self):
        if MISSING_STORE is not None:
            self.fail(f"fixture prerequisite not implemented: {MISSING_STORE}")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.db = str(self.tmp / "relay.db")
        self.s = Store(self.db)

    def state(self, task, expected, *, held, spent):
        view = self.s.snapshot(task)
        self.assertEqual(view["task_id"], task)
        self.assertEqual(view["state"], expected)
        self.assertIs(view["held"], held)
        self.assertIs(view["spent"], spent)
        return view

    def child_cmd(self, *args):
        return [sys.executable, str(Path(__file__).resolve()), "--fixture-worker",
                args[0], self.db, *map(str, args[1:])]

    def abrupt(self, how, task, arg, expected):
        p = subprocess.run(self.child_cmd(how, task, arg), cwd=ROOT,
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, expected, p.stderr)

    def test_three_complete_rounds_and_replay_after_reopen(self):
        for n in range(3):
            with self.subTest(round=n):
                binding = intent(n)
                approval, task, recipient, payload = binding
                epoch = armed(self.s, binding)
                pending = self.state(task, "UNKNOWN", held=True, spent=True)
                self.assertEqual((pending["approval_id"], pending["recipient"],
                                  pending["digest"]), (approval, recipient, payload))
                fact(self.s, task, "C")
                mid = self.state(task, "UNKNOWN", held=True, spent=True)
                fact(self.s, task, "E")
                released = self.state(task, "RELEASED", held=False, spent=True)
                self.assertLess(pending["revision"], mid["revision"])
                self.assertLess(mid["revision"], released["revision"])
                self.s = Store(self.db)
                self.assertEqual(self.s.snapshot(task), released)
                self.assertEqual(self.s.submit(*binding), released)
                self.assertIs(self.s.arm(task, epoch), False)
                self.assertEqual(self.s.snapshot(task), released)

    def test_single_or_missing_fact_never_releases_and_paired_proofs_do(self):
        cases = (("C", "E"), ("E", "C"), ("L", "N"), ("N", "L"))
        for n, (first, last) in enumerate(cases, 10):
            with self.subTest(first=first, last=last):
                binding = intent(n, ROSTER[n])
                task, recipient = binding[1:3]
                armed(self.s, binding)
                fact(self.s, task, first)
                after = self.state(task, "UNKNOWN", held=True, spent=True)
                fact(self.s, task, first)
                self.assertEqual(self.s.snapshot(task), after)
                next_job = intent(100 + n, recipient)
                enqueue(self.s, next_job)
                with self.assertRaises(RelayError):
                    self.s.claim(next_job[1], recipient)
                fact(self.s, task, last)
                self.state(task, "RELEASED", held=False, spent=True)
                self.assertEqual(self.s.claim(next_job[1], recipient)["state"], "CLAIMED")

    def test_mismatch_and_unapproved_submit_never_authorize(self):
        binding = intent(20)
        approval, task, recipient, payload = binding
        with self.assertRaises(RelayError):
            self.s.submit(*binding)
        self.s.seed_fixture_approval(*binding)
        for changed in ((approval, "task-999", recipient, payload),
                        (approval, task, "D2-01", payload),
                        (approval, task, recipient, digest("different")),
                        ("approval-999", task, recipient, payload)):
            with self.subTest(changed=changed), self.assertRaises(RelayError):
                self.s.submit(*changed)
        queued = self.s.submit(*binding)
        with self.assertRaises(RelayError):
            self.s.claim(task, "D2-01")
        self.assertEqual(self.s.snapshot(task), queued)
        self.assertEqual(self.s.submit(*binding), queued)
        other = intent(21, recipient)
        self.s.seed_fixture_approval(*other)
        with self.assertRaises(RelayError):
            self.s.submit(other[0], task, recipient, payload)
        self.assertEqual(self.s.snapshot(task), queued)
        self.assertEqual(self.s.submit(*other)["task_id"], other[1])

    def test_same_canonical_action_cannot_be_renamed_into_new_grant_or_recipient(self):
        first = intent(25)
        epoch = armed(self.s, first)
        task = first[1]
        fact(self.s, task, "C")
        fact(self.s, task, "E")
        original = self.state(task, "RELEASED", held=False, spent=True)
        self.s = Store(self.db)
        renamed = ("approval-026", "task-026", "D2-01", first[3])
        with self.assertRaises(RelayError):
            self.s.seed_fixture_approval(*renamed)
        with self.assertRaises(RelayError):
            self.s.submit(*renamed)
        self.assertIs(self.s.arm(task, epoch), False)
        self.assertEqual(self.s.snapshot(task), original)

    def test_pause_between_claim_and_arm_does_not_spend(self):
        binding = intent(30)
        enqueue(self.s, binding)
        task, recipient = binding[1:3]
        epoch = self.s.claim(task, recipient)["epoch"]
        self.s.set_paused(True)
        self.s = Store(self.db)
        try:
            denied = self.s.arm(task, epoch)
        except RelayError:
            pass
        else:
            self.assertIs(denied, False)
        self.state(task, "QUEUED", held=False, spent=False)
        self.s.set_paused(False)
        replacement = self.s.claim(task, recipient)["epoch"]
        self.assertGreater(replacement, epoch)
        with self.assertRaises(RelayError):
            self.s.arm(task, epoch)
        self.assertIs(self.s.arm(task, replacement), True)
        self.state(task, "UNKNOWN", held=True, spent=True)

    def test_process_loss_before_arm_prearm_close_fences_old_epoch(self):
        binding = intent(40)
        enqueue(self.s, binding)
        task, recipient = binding[1:3]
        self.abrupt("crash-before-arm", task, recipient, 73)
        self.s = Store(self.db)
        old = self.state(task, "CLAIMED", held=True, spent=False)["epoch"]
        self.s.close_claim(task, old)
        self.state(task, "QUEUED", held=False, spent=False)
        new = self.s.claim(task, recipient)["epoch"]
        self.assertGreater(new, old)
        with self.assertRaises(RelayError):
            self.s.arm(task, old)
        self.assertIs(self.s.arm(task, new), True)

    def test_process_loss_after_arm_quarantines_same_recipient_not_other_work(self):
        first, next_job, other = intent(50), intent(51), intent(52, "D2-01")
        for binding in (first, next_job, other):
            enqueue(self.s, binding)
        task, recipient = first[1:3]
        epoch = self.s.claim(task, recipient)["epoch"]
        self.abrupt("crash-after-arm", task, epoch, 74)
        self.s = Store(self.db)
        self.state(task, "UNKNOWN", held=True, spent=True)
        self.assertIs(self.s.arm(task, epoch), False)
        with self.assertRaises(RelayError):
            self.s.close_claim(task, epoch)
        with self.assertRaises(RelayError):
            self.s.claim(next_job[1], recipient)
        self.assertEqual(self.s.claim(other[1], other[2])["state"], "CLAIMED")
        fact(self.s, task, "N")
        self.state(task, "UNKNOWN", held=True, spent=True)
        fact(self.s, task, "L")
        self.state(task, "RELEASED", held=False, spent=True)
        self.assertEqual(self.s.claim(next_job[1], recipient)["state"], "CLAIMED")
        self.assertIs(self.s.arm(task, epoch), False)

    def test_contradiction_or_explicit_conflict_denies_new_claims_after_reopen(self):
        for i, sequence in enumerate(("CN", "NC", "X", "CEN", "NLX")):
            with self.subTest(sequence=sequence):
                binding = intent(60 + i, ROSTER[i])
                armed(self.s, binding)
                task, recipient = binding[1:3]
                for letter in sequence:
                    fact(self.s, task, letter)
                self.s = Store(self.db)
                self.state(task, "CONFLICT", held=True, spent=True)
                next_job = intent(70 + i, recipient)
                enqueue(self.s, next_job)
                with self.assertRaises(RelayError):
                    self.s.claim(next_job[1], recipient)
                self.state(task, "CONFLICT", held=True, spent=True)

    def test_late_conflict_after_new_claim_prevents_already_claimed_arm(self):
        old, nxt = intent(76), intent(77)
        task = old[1]
        armed(self.s, old)
        fact(self.s, task, "C")
        fact(self.s, task, "E")
        self.state(task, "RELEASED", held=False, spent=True)
        enqueue(self.s, nxt)
        next_epoch = self.s.claim(nxt[1], nxt[2])["epoch"]
        fact(self.s, task, "X")
        self.s = Store(self.db)
        self.state(task, "CONFLICT", held=True, spent=True)
        try:
            result = self.s.arm(nxt[1], next_epoch)
        except RelayError:
            pass
        else:
            self.assertIs(result, False)
        self.assertIs(self.s.snapshot(nxt[1])["spent"], False)

    def test_four_processes_one_arm_winner(self):
        binding = intent(80)
        enqueue(self.s, binding)
        task, recipient = binding[1:3]
        epoch = self.s.claim(task, recipient)["epoch"]
        go = self.tmp / "go"
        participants = []
        try:
            for n in range(4):
                ready = self.tmp / f"ready-{n}"
                p = subprocess.Popen(self.child_cmd("contend", task, epoch, ready, go),
                                     cwd=ROOT, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True)
                participants.append((p, ready))
            deadline = time.monotonic() + 30
            while not all(ready.is_file() for p, ready in participants):
                for p, ready in participants:
                    if p.poll() is not None:
                        self.fail("worker exited before barrier: " + p.communicate()[1])
                if time.monotonic() >= deadline:
                    self.fail("fixture workers failed to reach readiness barrier")
                time.sleep(0.01)
            go.touch()
            results = []
            for p, _ in participants:
                stdout, stderr = p.communicate(timeout=30)
                self.assertEqual(p.returncode, 0, stderr)
                results.append(stdout.strip())
            self.assertEqual(Counter(results), {"won": 1, "lost": 3})
            self.state(task, "UNKNOWN", held=True, spent=True)
        finally:
            for p, _ in participants:
                if p.poll() is None:
                    p.kill()
                p.communicate()

    def test_claim_contention_on_two_tasks_same_recipient(self):
        jobs = (intent(90), intent(91))
        for binding in jobs:
            enqueue(self.s, binding)
        barrier = threading.Barrier(2, timeout=30)

        def attempt(binding):
            s = Store(self.db)
            barrier.wait()
            try:
                result = s.claim(binding[1], binding[2])
            except RelayError:
                return None
            self.assertEqual(result["state"], "CLAIMED")
            return result["task_id"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(attempt, jobs))
        self.assertEqual(result.count(None), 1)
        winner = next(t for t in result if t is not None)
        self.assertIn(winner, {j[1] for j in jobs})
        for _, task, _, _ in jobs:
            if task == winner:
                self.state(task, "CLAIMED", held=True, spent=False)
            else:
                self.state(task, "QUEUED", held=False, spent=False)

    def test_local_fixture_300_tasks_17_worker_lanes(self):
        # 17 synthetic labels/threads, not 17 real Dots or 10,000 live sends.
        barrier = threading.Barrier(len(ROSTER), timeout=45)

        def lane(index):
            s = Store(self.db)
            barrier.wait()
            checked = []
            for n in range(index, 300, len(ROSTER)):
                binding = intent(1000 + n, ROSTER[index])
                epoch = armed(s, binding)
                task = binding[1]
                fact(s, task, "C")
                fact(s, task, "E")
                self.assertIs(s.arm(task, epoch), False)
                view = s.snapshot(task)
                self.assertEqual((view["recipient"], view["state"], view["held"],
                                  view["spent"]), (ROSTER[index], "RELEASED", False, True))
                checked.append(task)
            return checked

        with ThreadPoolExecutor(max_workers=len(ROSTER)) as pool:
            lanes = list(pool.map(lane, range(len(ROSTER))))
        seen = Counter(task for lane_result in lanes for task in lane_result)
        self.assertEqual(seen, Counter(intent(1000 + n)[1] for n in range(300)))
        self.assertEqual(sorted(map(len, lanes)), [17] * 6 + [18] * 11)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--fixture-worker":
        worker()
    else:
        unittest.main()
