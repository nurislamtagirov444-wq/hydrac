"""Local deterministic relay tests; no accounts, providers, network or CI calls."""
import concurrent.futures
import json
import os
import sqlite3
from pathlib import Path
import tempfile
import unittest

from ssfx.coordination import InvalidEvent
from ssfx.relay_protocol import RelayStore

ROSTER = {
    "trusted-coord": ("c", "coord-team", "coordinator"),
    "trusted-lead": ("a", "team-a", "lead"),
    "trusted-worker": ("w", "team-a", "worker"),
    "trusted-verifier": ("v", "team-v", "verifier"),
}
REPO, BASE, HEAD = "fixture-owner/fixture-repo", "a" * 40, "b" * 40
PR = f"https://github.com/{REPO}/pull/7"
CI = f"https://github.com/{REPO}/actions/runs/99"
COMMIT = f"https://github.com/{REPO}/commit/{HEAD}"


def event(template_kind, eid=None, **extra):
    identity = {"assign": ("c", "coord-team", "team-a", "assigned"),
                "ack": ("a", "team-a", "c", "acknowledged"),
                "start": ("w", "team-a", "c", "running"),
                "submit": ("a", "team-a", "c", "review"),
                "verify": ("v", "team-v", "team-a", "verified")}
    who, team, to, status = identity[template_kind]
    obj = {"protocol": "ssfx/1", "event_id": eid or template_kind, "from": who, "team": team,
           "to": to, "task": "T1", "kind": template_kind, "base_sha": BASE,
           "status": status, "evidence": []}
    if template_kind == "assign":
        obj["paths"] = ["src/synthetic"]
    obj.update(extra)
    return json.dumps(obj)


class RelayTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "relay.db"
        self.store = self.open()

    def open(self):
        return RelayStore(self.path, ROSTER, REPO)

    def test_persistence_duplicates_collision_and_rejection_are_atomic(self):
        write = self.store.append
        self.assertTrue(write("trusted-coord", event("assign")))
        self.assertFalse(self.open().append("trusted-coord", event("assign")))
        with self.assertRaises(InvalidEvent):
            write("trusted-coord", event("assign", message="different"))
        with self.assertRaises(InvalidEvent):
            write("trusted-worker", event("ack"))
        with self.assertRaises(InvalidEvent):
            write("trusted-lead", '{"event_id":"x","event_id":"y"}')
        self.assertEqual(self.open().snapshot()["accepted_events"], 1)

    def test_concurrent_redeliveries(self):
        def append_once(_):
            return self.store.append("trusted-coord", event("assign"))
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            result = list(pool.map(append_once, range(16)))
        self.assertEqual(sum(result), 1)
        self.assertEqual(self.store.snapshot()["tasks"], 1)

    def test_verified_ci_replays_but_runtime_is_unverified(self):
        self.store.append("trusted-coord", event("assign"))
        self.store.append("trusted-lead", event("ack"))
        self.store.append("trusted-worker", event("start"))
        self.store.append("trusted-lead", event("submit", evidence=[PR, COMMIT], paths=["src/synthetic/a.py"]))
        verify = event("verify", evidence=[CI])
        with self.assertRaises(InvalidEvent):
            self.store.append("trusted-verifier", verify)
        with self.assertRaises(InvalidEvent):
            self.store.append("trusted-verifier", verify, [("T1", BASE, "c"*40, CI)])
        self.assertTrue(self.store.append("trusted-verifier", verify, [("T1", BASE, HEAD, CI)]))
        fresh = self.open()
        self.assertFalse(fresh.append("trusted-verifier", verify))
        snap = fresh.snapshot()
        self.assertEqual(snap["accepted_events"], 5)
        self.assertEqual(snap["states"], {"verified": 1})
        self.assertEqual(snap["workers_reported_started"], 1)
        self.assertEqual(snap["ci_verified_tasks"], 1)
        self.assertEqual(snap["runtime_verified_workers"], 0)
        self.assertEqual(snap["runtime_verification"], "not_connected")

    def test_untrusted_is_separate_and_content_is_not_stored(self):
        s, digest = self.store, "3" * 64
        self.assertTrue(s.record_untrusted("gh-1", digest, "github"))
        self.assertFalse(s.record_untrusted("gh-1", digest, "github"))
        with self.assertRaises(InvalidEvent):
            s.record_untrusted("gh-1", "5" * 64, "github")
        with self.assertRaises(InvalidEvent):
            s.record_untrusted("gh-2", "not-a-digest", "github")
        with self.assertRaises(InvalidEvent):
            s.append("github", event("assign"))
        snap = self.open().snapshot()
        self.assertEqual((snap["unverified_deliveries"], snap["accepted_events"], snap["tasks"]),
                         (1, 0, 0))
        self.assertNotIn(digest, json.dumps(snap))

    @unittest.skipUnless(os.name == "posix", "POSIX mode preflight; Windows ACL is host responsibility")
    def test_existing_broad_file_and_writable_parent_rejected(self):
        unsafe = Path(self.temp.name) / "broad.db"
        unsafe.write_bytes(b"fixture")
        unsafe.chmod(0o666)
        with self.assertRaises(InvalidEvent):
            RelayStore(unsafe, ROSTER, REPO)
        self.assertEqual(unsafe.read_bytes(), b"fixture")
        self.assertFalse(Path(str(unsafe) + "-wal").exists())
        shared = Path(self.temp.name) / "shared"
        shared.mkdir()
        shared.chmod(0o777)
        with self.assertRaises(InvalidEvent):
            RelayStore(shared / "events.db", ROSTER, REPO)
        self.assertFalse((shared / "events.db").exists())

    def test_existing_symlink_target_is_not_opened(self):
        alias = Path(self.temp.name) / "alias.sqlite"
        before = self.store.snapshot()
        try:
            alias.symlink_to(self.path)
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation unavailable")
        with self.assertRaises(InvalidEvent):
            RelayStore(alias, ROSTER, REPO)
        self.assertTrue(alias.is_symlink())
        self.assertEqual(self.store.snapshot(), before)

    def test_transport_source_labels_are_opaque_not_addresses(self):
        for label in ("person@example.invalid", "https://example.invalid/a"):
            with self.subTest(label=label), self.assertRaises(InvalidEvent):
                self.store.record_untrusted("delivery", "3"*64, label)
        self.assertTrue(self.store.record_untrusted("delivery", "3"*64, "mailbox-a"))
        self.assertEqual(self.store.snapshot()["unverified_deliveries"], 1)

    def test_block_resume_remains_report_not_runtime_authorization(self):
        self.store.append("trusted-coord", event("assign"))
        self.store.append("trusted-worker", event("start"))
        self.store.append("trusted-lead", event("ack", "block", kind="block", status="blocked"))
        self.store.append("trusted-worker", event("start", "reported-resume"))
        snap = self.store.snapshot()
        self.assertEqual(snap["states"], {"running": 1})
        self.assertEqual(snap["workers_reported_started"], 1)
        self.assertEqual(snap["runtime_verified_workers"], 0)
        self.assertEqual(snap["runtime_verified_tasks"], 0)

    def test_legacy_reject_replays_but_new_unbound_reject_fails_closed(self):
        self.store.append("trusted-coord", event("assign"))
        self.store.append("trusted-worker", event("start"))
        self.store.append("trusted-lead", event("submit", evidence=[PR, COMMIT],
                                                paths=["src/synthetic/a.py"]))
        legacy = event("verify", "legacy-reject", kind="reject", status="blocked", evidence=[CI])
        # Synthetic pre-upgrade durable row, not a new untrusted event.
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO ssfx_relay_events(event_id,source,payload,checked_ci) VALUES(?,?,?,?)",
                       ("legacy-reject", "trusted-verifier", legacy, "[]"))
        self.assertEqual(self.open().snapshot()["states"], {"blocked": 1})
        self.assertFalse(self.store.append("trusted-verifier", legacy))
        self.store.append("trusted-worker", event("start", "reported-resume2"))
        self.store.append("trusted-lead", event("submit", "submit2", evidence=[PR, COMMIT],
                                                paths=["src/synthetic/a.py"]))
        with self.assertRaises(InvalidEvent):
            self.store.append("trusted-verifier", event("verify", "late-unbound", kind="reject",
                                                       status="blocked", evidence=[CI]))
        self.assertEqual(self.open().snapshot()["states"], {"review": 1})
        self.assertTrue(self.store.append("trusted-verifier", event("verify", "bound-reject",
                        kind="reject", status="blocked", evidence=[CI, COMMIT], submission_id="submit2")))
        snap = self.open().snapshot()
        self.assertEqual(snap["states"], {"blocked": 1})
        self.assertEqual(snap["runtime_verified_tasks"], 0)

    def test_reopening_with_different_authorization_fails_closed(self):
        self.store.append("trusted-coord", event("assign"))
        with self.assertRaises(InvalidEvent):
            RelayStore(self.path, ROSTER, "other-owner/other-repo")
        other = dict(ROSTER)
        other["trusted-worker"] = ("another-worker", "team-a", "worker")
        with self.assertRaises(InvalidEvent):
            RelayStore(self.path, other, REPO)
        self.assertEqual(self.open().snapshot()["accepted_events"], 1)


if __name__ == "__main__":
    unittest.main()
