"""Offline recovery fixture: never use a backup as an admission authority."""
import importlib
import sqlite3
import unittest
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from ssfx.relay_vnext.store import Store

BASE = ("grant-001", "task-001", "slot-001", "a" * 64)


def file_digest(path):
    return sha256(path.read_bytes()).hexdigest()


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        try:
            mod = importlib.import_module("ssfx.relay_vnext.recovery")
        except ModuleNotFoundError as e:
            if e.name != "ssfx.relay_vnext.recovery":
                raise
            self.fail("reconciliation-only fixture view is not implemented")
        self.Recovery, self.Error = mod.RecoveryView, mod.RecoveryError
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.live = self.root / "current.sqlite"
        self.copy = self.root / "copied.sqlite"
        self.s = Store(self.live)

    def test_prearm_backup_is_unknown_freshness_and_not_authority(self):
        self.s.seed_fixture_approval(*BASE)
        self.s.submit(*BASE)
        epoch = self.s.claim("task-001", "slot-001")["epoch"]
        # No open writers. This is a standalone copied fixture, not restore attestation.
        copyfile(self.live, self.copy)
        self.assertIs(self.s.arm("task-001", epoch), True)
        before = file_digest(self.copy)
        live_before = file_digest(self.live)
        recovery = self.Recovery(self.copy)
        manifest = recovery.manifest()
        self.assertEqual((manifest["mode"], manifest["fresh"], manifest["freshness"]),
                         ("RECONCILIATION_ONLY", False, "UNKNOWN"))
        self.assertEqual(manifest["schema_version"], 1)
        status = recovery.status()
        self.assertEqual((status["mode"], status["freshness"]),
                         ("RECONCILIATION_ONLY", "UNKNOWN"))
        only = status["tasks"][0]
        self.assertEqual((only["task_id"], only["state"], only["spent"], only["held"]),
                         ("task-001", "CLAIMED", False, True))
        self.assertEqual(self.s.snapshot("task-001")["state"], "UNKNOWN")
        self.assertIs(self.s.arm("task-001", epoch), False)
        for method in ("seed_fixture_approval", "submit", "claim", "arm", "record_fact",
                       "close_claim", "set_paused", "resume", "restore"):
            self.assertFalse(callable(getattr(recovery, method, None)))
        self.assertEqual(file_digest(self.copy), before)
        self.assertEqual(file_digest(self.live), live_before)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()),
                         ["copied.sqlite", "current.sqlite"])

    def test_fixture_connection_is_query_only_and_file_is_read_only(self):
        copyfile(self.live, self.copy)
        before = file_digest(self.copy)
        recovery = self.Recovery(self.copy)
        with recovery._read() as db:
            self.assertEqual(db.execute("PRAGMA query_only").fetchone()[0], 1)
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute("UPDATE control SET paused=1")
            # query_only is defense in depth; removing it must not make mode=ro writable.
            db.execute("PRAGMA query_only=OFF")
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute("UPDATE control SET paused=1")
        self.assertEqual(file_digest(self.copy), before)

    def test_keyset_status_is_bounded_and_stable_for_same_copy(self):
        for i in (3, 1, 2):
            spec = (f"grant-{i:03}", f"task-{i:03}", "slot-001", str(i) * 64)
            self.s.seed_fixture_approval(*spec)
            self.s.submit(*spec)
        self.s.claim("task-003", "slot-001")
        copyfile(self.live, self.copy)
        recovery = self.Recovery(self.copy)
        first = recovery.status(limit=2)
        self.assertEqual([x["task_id"] for x in first["tasks"]], ["task-001", "task-002"])
        self.assertEqual(first["next_after"], "task-002")
        second = recovery.status(limit=2, after=first["next_after"])
        self.assertEqual([x["task_id"] for x in second["tasks"]], ["task-003"])
        self.assertIsNone(second["next_after"])
        third = recovery.status(limit=2, after="task-003")
        self.assertEqual((third["tasks"], third["next_after"]), ([], None))
        self.assertEqual(recovery.status(limit=2), first)
        for bad in (0, -1, True, 101, "2", 0.1):
            with self.assertRaises(self.Error):
                recovery.status(limit=bad)
        for bad in (True, [], "", "x" * 97):
            with self.assertRaises(self.Error):
                recovery.status(after=bad)

    def test_reject_missing_directory_non_sqlite_legacy_and_wrong_schema(self):
        missing = self.root / "missing.sqlite"
        with self.assertRaises(self.Error):
            self.Recovery(missing)
        self.assertFalse(missing.exists())
        with self.assertRaises(self.Error):
            self.Recovery(self.root)
        garbage = self.root / "garbage.sqlite"
        garbage.write_bytes(b"fixture is not a SQLite database")
        legacy = self.root / "legacy.sqlite"
        with closing(sqlite3.connect(legacy)) as db, db:
            db.execute("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)")
        wrong_app = self.root / "wrong-app.sqlite"
        wrong_version = self.root / "wrong-version.sqlite"
        fake = self.root / "fake-fixture.sqlite"
        copyfile(self.live, fake)
        with closing(sqlite3.connect(fake)) as db, db:
            db.execute("DROP TABLE tasks")
        for path, pragma in ((wrong_app, "PRAGMA application_id=1"),
                             (wrong_version, "PRAGMA user_version=999")):
            copyfile(self.live, path)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute(pragma)
        for bad in (garbage, legacy, wrong_app, wrong_version, fake):
            before = file_digest(bad)
            with self.assertRaises(self.Error):
                self.Recovery(bad)
            self.assertEqual(file_digest(bad), before)

    def test_reject_symlink_and_nonstandalone_copy(self):
        copyfile(self.live, self.copy)
        symlink = self.root / "link.sqlite"
        symlink.symlink_to(self.copy)
        with self.assertRaises(self.Error):
            self.Recovery(symlink)
        nested = self.root / "dir"
        nested.mkdir()
        copyfile(self.live, nested / "journal.sqlite")
        linkdir = self.root / "dir-link"
        linkdir.symlink_to(nested, target_is_directory=True)
        with self.assertRaises(self.Error):
            self.Recovery(linkdir / "journal.sqlite")
        sidecar = Path(str(self.copy) + "-wal")
        sidecar.write_bytes(b"unexpected fixture sidecar")
        before = file_digest(self.copy)
        with self.assertRaises(self.Error):
            self.Recovery(self.copy)
        self.assertEqual(sidecar.read_bytes(), b"unexpected fixture sidecar")
        self.assertEqual(file_digest(self.copy), before)

    def test_missing_after_open_does_not_create_new_file(self):
        copyfile(self.live, self.copy)
        recovery = self.Recovery(self.copy)
        self.copy.unlink()
        for read in (recovery.manifest, recovery.status):
            with self.assertRaises(self.Error):
                read()
        self.assertFalse(self.copy.exists())

    def test_wal_mode_header_without_sidecars_is_not_a_standalone_fixture(self):
        copyfile(self.live, self.copy)
        with closing(sqlite3.connect(self.copy)) as db, db:
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        before = file_digest(self.copy)
        with self.assertRaises(self.Error):
            self.Recovery(self.copy)
        self.assertEqual(file_digest(self.copy), before)
