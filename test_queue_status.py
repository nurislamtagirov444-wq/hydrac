"""Read-only queue snapshots: tests use only disposable SQLite journals."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from jobs import JobStore
from queue_status import job_status, queue_summary


class QueueStatusTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.path = self.root / "jobs.db"
        self.work = str(self.root / "first")
        self.other_work = str(self.root / "second")

    def claim(self, store, job_id, digest, *, workspace=None, state="running"):
        row = store.claim(job_id, "codex", "fixture-"+job_id, workspace or self.work,
                          digest * 64, "gpt-demo", "high", "read-only")
        if state != "running":
            code = {"completed": 0, "known_failure": 3, "unknown": None}[state]
            row = store.finish(job_id, state, code, str(self.root / "result.txt"))
        return row

    def test_absent_does_not_create_any_directory_or_db(self):
        target = self.root / "not-created" / "state" / "jobs.db"
        summary = queue_summary(target)
        self.assertEqual(summary["state"], "absent")
        self.assertIsNone(summary["counts"])
        self.assertFalse(summary["dispatch"])
        self.assertEqual(job_status(target, "new")["state"], "absent")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_missing_db_in_existing_parent_does_not_create(self):
        self.assertEqual(queue_summary(self.path)["state"], "absent")
        self.assertEqual(job_status(self.path, "new")["state"], "absent")
        self.assertFalse(self.path.exists())

    def test_valid_empty_store_distinct_from_absent(self):
        JobStore(self.path)
        before = self.path.read_bytes()
        result = queue_summary(self.path)
        self.assertEqual(result["state"], "ok")
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["unresolved"], 0)
        self.assertEqual(result["counts"], dict.fromkeys(
            ("running", "completed", "known_failure", "unknown"), 0))
        self.assertEqual(result["recent"], [])
        self.assertEqual(result["holds"], [])
        self.assertEqual(self.path.read_bytes(), before)

    def test_counts_all_when_recent_and_hold_output_truncated(self):
        s = JobStore(self.path)
        self.claim(s, "hold-old", "a", state="unknown")
        self.claim(s, "running-now", "b")
        self.claim(s, "failed", "c", state="known_failure")
        self.claim(s, "latest", "d", state="completed")
        before = self.path.read_bytes()
        summary = queue_summary(self.path, limit=1)
        self.assertEqual(summary["state"], "ok")
        self.assertEqual(summary["total"], 4)
        self.assertEqual(summary["unresolved"], 2)
        self.assertEqual(summary["counts"], dict.fromkeys(
            ("running", "completed", "known_failure", "unknown"), 1))
        self.assertTrue(summary["truncated"])
        self.assertTrue(summary["holds_truncated"])
        self.assertEqual(len(summary["recent"]), 1)
        self.assertEqual(len(summary["holds"]), 1)
        self.assertEqual(summary["recent"][0]["job_id"], "latest")
        self.assertEqual(summary["holds"][0]["job_id"], "running-now")
        self.assertEqual(self.path.read_bytes(), before)

    def test_old_unknown_not_hidden_by_recent_completed_jobs(self):
        s = JobStore(self.path)
        self.claim(s, "unknown-old", "a", state="unknown")
        self.claim(s, "completed-one", "b", state="completed")
        self.claim(s, "completed-two", "c", state="completed")
        result = queue_summary(self.path, limit=1)
        self.assertEqual(result["recent"][0]["job_id"], "completed-two")
        self.assertEqual(result["holds"][0]["job_id"], "unknown-old")
        self.assertEqual(result["unresolved"], 1)
        self.assertFalse(result["holds_truncated"])

    def test_single_status_has_no_sensitive_paths_hash_or_profile(self):
        s = JobStore(self.path)
        row = self.claim(s, "observed", "a", state="unknown")
        result = job_status(self.path, "observed")
        self.assertEqual(result["state"], "unknown")
        self.assertEqual(result["action"], "reconcile_original_without_retry")
        self.assertFalse(result["dispatch"])
        data = json.dumps(result)
        for key in ("workspace", "prompt_sha256", "result_path", "profile_label"):
            self.assertNotIn(key, result)
        self.assertNotIn(row["prompt_sha256"], data)
        self.assertNotIn("result.txt", data)

    def test_running_and_unknown_never_become_retryable_by_reading(self):
        s = JobStore(self.path)
        self.claim(s, "first", "a")
        baseline = self.path.read_bytes()
        self.assertEqual(job_status(self.path, "first")["action"],
                         "wait_or_reconcile_original_without_retry")
        self.assertEqual(self.path.read_bytes(), baseline)
        s.finish("first", "unknown", None, None)
        baseline = self.path.read_bytes()
        self.assertEqual(job_status(self.path, "first")["action"],
                         "reconcile_original_without_retry")
        self.assertEqual(self.path.read_bytes(), baseline)
        with self.assertRaises(ValueError):
            self.claim(s, "new-alias", "a")
        self.assertEqual(len(s.list()), 1)

    def test_workspace_scope_applies_to_counts_and_rows(self):
        s = JobStore(self.path)
        self.claim(s, "public", "a")
        self.claim(s, "private", "b", workspace=self.other_work, state="unknown")
        scoped = queue_summary(self.path, workspace=self.work)
        self.assertEqual(scoped["total"], 1)
        self.assertEqual(scoped["unresolved"], 1)
        self.assertEqual(scoped["counts"]["unknown"], 0)
        self.assertEqual(scoped["recent"][0]["job_id"], "public")
        self.assertNotIn("private", json.dumps(scoped))
        self.assertEqual(job_status(self.path, "private", workspace=self.work),
                         job_status(self.path, "nonexistent", workspace=self.work))

    def test_windows_path_aliases_use_journal_scope_key(self):
        s = JobStore(self.path)
        self.claim(s, "window", "a", workspace="C:\\Work\\Sample")
        self.assertEqual(queue_summary(self.path, workspace="c:/work/sample")["total"], 1)
        self.assertEqual(job_status(self.path, "window", workspace="c:/work/sample")["state"],
                         "running")
        self.claim(s, "unix", "b", workspace="/work/Sample")
        self.assertEqual(queue_summary(self.path, workspace="/work/sample")["total"], 0)

    def test_invalid_args_are_blocked_without_io(self):
        for limit in (True, 0, -1, 1001, "1", None):
            with self.subTest(limit=limit):
                self.assertEqual(queue_summary(self.path, limit=limit)["state"], "blocked")
        for workspace in ("", "relative/path", 1, "/x/../y"):
            with self.subTest(workspace=workspace):
                self.assertEqual(queue_summary(self.path, workspace=workspace)["state"], "blocked")
        self.assertEqual(job_status(self.path, "../bad")["state"], "blocked")
        self.assertFalse(self.path.exists())

    def test_corrupt_foreign_and_empty_databases_are_blocked(self):
        foreign = self.root / "foreign.db"
        with closing(sqlite3.connect(foreign)) as conn, conn:
            conn.execute("CREATE TABLE unrelated(note TEXT)")
            conn.execute("INSERT INTO unrelated VALUES('never read')")
        corrupt = self.root / "corrupt.db"
        corrupt.write_bytes(b"not sqlite")
        empty = self.root / "empty.db"
        empty.write_bytes(b"")
        for path in (foreign, corrupt, empty):
            before = path.read_bytes()
            with self.subTest(path=path.name):
                result = queue_summary(path)
                self.assertEqual(result["state"], "blocked")
                self.assertIsNone(result["counts"])
                self.assertFalse(result["dispatch"])
                self.assertEqual(job_status(path, "valid")["state"], "blocked")
                self.assertEqual(path.read_bytes(), before)

    def test_unexpected_schema_not_accepted(self):
        JobStore(self.path)
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("CREATE TABLE extra(flag TEXT)")
        before = self.path.read_bytes()
        self.assertEqual(queue_summary(self.path)["state"], "blocked")
        self.assertEqual(self.path.read_bytes(), before)

    def test_corrupt_old_record_not_hidden_by_limit(self):
        s = JobStore(self.path)
        self.claim(s, "bad-old", "a", state="completed")
        self.claim(s, "recent", "b", state="completed")
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("UPDATE jobs SET model='invalid value' WHERE job_id='bad-old'")
        before = self.path.read_bytes()
        result = queue_summary(self.path, limit=1)
        self.assertEqual(result["state"], "blocked")
        self.assertIsNone(result["counts"])
        self.assertEqual(job_status(self.path, "bad-old")["state"], "blocked")
        self.assertEqual(self.path.read_bytes(), before)

    def test_nonregular_database_path_blocked(self):
        self.path.mkdir()
        self.assertEqual(queue_summary(self.path)["state"], "blocked")
        self.assertEqual(job_status(self.path, "valid")["state"], "blocked")

    def test_linked_path_rejected_when_symlinks_supported(self):
        origin = self.root / "real.db"
        JobStore(origin)
        try:
            self.path.symlink_to(origin)
        except OSError:
            self.skipTest("symlink creation unavailable")
        self.assertEqual(queue_summary(self.path)["state"], "blocked")
        self.assertEqual(job_status(self.path, "valid")["state"], "blocked")

    def test_missing_database_below_linked_directory_rejected(self):
        origin = self.root / "real"
        origin.mkdir()
        link = self.root / "linked"
        try:
            link.symlink_to(origin, target_is_directory=True)
        except OSError:
            self.skipTest("symlink creation unavailable")
        target = link / "missing" / "jobs.db"
        self.assertEqual(queue_summary(target)["state"], "blocked")
        self.assertFalse((origin / "missing").exists())

    def test_write_ahead_log_mode_blocked_without_sidecars(self):
        JobStore(self.path)
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        before = self.path.read_bytes()
        entries = set(self.root.iterdir())
        self.assertEqual(queue_summary(self.path)["state"], "blocked")
        self.assertEqual(job_status(self.path, "valid")["state"], "blocked")
        self.assertEqual(set(self.root.iterdir()), entries)
        self.assertEqual(self.path.read_bytes(), before)

    def test_result_and_failure_neither_automatically_reexecute(self):
        s = JobStore(self.path)
        self.claim(s, "done", "a", state="completed")
        self.claim(s, "failed", "b", state="known_failure")
        self.assertEqual(job_status(self.path, "done")["action"],
                         "review_recorded_result")
        self.assertEqual(job_status(self.path, "failed")["action"],
                         "inspect_failure_before_new_authorized_task")
        self.assertFalse(job_status(self.path, "done")["dispatch"])
        self.assertFalse(job_status(self.path, "failed")["dispatch"])


if __name__ == "__main__":
    unittest.main()
