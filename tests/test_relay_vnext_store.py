"""Offline SQLite state and failure-boundary tests; no identity or live adapter."""
import importlib
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

BASE = ("grant-1", "task-1", "slot-1", "a" * 64)
NEXT = ("grant-2", "task-2", "slot-1", "b" * 64)


class RelayFixtureStoreTests(unittest.TestCase):
    def setUp(self):
        try:
            mod = importlib.import_module("ssfx.relay_vnext.store")
        except ModuleNotFoundError as e:
            if e.name not in ("ssfx.relay_vnext", "ssfx.relay_vnext.store"):
                raise
            self.fail("fixture store is not implemented")
        self.Store, self.Error = mod.Store, mod.RelayError
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "fixture.sqlite"
        self.s = self.Store(self.path)

    def queue(self, intent=BASE):
        self.s.seed_fixture_approval(*intent)
        return self.s.submit(*intent)

    def armed(self):
        self.queue()
        epoch = self.s.claim("task-1", "slot-1")["epoch"]
        self.assertIs(self.s.arm("task-1", epoch), True)
        return epoch

    def test_submit_cannot_create_or_edit_grant(self):
        with self.assertRaises(self.Error):
            self.s.submit(*BASE)
        self.s.seed_fixture_approval(*BASE)
        for i, replacement in ((1, "other-task"), (2, "other-slot"), (3, "f" * 64)):
            altered = list(BASE)
            altered[i] = replacement
            with self.assertRaises(self.Error):
                self.s.submit(*altered)
            with self.assertRaises(self.Error):
                self.s.seed_fixture_approval(*altered)
        self.assertEqual(self.s.submit(*BASE)["state"], "QUEUED")

    def test_submit_exact_replay_after_reopen_has_one_outbox_row(self):
        first = self.queue()
        self.assertEqual((first["revision"], first["epoch"], first["held"], first["spent"]),
                         (1, 0, False, False))
        self.assertEqual(self.Store(self.path).submit(*BASE), first)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0], 1)

    def test_outbox_failure_rolls_back_task_and_approval_consumption(self):
        self.s.seed_fixture_approval(*BASE)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TRIGGER inject BEFORE INSERT ON outbox "
                       "BEGIN SELECT RAISE(ABORT, 'fixture-injection'); END")
        with self.assertRaises((sqlite3.DatabaseError, self.Error)):
            self.s.submit(*BASE)
        with self.assertRaises(self.Error):
            self.s.snapshot("task-1")
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("DROP TRIGGER inject")
        self.assertEqual(self.s.submit(*BASE)["revision"], 1)

    def test_stale_epoch_cannot_close_or_arm_a_replacement_claim(self):
        self.queue()
        with self.assertRaises(self.Error):
            self.s.claim("task-1", "wrong-slot")
        first = self.s.claim("task-1", "slot-1")
        back = self.s.close_claim("task-1", first["epoch"])
        second = self.s.claim("task-1", "slot-1")
        self.assertEqual([x["revision"] for x in (first, back, second)], [2, 3, 4])
        self.assertGreater(second["epoch"], first["epoch"])
        for fn in (self.s.close_claim, self.s.arm):
            with self.assertRaises(self.Error):
                fn("task-1", first["epoch"])
        self.assertTrue(self.s.arm("task-1", second["epoch"]))

    def test_pause_fences_old_claim_on_resume_and_does_not_unspend(self):
        self.queue()
        old = self.s.claim("task-1", "slot-1")["epoch"]
        self.s.set_paused(True)
        with self.assertRaises(self.Error):
            self.s.arm("task-1", old)
        with self.assertRaises(self.Error):
            self.Store(self.path).claim("task-1", "slot-1")
        self.s.set_paused(False)
        with self.assertRaises(self.Error):
            self.s.arm("task-1", old)
        new = self.s.claim("task-1", "slot-1")["epoch"]
        self.assertTrue(self.s.arm("task-1", new))
        self.s.set_paused(True)
        self.assertFalse(self.s.arm("task-1", new))
        self.assertEqual(self.s.snapshot("task-1")["state"], "UNKNOWN")

    def test_concurrent_arm_two_connections_one_winner_and_one_revision(self):
        self.queue()
        epoch = self.s.claim("task-1", "slot-1")["epoch"]
        peers = [self.Store(self.path), self.Store(self.path)]
        barrier = Barrier(2)

        def run(peer):
            barrier.wait(timeout=10)
            return peer.arm("task-1", epoch)

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(run, peers), [True, False])
        self.assertEqual(self.s.snapshot("task-1")["revision"], 3)

    def test_loss_of_arm_reply_retains_spent_hold_on_restart(self):
        epoch = self.armed()
        peer = self.Store(self.path)
        self.assertIs(peer.arm("task-1", epoch), False)
        with self.assertRaises(self.Error):
            peer.close_claim("task-1", epoch)
        receipt = peer.snapshot("task-1")
        self.assertEqual((receipt["state"], receipt["held"], receipt["spent"]),
                         ("UNKNOWN", True, True))
        self.queue(NEXT)
        with self.assertRaises(self.Error):
            peer.claim("task-2", "slot-1")

    def test_completed_and_ceased_release_not_result_only(self):
        epoch = self.armed()
        partial = self.s.record_fact("task-1", "C", "1" * 64)
        self.assertEqual((partial["state"], partial["held"]), ("UNKNOWN", True))
        self.assertEqual(self.s.record_fact("task-1", "C", "1" * 64), partial)
        full = self.s.record_fact("task-1", "E", "2" * 64)
        self.assertEqual((full["state"], full["held"], full["spent"]),
                         ("RELEASED", False, True))
        self.assertEqual(full["facts"], {"C": "1" * 64, "E": "2" * 64})
        self.assertFalse(self.s.arm("task-1", epoch))
        self.queue(NEXT)
        self.assertEqual(self.s.claim("task-2", "slot-1")["state"], "CLAIMED")

    def test_nonexecution_alone_does_not_exclude_late_start(self):
        self.armed()
        self.assertTrue(self.s.record_fact("task-1", "N", "1" * 64)["held"])
        s = self.s.record_fact("task-1", "L", "2" * 64)
        self.assertEqual((s["state"], s["held"], s["spent"]), ("RELEASED", False, True))

    def test_mixed_evidence_cannot_release_and_conflict_is_persistent(self):
        self.armed()
        self.assertTrue(self.s.record_fact("task-1", "E", "1" * 64)["held"])
        self.assertTrue(self.s.record_fact("task-1", "N", "2" * 64)["held"])
        self.assertEqual(self.s.record_fact("task-1", "C", "3" * 64)["state"], "CONFLICT")
        self.assertTrue(self.Store(self.path).record_fact("task-1", "L", "4" * 64)["held"])

    def test_explicit_late_conflict_quarantines_even_existing_next_claim(self):
        self.armed()
        self.s.record_fact("task-1", "C", "1" * 64)
        self.s.record_fact("task-1", "E", "2" * 64)
        self.queue(NEXT)
        epoch = self.s.claim("task-2", "slot-1")["epoch"]
        late = self.s.record_fact("task-1", "X", "3" * 64)
        self.assertEqual((late["state"], late["held"]), ("CONFLICT", True))
        with self.assertRaises(self.Error):
            self.s.arm("task-2", epoch)

    def test_record_fact_does_not_edit_existing_evidence_or_prearm_release(self):
        self.queue()
        with self.assertRaises(self.Error):
            self.s.record_fact("task-1", "C", "1" * 64)
        epoch = self.s.claim("task-1", "slot-1")["epoch"]
        self.s.arm("task-1", epoch)
        self.s.record_fact("task-1", "C", "1" * 64)
        with self.assertRaises(self.Error):
            self.s.record_fact("task-1", "C", "2" * 64)
        self.assertEqual(self.s.snapshot("task-1")["facts"], {"C": "1" * 64})

    def test_invalid_facts_and_boolean_epoch_do_not_mutate_task(self):
        self.queue()
        claimed = self.s.claim("task-1", "slot-1")
        with self.assertRaises(self.Error):
            self.s.arm("task-1", True)
        self.assertEqual(self.s.snapshot("task-1"), claimed)
        self.assertTrue(self.s.arm("task-1", claimed["epoch"]))
        before = self.s.snapshot("task-1")
        for fact, digest in (("PASS", "2" * 64), ("C", "bad"), ("N", "A" * 64)):
            with self.assertRaises(self.Error):
                self.s.record_fact("task-1", fact, digest)
        self.assertEqual(self.s.snapshot("task-1"), before)
