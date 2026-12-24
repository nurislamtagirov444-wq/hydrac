import dataclasses
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from p05_broker import (Denied, Draft, FixtureBroker, FixtureRepo, Grant, Outcome,
                        Pins, TestReport, TestState)


P = Pins("example/project", "feature/p05", "a"*40, "main", "b"*40)
T = TestReport(P.repo, P.head_sha, "required-fixture", TestState.PASS)


def fixture(test=T):
    return FixtureRepo(P, {"code.py": "new\n", "empty": ""},
                       {"code.py": "old\n", "gone": ""}, test)


class Cases(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.database = str(Path(self.temp.name) / "guard.sqlite")
        self.repo = fixture()
        self.grants = (Grant(P, 200),)

    def broker(self, grants=None, now=100):
        b = FixtureBroker(self.repo, self.database,
                          self.grants if grants is None else grants, lambda: now)
        self.addCleanup(b.close)
        return b

    def test_pinned_read_diff_status(self):
        self.assertEqual(self.repo.read(P, "code.py"), "new\n")
        self.assertEqual(self.repo.read(P, "code.py", side="base"), "old\n")
        self.assertIn("-old\n", self.repo.diff(P, "code.py"))
        self.assertIn("+new\n", self.repo.diff(P, "code.py"))
        s = self.repo.status(P)
        self.assertEqual(s.changed_paths, ("code.py", "empty", "gone"))
        self.assertIs(s.tests, TestState.PASS)
        self.assertEqual(s.evidence, "offline-fixture")
        with self.assertRaises(KeyError):
            self.repo.read(P, "gone")
        with self.assertRaises(KeyError):
            self.repo.diff(P, "never")
        self.assertEqual(self.repo.calls, 0)

    def test_ref_scope_and_paths_fail_closed(self):
        for kw in (dict(head_sha="latest"), dict(base_sha="A"*40), dict(head_sha="0"*40),
                   dict(head_ref="../main"), dict(base_ref="main.lock"),
                   dict(head_ref="refs/heads/xx"), dict(head_ref="main"),
                   dict(base_sha=P.head_sha), dict(repo="a/b/c")):
            with self.subTest(kw=kw), self.assertRaises(Denied):
                dataclasses.replace(P, **kw)
        for kw in (dict(repo="different/project"), dict(head_sha="f"*40),
                   dict(base_sha="f"*40), dict(head_ref="other")):
            bad = dataclasses.replace(P, **kw)
            with self.subTest(kw=kw), self.assertRaises(Denied):
                self.repo.status(bad)
        for path in ("../code.py", "/root", "src\\file", ".git/config", "a//b"):
            with self.subTest(path=path), self.assertRaises(Denied):
                self.repo.read(P, path)
        self.repo.refs[P.base_ref] = "d"*40
        with self.assertRaises(Denied):
            self.broker().request_draft("demo", P)
        self.assertEqual(self.repo.calls, 0)

    def test_missing_stale_unknown_or_failed_status_not_dispatch(self):
        b = self.broker()
        cases = ((None, TestState.UNKNOWN),
                 (dataclasses.replace(T, repo="other/project"), TestState.UNKNOWN),
                 (dataclasses.replace(T, head_sha=P.base_sha), TestState.UNKNOWN),
                 (dataclasses.replace(T, suite="optional"), TestState.UNKNOWN),
                 (dataclasses.replace(T, state="PASS"), TestState.UNKNOWN),
                 (dataclasses.replace(T, state=TestState.FAIL), TestState.FAIL),
                 (dataclasses.replace(T, state=TestState.PENDING), TestState.PENDING))
        for report, expected in cases:
            self.repo.test = report
            with self.subTest(report=report):
                self.assertIs(self.repo.status(P).tests, expected)
                with self.assertRaises(Denied):
                    b.request_draft("demo", P)
        self.assertEqual(self.repo.calls, 0)

    def test_changed_files_and_exact_current_grant_required(self):
        for grants in ((), (Grant(P, 100),),
                       (Grant(dataclasses.replace(P, base_ref="other"), 200),)):
            with self.subTest(grants=grants), self.assertRaises(Denied):
                self.broker(grants).request_draft("demo", P)
        self.repo = FixtureRepo(P, {"file": "same"}, {"file": "same"}, T)
        with self.assertRaises(Denied):
            self.broker().request_draft("demo", P)
        self.assertEqual(self.repo.calls, 0)

    def test_confirm_then_restart_then_duplicate_and_changed_intent(self):
        first = self.broker()
        self.assertEqual(first.request_draft("case1", P), Outcome("CONFIRMED_FIXTURE", 1))
        first.close()
        resumed = self.broker()
        self.assertEqual(resumed.request_draft("case1", P), Outcome("CONFIRMED_FIXTURE", 1))
        for op, pins in (("other", P), ("case1", dataclasses.replace(P, repo="new/repo")),
                         ("other", dataclasses.replace(P, head_sha="d"*40))):
            with self.subTest(op=op, pins=pins), self.assertRaises(Denied):
                resumed.request_draft(op, pins)
        self.assertEqual(self.repo.calls, 1)

    def test_readback_uses_both_pins_draft_flag_and_positive_id(self):
        for row in (Draft(1, dataclasses.replace(P, head_sha="f"*40), True),
                    Draft(1, dataclasses.replace(P, base_sha="f"*40), True),
                    Draft(1, P, False), Draft(True, P, True), Draft(0, P, True)):
            self.repo.rows = [row]
            b = self.broker()
            with self.subTest(row=row):
                self.assertEqual(b.request_draft("same", P), Outcome("UNKNOWN"))
                self.assertEqual(b.reconcile("same", P), Outcome("UNKNOWN"))
                self.assertEqual(self.repo.calls, 0)
        self.repo.rows = [Draft(1, P, True), Draft(2, P, True)]
        self.assertEqual(self.broker().reconcile("same", P), Outcome("UNKNOWN"))

    def test_preexisting_exact_draft_read_without_submit(self):
        self.repo.rows = [Draft(71, P, True)]
        self.assertEqual(self.broker().request_draft("case2", P),
                         Outcome("CONFIRMED_FIXTURE", 71))
        self.assertEqual(self.repo.calls, 0)

    def test_timeout_after_apply_does_not_resend(self):
        submit = self.repo.submit_fixture

        def lost_reply(pins):
            submit(pins)
            raise TimeoutError("simulated lost response")

        self.repo.submit_fixture = lost_reply
        b = self.broker()
        self.assertEqual(b.request_draft("late", P), Outcome("UNKNOWN"))
        self.assertEqual(b.request_draft("late", P), Outcome("UNKNOWN"))
        b.close()
        # Read-only reconciliation is allowed without granting another submission.
        restarted = self.broker(grants=())
        self.assertEqual(restarted.reconcile("late", P), Outcome("CONFIRMED_FIXTURE", 1))
        self.assertEqual(self.repo.calls, 1)

    def test_absence_after_timeout_does_not_release_or_retry(self):
        def no_answer(pins):
            self.repo.calls += 1
            raise TimeoutError("no response")

        self.repo.submit_fixture = no_answer
        b = self.broker()
        self.assertEqual(b.request_draft("no-answer", P), Outcome("UNKNOWN"))
        self.assertEqual(b.reconcile("no-answer", P), Outcome("UNKNOWN"))
        for op, pins in (("retry", P), ("retry", dataclasses.replace(P, head_sha="f"*40))):
            with self.assertRaises(Denied):
                b.request_draft(op, pins)
        with self.assertRaises(Denied):
            b.reconcile("new-operation", P)
        self.assertEqual(b.request_draft("no-answer", P), Outcome("UNKNOWN"))
        self.assertEqual(self.repo.calls, 1)

    def test_parallel_clients_share_single_reservation(self):
        self.broker()  # initialize fixture table
        barrier = threading.Barrier(2)
        def run():
            b = FixtureBroker(self.repo, self.database, self.grants, lambda: 100)
            try:
                barrier.wait(timeout=5)
                return b.request_draft("parallel", P)
            finally:
                b.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = [job.result(timeout=10) for job in [pool.submit(run), pool.submit(run)]]
        self.assertTrue(all(o.state in ("UNKNOWN", "CONFIRMED_FIXTURE") for o in outcomes))
        self.assertIn(Outcome("CONFIRMED_FIXTURE", 1), outcomes)
        self.assertEqual(self.broker().reconcile("parallel", P), Outcome("CONFIRMED_FIXTURE", 1))
        self.assertEqual(self.repo.calls, 1)

    def test_interruption_after_reservation_cannot_repeat(self):
        def stop(pins):
            raise KeyboardInterrupt("fixture interruption")
        self.repo.lookup = stop
        with self.assertRaises(KeyboardInterrupt):
            self.broker().request_draft("hold", P)
        self.repo.lookup = lambda pins: ()
        b = self.broker()
        self.assertEqual(b.request_draft("hold", P), Outcome("UNKNOWN"))
        self.assertEqual(b.reconcile("hold", P), Outcome("UNKNOWN"))
        self.assertEqual(self.repo.calls, 0)


    def test_expired_grant_stays_denied_after_clock_rollback_and_restart(self):
        expired = self.broker(now=210)
        with self.assertRaises(Denied):
            expired.request_draft("clock-expired", P)
        expired.close()
        restarted = self.broker(now=100)
        with self.assertRaises(Denied):
            restarted.request_draft("clock-expired", P)
        restarted.close()
        self.assertEqual(self.repo.calls, 0)
        # A fresh explicit grant under a caught-up clock can authorize.
        newer = self.broker(grants=(Grant(P, 400),), now=211)
        self.assertEqual(newer.request_draft("clock-expired", P),
                         Outcome("CONFIRMED_FIXTURE", 1))

    def test_clock_rollback_between_checks_keeps_reservation(self):
        values = iter((110, 90))
        b = FixtureBroker(self.repo, self.database, self.grants, lambda: next(values))
        self.addCleanup(b.close)
        self.assertEqual(b.request_draft("clock-race", P), Outcome("UNKNOWN"))
        self.assertEqual(self.repo.calls, 0)
        b.close()
        restarted = self.broker(now=111)
        self.assertEqual(restarted.request_draft("clock-race", P), Outcome("UNKNOWN"))
        self.assertEqual(restarted.reconcile("clock-race", P), Outcome("UNKNOWN"))
        with self.assertRaises(Denied):
            restarted.request_draft("new-id", P)
        self.assertEqual(self.repo.calls, 0)

    def test_invalid_clock_is_never_permission(self):
        for value in (True, -1, "100", float("nan"), float("inf"), 2**53):
            with self.subTest(value=value), self.assertRaises(Denied):
                self.broker(now=value).request_draft("invalid-clock", P)
        self.assertEqual(self.repo.calls, 0)

    def test_legacy_guard_without_checkpoint_cannot_dispatch(self):
        with sqlite3.connect(self.database) as legacy:
            legacy.execute("""CREATE TABLE p05_guard(
                op TEXT PRIMARY KEY NOT NULL, repo TEXT NOT NULL, head TEXT NOT NULL,
                base TEXT NOT NULL, pins TEXT NOT NULL, state TEXT NOT NULL
                CHECK(state IN ('UNKNOWN','CONFIRMED_FIXTURE')), number INTEGER,
                UNIQUE(repo,head,base))""")
        legacy.close()
        with self.assertRaises(Denied):
            self.broker().request_draft("legacy", P)
        self.assertEqual(self.repo.calls, 0)

    def test_post_submit_update_lock_returns_unknown_and_preserves_hold(self):
        blocker = sqlite3.connect(self.database)
        original = self.repo.submit_fixture
        def submit_then_lock(pins):
            original(pins)
            blocker.execute("BEGIN IMMEDIATE")
        b = self.broker()
        b.db.execute("PRAGMA busy_timeout=1")
        self.repo.submit_fixture = submit_then_lock
        try:
            self.assertEqual(b.request_draft("update-lock", P), Outcome("UNKNOWN"))
            self.assertEqual(self.repo.calls, 1)
        finally:
            blocker.rollback()
            blocker.close()
        b.close()
        restarted = self.broker(grants=())
        self.assertEqual(restarted.request_draft("update-lock", P), Outcome("UNKNOWN"))
        self.assertEqual(restarted.reconcile("update-lock", P),
                         Outcome("CONFIRMED_FIXTURE", 1))
        self.assertEqual(self.repo.calls, 1)

    def test_guard_read_failure_returns_unknown_until_separate_reconciliation(self):
        original = self.repo.submit_fixture
        def lost_reply(pins):
            original(pins)
            raise TimeoutError("fixture response lost")
        self.repo.submit_fixture = lost_reply
        b = self.broker()
        b.db.execute("PRAGMA busy_timeout=1")
        self.assertEqual(b.request_draft("read-lock", P), Outcome("UNKNOWN"))
        blocker = sqlite3.connect(self.database)
        try:
            blocker.execute("BEGIN EXCLUSIVE")
            self.assertEqual(b.reconcile("read-lock", P), Outcome("UNKNOWN"))
            self.assertEqual(b.request_draft("read-lock", P), Outcome("UNKNOWN"))
            self.assertEqual(self.repo.calls, 1)
        finally:
            blocker.rollback()
            blocker.close()
        self.assertEqual(b.reconcile("read-lock", P), Outcome("CONFIRMED_FIXTURE", 1))
        self.assertEqual(self.repo.calls, 1)


    def test_expiry_between_checks_keeps_reservation_without_submission(self):
        values = iter((199, 200))
        b = FixtureBroker(self.repo, self.database, self.grants, lambda: next(values))
        self.addCleanup(b.close)
        self.assertEqual(b.request_draft("expired-at-dispatch", P), Outcome("UNKNOWN"))
        self.assertEqual(b.reconcile("expired-at-dispatch", P), Outcome("UNKNOWN"))
        self.assertEqual(self.repo.calls, 0)

    def test_ref_drift_after_first_observation_holds_without_dispatch(self):
        b = self.broker()
        original = self.repo.lookup
        def drift(pins):
            rows = original(pins)
            self.repo.refs[pins.base_ref] = "d"*40
            return rows
        self.repo.lookup = drift
        self.assertEqual(b.request_draft("drift-at-dispatch", P), Outcome("UNKNOWN"))
        self.assertEqual(self.repo.calls, 0)
        self.repo.refs[P.base_ref] = P.base_sha
        self.repo.lookup = original
        self.assertEqual(self.broker().request_draft("drift-at-dispatch", P), Outcome("UNKNOWN"))
        self.assertEqual(self.repo.calls, 0)


if __name__ == "__main__":
    unittest.main()
