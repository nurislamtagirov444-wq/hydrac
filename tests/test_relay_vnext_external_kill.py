"""Externally interrupted *synthetic* SQLite writer, no transport or OS changes.

Unlike self-exit/crash simulations, the test parent kills only the child it
spawned, at an explicit barrier inside/after the real Service transaction.
All data are fictional and in a new TemporaryDirectory per test. This is
same-file process recovery, not power-loss testing or stale-copy restore.
"""
from contextlib import closing, contextmanager
import json
import multiprocessing as mp
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

from ssfx.relay_vnext.security import Assignment, Grant, HostIdentity, SecurityError
from ssfx.relay_vnext.service import FixtureService


_TIMEOUT = 15
_TABLES = ("approvals", "tasks", "outbox", "facts", "service_grants",
           "service_assignments", "service_claims", "service_replies")


def _request(method, task, key=None, version=None):
    raw = {"v": 1, "method": method, "project": "p", "queue": "q"}
    if method != "submit":
        raw["task"] = task
    if key is not None:
        raw.update(key=key, version=version)
    return json.dumps(raw).encode("utf-8")


def _submit_payload(task):
    return {"approval_id": "approval-" + task, "task_id": task,
            "recipient": "w", "digest": ("a" if task == "t1" else "b") * 64}


def _submit(service, task):
    return service.handle(_request("submit", task, "submit-" + task, 0),
                          _submit_payload(task), HostIdentity("c", 1))


def _claim(service, task):
    return service.handle(_request("claim", task, "claim-" + task, 1),
                          {}, HostIdentity("w", 1))


def _arm(service, key="arm-t1", version=2):
    return service.handle(_request("report.arm", "t1", key, version),
                          {"epoch": 1}, HostIdentity("a", 1, "internal"))


def _status(service, task):
    return service.handle(_request("status", task), {}, HostIdentity("w", 1))


def _ledger(path):
    # Compare complete rows, rather than only counts. All identifiers are
    # constants above; no user input is interpolated into SQL.
    with closing(sqlite3.connect(path, timeout=2)) as db:
        return {name: set(db.execute("SELECT * FROM " + name).fetchall())
                for name in _TABLES}


def _writer(path, method, phase, ready):
    """Spawn-safe child; test-only wrapper around the production unit of work."""
    try:
        service = FixtureService(path)
        real_tx = service._store._tx

        def barrier(stage, staged):
            ready.send(("barrier", os.getpid(), stage, staged))
            # Parent must externally interrupt us. The guard prevents an
            # orphan child waiting indefinitely if the parent fails.
            threading.Event().wait(45)
            raise RuntimeError("parent did not interrupt fixture writer")

        @contextmanager
        def gated_tx(write=True):
            with real_tx(write=write) as db:
                yield db
                # Service has already written its domain rows and saved reply
                # but the real context has NOT yet committed.
                staged = (
                    tuple(db.execute("SELECT state,epoch,revision FROM tasks "
                                     "WHERE task_id='t1'").fetchone()),
                    db.execute("SELECT COUNT(*) FROM outbox "
                               "WHERE task_id='t1'").fetchone()[0],
                    db.execute("SELECT COUNT(*) FROM service_replies "
                               "WHERE method=? AND key=?", (
                                   method, "submit-t1" if method == "submit"
                                   else "arm-t1")).fetchone()[0],
                )
                if phase == "before_commit":
                    barrier(phase, staged)
            # Exiting the preceding real context commits and closes it. The
            # caller of Service.handle has not yet received the reply.
            if phase == "after_commit":
                barrier(phase, staged)

        service._store._tx = gated_tx
        if method == "submit":
            _submit(service, "t1")
        elif method == "report.arm":
            _arm(service)
        else:
            raise AssertionError("unexpected fixture method")
        ready.send(("unexpected_response",))
    except BaseException as exc:
        # Keep child diagnostics bounded and do not echo data or paths.
        ready.send(("child_error", type(exc).__name__))
    finally:
        ready.close()


class ExternalKillTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "fixture.sqlite"
        self.service = FixtureService(self.path)
        for subject, role in (("c", "coordinator"), ("w", "worker"),
                              ("o", "observer"), ("r", "reviewer"),
                              ("a", "adapter")):
            self.service.configure_grant(Grant(subject, "p", "q", role, 1))
        for task in ("t1", "t2"):
            payload = _submit_payload(task)
            self.service.seed_fixture(
                Assignment("p", "q", task, "w", "o", "r", "a"),
                payload["approval_id"], payload["digest"])

    def _start_writer(self, method, phase, expected):
        ctx = mp.get_context("spawn")
        reader, writer = ctx.Pipe(duplex=False)
        proc = ctx.Process(target=_writer, args=(self.path, method, phase, writer),
                           daemon=True)
        self.addCleanup(self._cleanup_child, proc, reader)
        try:
            proc.start()
        finally:
            writer.close()
        self.assertTrue(reader.poll(_TIMEOUT), "child barrier timed out")
        message = reader.recv()
        self.assertEqual(message, ("barrier", proc.pid, phase, expected))
        self.assertNotEqual(proc.pid, os.getpid())
        self.assertTrue(proc.is_alive())
        return proc, reader

    def _cleanup_child(self, proc, reader):
        try:
            if proc.pid is not None:
                if proc.is_alive():
                    proc.kill()
                proc.join(_TIMEOUT)
                self.assertFalse(proc.is_alive(), "fixture child leaked")
                proc.close()
        finally:
            reader.close()

    def _interrupt(self, proc, reader):
        self.assertTrue(proc.is_alive(), "child exited before external interruption")
        proc.kill()  # only this test's own spawned process
        proc.join(_TIMEOUT)
        self.assertFalse(proc.is_alive(), "child did not stop")
        self.assertIsNotNone(proc.exitcode)
        self.assertNotEqual(proc.exitcode, 0)
        # Child never sent the Service response. The parent closed its own
        # writer end immediately after spawn, so EOF cannot be a silent wait.
        self.assertTrue(reader.poll(_TIMEOUT), "child pipe did not close")
        with self.assertRaises(EOFError):
            reader.recv()

    def _assert_busy(self):
        # The parent is an independent process/connection. No change to
        # production Store timeout, no sleeps and no arbitrary host lock.
        with closing(sqlite3.connect(self.path, isolation_level=None,
                                     timeout=0)) as db:
            with self.assertRaises(sqlite3.OperationalError) as caught:
                db.execute("BEGIN IMMEDIATE")
            self.assertIn(caught.exception.sqlite_errorcode & 255,
                          (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED))
            self.assertFalse(db.in_transaction)

    def _assert_unlocked_and_integral(self):
        # Acquire a fresh write reservation immediately after child death.
        # Readback may recover the hot rollback journal; no domain mutation.
        with closing(sqlite3.connect(self.path, isolation_level=None,
                                     timeout=2)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            self.assertEqual(db.execute("PRAGMA quick_check").fetchall(), [("ok",)])
            self.assertIsNone(db.execute("PRAGMA foreign_key_check").fetchone())
            db.rollback()
            self.assertFalse(db.in_transaction)

    def test_external_kill_before_submit_commit_rolls_back_pointer_and_reply(self):
        before = _ledger(self.path)
        proc, reader = self._start_writer("submit", "before_commit", (("QUEUED", 0, 1), 1, 1))
        self._assert_busy()
        self.assertEqual(_ledger(self.path), before)
        self._interrupt(proc, reader)
        self._assert_unlocked_and_integral()
        self.assertEqual(_ledger(self.path), before)
        # This is a new local fixture submission after demonstrated rollback,
        # not permission to retry a possibly external effect.
        peer = FixtureService(self.path)
        first = _submit(peer, "t1")
        self.assertEqual((first["state"], first["revision"]), ("QUEUED", 1))
        committed = _ledger(self.path)
        self.assertEqual(len(committed["tasks"]), 1)
        self.assertEqual(len(committed["outbox"]), 1)
        self.assertEqual(len(committed["service_replies"]), 1)
        self.assertEqual(committed["approvals"], before["approvals"])
        self.assertEqual(_submit(peer, "t1"), first)
        self.assertEqual(_ledger(self.path), committed)

    def test_external_kill_before_arm_commit_leaves_original_claim_unspent(self):
        _submit(self.service, "t1")
        claim = _claim(self.service, "t1")
        before = _ledger(self.path)
        proc, reader = self._start_writer("report.arm", "before_commit",
                                         (("UNKNOWN", 1, 3), 1, 1))
        self._assert_busy()
        self.assertEqual(_ledger(self.path), before)
        self._interrupt(proc, reader)
        self._assert_unlocked_and_integral()
        self.assertEqual(_ledger(self.path), before)
        peer = FixtureService(self.path)
        self.assertEqual(_status(peer, "t1"), claim)
        self.assertEqual((claim["state"], claim["spent"], claim["held"]),
                         ("CLAIMED", False, True))
        first = _arm(peer)
        self.assertEqual((first["state"], first["revision"], first["held"],
                          first["spent"]), ("UNKNOWN", 3, True, True))
        committed = _ledger(self.path)
        self.assertEqual(len(committed["service_replies"]),
                         len(before["service_replies"]) + 1)
        self.assertEqual(committed["outbox"], before["outbox"])
        self.assertEqual(_arm(peer), first)
        self.assertEqual(_ledger(self.path), committed)

    def test_external_kill_after_arm_commit_before_reply_does_not_unspend(self):
        _submit(self.service, "t1")
        _claim(self.service, "t1")
        _submit(self.service, "t2")  # same synthetic capacity label
        before = _ledger(self.path)
        proc, reader = self._start_writer("report.arm", "after_commit",
                                         (("UNKNOWN", 1, 3), 1, 1))
        # Commit completed before the barrier, not merely after a timeout.
        self._assert_unlocked_and_integral()
        committed = _ledger(self.path)
        self.assertEqual(len(committed["service_replies"]),
                         len(before["service_replies"]) + 1)
        self.assertEqual(committed["outbox"], before["outbox"])
        self.assertEqual(committed["service_claims"], before["service_claims"])
        self._interrupt(proc, reader)
        self._assert_unlocked_and_integral()
        self.assertEqual(_ledger(self.path), committed)

        peer = FixtureService(self.path)
        pending = _status(peer, "t1")
        self.assertEqual((pending["state"], pending["epoch"], pending["revision"],
                          pending["held"], pending["spent"]),
                         ("UNKNOWN", 1, 3, True, True))
        # Replay reads the existing historical receipt, never another arm.
        self.assertEqual(_arm(peer), pending)
        with self.assertRaises(SecurityError):
            _arm(peer, key="fresh-arm", version=3)
        with self.assertRaises(SecurityError):
            _claim(peer, "t2")
        successor = _status(peer, "t2")
        self.assertEqual((successor["state"], successor["spent"], successor["revision"]),
                         ("QUEUED", False, 1))
        self.assertEqual(_ledger(self.path), committed)


if __name__ == "__main__":
    unittest.main()
