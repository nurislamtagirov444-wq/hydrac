"""Independent KR for the LOCAL synthetic FixtureService transaction boundary.

Only fictional roles, tasks, receipts and a temporary SQLite DB. Assertions do
not establish OAuth, observer independence, remote execution, or failover.
"""
from contextlib import closing
from hashlib import sha256
import importlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from ssfx.relay_vnext.security import Assignment, Grant, HostIdentity, SecurityError
from ssfx.relay_vnext.store import RelayError


def digest(s):
    return sha256(s.encode("ascii")).hexdigest()


class FixtureServiceKR(unittest.TestCase):
    def setUp(self):
        try:
            mod = importlib.import_module("ssfx.relay_vnext.service")
        except ModuleNotFoundError as e:
            if e.name not in ("ssfx.relay_vnext", "ssfx.relay_vnext.service"):
                raise
            self.fail("fixture service is not implemented")
        self.Service = mod.FixtureService
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "relay-fixture.db"
        self.s = self.Service(self.path)
        self.a = Assignment("p", "q", "t1", "w", "o", "r", "a")
        for subject, role in (("c", "coordinator"), ("w", "worker"),
                              ("o", "observer"), ("r", "reviewer"),
                              ("a", "adapter"), ("outsider", "worker")):
            self.s.configure_grant(Grant(subject, "p", "q", role, 1))
        self.seed(self.a)

    def seed(self, a, d=None):
        d = digest("logical-action:" + a.task) if d is None else d
        payload = {"approval_id": "approval-" + a.task, "task_id": a.task,
                   "recipient": a.worker, "digest": d}
        self.s.seed_fixture(a, payload["approval_id"], d)
        return payload

    def request(self, method, *, a=None, key="op", version=0):
        a = self.a if a is None else a
        r = {"v": 1, "method": method, "project": a.project, "queue": a.queue}
        if method != "submit":
            r["task"] = a.task
        if method != "status":
            r.update(key=key, version=version)
        return json.dumps(r, separators=(",", ":"), sort_keys=True).encode("ascii")

    def invoke(self, method, who, payload=None, *, a=None, key="op", version=0,
               channel="member", service=None, identity_epoch=1):
        s = self.s if service is None else service
        return s.handle(self.request(method, a=a, key=key, version=version),
                        {} if payload is None else payload,
                        HostIdentity(who, identity_epoch, channel))

    def status(self, a=None, *, service=None):
        return self.invoke("status", "c", a=a, service=service)

    def deny(self, fn, *args, **kwargs):
        with self.assertRaises(SecurityError) as cm:
            fn(*args, **kwargs)
        self.assertEqual(cm.exception.code, "denied")

    def rejected(self, fn, *args, **kwargs):
        with self.assertRaises((SecurityError, RelayError)):
            fn(*args, **kwargs)

    def submit(self, a=None, *, service=None):
        a = self.a if a is None else a
        p = {"approval_id": "approval-" + a.task, "task_id": a.task,
             "recipient": a.worker, "digest": digest("logical-action:" + a.task)}
        return self.invoke("submit", "c", p, a=a, key="submit-" + a.task,
                           service=service)

    def claim(self, a=None):
        a = self.a if a is None else a
        return self.invoke("claim", a.worker, a=a, key="claim-" + a.task,
                           version=self.status(a)["revision"])

    def arm(self, claimed, *, a=None, key=None, service=None):
        a = self.a if a is None else a
        return self.invoke("report.arm", a.adapter, {"epoch": claimed["epoch"]},
                           a=a, key=key or "arm-" + a.task,
                           version=claimed["revision"], channel="internal",
                           service=service)

    def fact(self, letter, a=None):
        a = self.a if a is None else a
        return self.invoke("report.receipt", a.observer,
                           {"fact": letter, "evidence_sha256": digest(a.task + ":" + letter)},
                           a=a, key=a.task + "-" + letter,
                           version=self.status(a)["revision"], channel="internal")

    def rows(self, table):
        # Hard-coded test tables only; no external SQL inputs or real data.
        assert table in ("tasks", "outbox", "service_replies")
        with closing(sqlite3.connect(self.path)) as db:
            return sorted(db.execute("SELECT * FROM " + table).fetchall(), key=repr)

    def inject(self, method):
        assert method in ("submit", "report.arm")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TRIGGER kr_fault BEFORE INSERT ON service_replies "
                       "WHEN NEW.method = '" + method + "' "
                       "BEGIN SELECT RAISE(ABORT, 'fixture reply insertion fault'); END")

    def drop_injection(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DROP TRIGGER kr_fault")

    def test_foreign_object_and_absence_are_identical_across_project_queue_and_assignment(self):
        queued = self.submit()
        # A caller really holds a grant in each queried scope, but still has
        # no assignment on the protected object there. Same public denial for
        # absent and foreign IDs; unlike an ungranted request this exercises
        # object filtering as well as actor authorization.
        for project, queue in (("p", "q"), ("p2", "q"), ("p", "q2")):
            subject = "outsider"
            if (project, queue) != ("p", "q"):
                self.s.configure_grant(Grant(subject, project, queue, "worker", 1))
            for task in ("t1", "not-present"):
                selected = Assignment(project, queue, task, subject, "o", "r", "a")
                with self.subTest(project=project, queue=queue, task=task):
                    self.deny(self.invoke, "status", subject, a=selected)
                    self.deny(self.invoke, "claim", subject, a=selected,
                              key="foreign-" + task, version=queued["revision"])
        self.assertEqual(self.status(), queued)
        self.assertEqual(len(self.rows("outbox")), 1)

    def test_same_submit_key_original_reply_only_while_currently_authorized(self):
        queued = self.submit()
        claimed = self.claim()
        peer = self.Service(self.path)
        self.assertEqual(self.submit(service=peer), queued)
        self.assertEqual(self.status(service=peer), claimed)
        original_outbox = self.rows("outbox")
        self.rejected(self.invoke, "submit", "c", {
            "approval_id": "approval-t1", "task_id": "t1", "recipient": "w",
            "digest": digest("changed-action")}, key="submit-t1", service=peer)
        peer.revoke("c", "p", "q")
        self.deny(self.submit)
        self.deny(self.invoke, "status", "c", service=peer)
        # Another assigned, still authorized identity can see actual state.
        self.assertEqual(self.invoke("status", "w"), claimed)
        self.assertEqual(self.rows("outbox"), original_outbox)

    def test_revoke_worker_commits_before_adapter_arm_old_claim_never_spends(self):
        self.submit()
        claimed = self.claim()
        peer = self.Service(self.path)
        peer.revoke("w", "p", "q")
        before = self.status(service=peer)
        self.assertIs(before["spent"], False)
        self.rejected(self.arm, claimed)
        self.assertEqual(self.status(), before)
        self.deny(self.invoke, "claim", "w", key="claim-t1",
                  version=1)
        self.assertIs(self.status()["spent"], False)
        self.assertEqual(len(self.rows("outbox")), 1)

    def test_arm_commits_before_revocations_hold_and_no_replay_after_denial(self):
        self.submit()
        claimed = self.claim()
        first = self.arm(claimed)
        self.assertEqual((first["state"], first["held"], first["spent"]),
                         ("UNKNOWN", True, True))
        peer = self.Service(self.path)
        peer.revoke("w", "p", "q")
        peer.revoke("a", "p", "q")
        still = self.status(service=peer)
        self.assertEqual((still["state"], still["held"], still["spent"]),
                         ("UNKNOWN", True, True))
        self.deny(self.arm, claimed)  # same key cannot recover a stale permission
        self.deny(self.arm, claimed, key="fresh-arm")
        self.assertEqual(self.status(), still)
        # Independent fictional observer remains authorized. Revocation is not
        # proof of stopping work or of nonexecution; a partial fact still holds.
        partial = self.fact("C")
        self.assertEqual((partial["state"], partial["held"], partial["spent"]),
                         ("UNKNOWN", True, True))

    def test_adapter_revoke_first_is_current_authorization_not_stale_cache(self):
        self.submit()
        claimed = self.claim()
        peer = self.Service(self.path)
        peer.revoke("a", "p", "q")
        before = self.status()
        self.deny(self.arm, claimed)
        self.assertEqual(self.status(), before)
        self.assertIs(before["spent"], False)

    def test_cas_and_immutable_reply_do_not_turn_current_snapshot_into_second_arm(self):
        self.submit()
        claimed = self.claim()
        self.rejected(self.invoke, "report.arm", "a", {"epoch": claimed["epoch"]},
                      key="stale-version", version=claimed["revision"]-1, channel="internal")
        self.rejected(self.invoke, "report.arm", "a", {"epoch": True},
                      key="bad-epoch", version=claimed["revision"], channel="internal")
        self.assertEqual(self.status(), claimed)
        original = self.arm(claimed)
        partial = self.fact("N")
        self.assertTrue(partial["held"])
        self.assertEqual(self.arm(claimed), original)
        self.assertEqual(self.status(), partial)
        # A fresh key made with an old version does not mint a new attempt.
        self.rejected(self.arm, claimed, key="fresh-stale")
        self.assertEqual(self.status(), partial)

    def test_worker_and_member_channel_cannot_assert_receipts_then_late_conflict_quarantines(self):
        self.submit()
        first = self.claim()
        pending = self.arm(first)
        fake = {"fact": "N", "evidence_sha256": digest("fabricated")}
        for who, channel in (("w", "internal"), ("o", "member"),
                             ("a", "internal"), ("r", "internal")):
            with self.subTest(who=who, channel=channel):
                self.deny(self.invoke, "report.receipt", who, fake, key="forged",
                          version=pending["revision"], channel=channel)
        self.assertEqual(self.status(), pending)
        # Only the assigned fictional observer is accepted. This is a local
        # test assertion, not a verified independent execution receipt.
        n = self.fact("N")
        self.assertEqual((n["state"], n["held"], n["spent"]), ("UNKNOWN", True, True))
        successor = Assignment("p", "q", "t2", "w", "o", "r", "a")
        self.seed(successor)
        queued = self.submit(successor)
        self.rejected(self.claim, successor)
        self.assertEqual(self.status(successor), queued)
        nl = self.fact("L")
        self.assertEqual((nl["state"], nl["held"], nl["spent"]),
                         ("RELEASED", False, True))
        next_claim = self.claim(successor)
        cx = self.fact("C")
        self.assertEqual((cx["state"], cx["held"], cx["spent"]),
                         ("CONFLICT", True, True))
        self.rejected(self.arm, next_claim, a=successor)
        self.assertIs(self.status(successor)["spent"], False)
        self.assertTrue(self.Service(self.path).handle(
            self.request("status"), {}, HostIdentity("w", 1))["held"])

    def test_reply_write_failure_rolls_back_submit_and_immutable_pointer(self):
        before = {name: self.rows(name) for name in ("tasks", "outbox", "service_replies")}
        self.inject("submit")
        with self.assertRaises((SecurityError, RelayError, sqlite3.DatabaseError)):
            self.submit()
        self.assertEqual({name: self.rows(name) for name in before}, before)
        self.drop_injection()
        result = self.submit()
        self.assertEqual((result["revision"], result["state"]), (1, "QUEUED"))
        self.assertEqual(len(self.rows("outbox")), 1)
        frozen = self.rows("outbox")
        self.claim()
        self.assertEqual(self.submit(), result)
        self.assertEqual(self.rows("outbox"), frozen)

    def test_reply_write_failure_rolls_back_arm_tombstone_and_spend(self):
        self.submit()
        claimed = self.claim()
        before = {name: self.rows(name) for name in ("tasks", "outbox", "service_replies")}
        self.inject("report.arm")
        with self.assertRaises((SecurityError, RelayError, sqlite3.DatabaseError)):
            self.arm(claimed)
        self.assertEqual({name: self.rows(name) for name in before}, before)
        self.assertEqual(self.status(), claimed)
        self.drop_injection()
        result = self.arm(claimed)
        self.assertEqual((result["state"], result["held"], result["spent"]),
                         ("UNKNOWN", True, True))
        self.assertEqual(self.arm(claimed), result)
        self.assertEqual(self.rows("outbox"), before["outbox"])


if __name__ == "__main__":
    unittest.main()
