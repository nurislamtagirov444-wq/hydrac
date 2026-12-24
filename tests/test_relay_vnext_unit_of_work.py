"""Stage 2: one fixture transaction, no authentication or external effect."""
import importlib
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory


INTENT = ("fixture-grant", "fixture-task", "fixture-slot", "a" * 64)


class UnitOfWorkTests(unittest.TestCase):
    def setUp(self):
        mod = importlib.import_module("ssfx.relay_vnext.store")
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "fixture.sqlite"
        self.s = mod.Store(self.path)
        self.Error = mod.RelayError
        for primitive in ("_seed_in", "_submit_in", "_claim_in", "_arm_in", "_fact_in", "_close_claim_in"):
            self.assertTrue(callable(getattr(self.s, primitive, None)),
                            f"missing transaction primitive {primitive}")
        with self.s._tx() as db:
            db.execute("CREATE TABLE fixture_receipts (key TEXT PRIMARY KEY NOT NULL)")

    def count(self, table):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]

    def test_domain_and_receipt_commit_in_one_transaction(self):
        with self.s._tx() as db:
            self.s._seed_in(db, *INTENT)
            queued = self.s._submit_in(db, *INTENT)
            self.assertEqual(queued["state"], "QUEUED")
            epoch = self.s._claim_in(db, "fixture-task", "fixture-slot")["epoch"]
            self.assertIs(self.s._arm_in(db, "fixture-task", epoch), True)
            self.assertIs(self.s._arm_in(db, "fixture-task", epoch), False)
            self.s._fact_in(db, "fixture-task", "C", "1" * 64)
            release = self.s._fact_in(db, "fixture-task", "E", "2" * 64)
            self.assertEqual((release["state"], release["spent"], release["held"]),
                             ("RELEASED", True, False))
            db.execute("INSERT INTO fixture_receipts VALUES(?)", ("fixture-receipt",))
            # Other connections must not observe uncommitted domain or receipt rows.
            self.assertEqual(self.count("tasks"), 0)
            self.assertEqual(self.count("fixture_receipts"), 0)
        self.assertEqual(self.s.snapshot("fixture-task"), release)
        for table, rows in (("approvals", 1), ("tasks", 1), ("outbox", 1),
                            ("facts", 2), ("fixture_receipts", 1)):
            self.assertEqual(self.count(table), rows)

    def test_rollback_grant_task_outbox_arm_facts_receipt_together(self):
        with self.assertRaises(RuntimeError):
            with self.s._tx() as db:
                self.s._seed_in(db, *INTENT)
                self.s._submit_in(db, *INTENT)
                epoch = self.s._claim_in(db, "fixture-task", "fixture-slot")["epoch"]
                self.assertIs(self.s._arm_in(db, "fixture-task", epoch), True)
                self.s._fact_in(db, "fixture-task", "N", "1" * 64)
                db.execute("INSERT INTO fixture_receipts VALUES(?)", ("fixture-receipt",))
                raise RuntimeError("fixture late failure")
        for table in ("approvals", "tasks", "outbox", "facts", "fixture_receipts"):
            self.assertEqual(self.count(table), 0)
        with self.assertRaises(self.Error):
            self.s.submit(*INTENT)
        self.s.seed_fixture_approval(*INTENT)
        self.assertEqual(self.s.submit(*INTENT)["state"], "QUEUED")

    def test_outbox_trigger_abort_does_not_commit_earlier_mutations(self):
        with self.s._tx() as db:
            db.execute("CREATE TRIGGER fixture_abort BEFORE INSERT ON outbox "
                       "BEGIN SELECT RAISE(ABORT, 'fixture injection'); END")
        with self.assertRaises(sqlite3.DatabaseError):
            with self.s._tx() as db:
                db.execute("INSERT INTO fixture_receipts VALUES(?)", ("before-task",))
                self.s._seed_in(db, *INTENT)
                self.s._submit_in(db, *INTENT)
        for table in ("approvals", "tasks", "outbox", "fixture_receipts"):
            self.assertEqual(self.count(table), 0)

    def test_in_transaction_validation_is_not_bypassed(self):
        self.s.seed_fixture_approval(*INTENT)
        self.s.submit(*INTENT)
        original = self.s.snapshot("fixture-task")
        for bad in (("other-task", "fixture-slot"),
                    ("fixture-task", "wrong-slot")):
            with self.assertRaises(self.Error):
                with self.s._tx() as db:
                    self.s._claim_in(db, *bad)
        with self.assertRaises(self.Error):
            with self.s._tx() as db:
                self.s._submit_in(db, INTENT[0], INTENT[1], INTENT[2], "bad")
        self.assertEqual(self.s.snapshot("fixture-task"), original)
        epoch = self.s.claim("fixture-task", "fixture-slot")["epoch"]
        claimed = self.s.snapshot("fixture-task")
        with self.assertRaises(self.Error):
            with self.s._tx() as db:
                self.s._arm_in(db, "fixture-task", True)
        with self.assertRaises(self.Error):
            with self.s._tx() as db:
                self.s._fact_in(db, "fixture-task", "C", "1" * 64)
        self.assertEqual(self.s.snapshot("fixture-task"), claimed)
        self.s.arm("fixture-task", epoch)
        with self.assertRaises(self.Error):
            with self.s._tx() as db:
                self.s._fact_in(db, "fixture-task", "X", "not-a-sha")

    def test_pause_fences_in_transaction_arm_and_claim_too(self):
        self.s.seed_fixture_approval(*INTENT)
        self.s.submit(*INTENT)
        old = self.s.claim("fixture-task", "fixture-slot")["epoch"]
        self.s.set_paused(True)
        with self.assertRaises(self.Error):
            with self.s._tx() as db:
                self.s._arm_in(db, "fixture-task", old)
        with self.assertRaises(self.Error):
            with self.s._tx() as db:
                self.s._claim_in(db, "fixture-task", "fixture-slot")
        self.s.set_paused(False)
        with self.s._tx() as db:
            fresh = self.s._claim_in(db, "fixture-task", "fixture-slot")["epoch"]
            self.assertGreater(fresh, old)
            self.assertIs(self.s._arm_in(db, "fixture-task", fresh), True)
        self.assertIs(self.s.snapshot("fixture-task")["spent"], True)

    def test_prearm_close_can_be_atomic_with_revocation_marker(self):
        self.s.seed_fixture_approval(*INTENT)
        self.s.submit(*INTENT)
        old = self.s.claim("fixture-task", "fixture-slot")["epoch"]
        with self.assertRaises(RuntimeError):
            with self.s._tx() as db:
                closed = self.s._close_claim_in(db, "fixture-task", old)
                self.assertEqual((closed["state"], closed["held"], closed["spent"]),
                                 ("QUEUED", False, False))
                db.execute("INSERT INTO fixture_receipts VALUES(?)", ("revoke-marker",))
                raise RuntimeError("fixture failed revoke")
        self.assertEqual(self.s.snapshot("fixture-task")["state"], "CLAIMED")
        self.assertEqual(self.count("fixture_receipts"), 0)
        with self.s._tx() as db:
            self.s._close_claim_in(db, "fixture-task", old)
            db.execute("INSERT INTO fixture_receipts VALUES(?)", ("revoke-marker",))
        self.assertEqual(self.s.snapshot("fixture-task")["state"], "QUEUED")
        self.assertEqual(self.count("fixture_receipts"), 1)
        new = self.s.claim("fixture-task", "fixture-slot")["epoch"]
        self.assertGreater(new, old)
        with self.assertRaises(self.Error):
            with self.s._tx() as db:
                self.s._close_claim_in(db, "fixture-task", old)
        self.s.arm("fixture-task", new)
        with self.assertRaises(self.Error):
            with self.s._tx() as db:
                self.s._close_claim_in(db, "fixture-task", new)
