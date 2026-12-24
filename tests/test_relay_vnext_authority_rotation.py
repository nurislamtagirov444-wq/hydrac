"""Focused local KR regression coverage for synthetic authority rotation.

No account, OAuth, actual external receipt, network, dispatch or restore testing.
These cases supplement an already-GREEN local phase; they are not presumed RED.
"""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from ssfx.relay_vnext.events import encode_pointer, sign_event
from ssfx.relay_vnext.outbox import Outbox
from ssfx.relay_vnext.security import Assignment, Grant, HostIdentity, SecurityError
from ssfx.relay_vnext.service import FixtureService
from ssfx.relay_vnext.store import Store


PARTIES = {"worker": "w", "observer": "o", "reviewer": "r", "adapter": "a"}
FIXTURE_HMAC = b"rotation-fixture-key-never-a-secret"


def digest(label):
    return sha256(label.encode("ascii")).hexdigest()


class FixtureAuthorityRotation(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def fixture(self, name):
        path = self.root / (name + ".sqlite")
        s = FixtureService(path)
        for role, subject in {**PARTIES, "coordinator": "c"}.items():
            s.configure_grant(Grant(subject, "p", "q", role, 1))
        self.seed_and_submit(s, "t")
        return path, s

    def request(self, s, method, actor, payload=None, *, task="t", key="key",
                version=0, epoch=1, channel="member"):
        body = {"v": 1, "method": method, "project": "p", "queue": "q"}
        if method != "submit":
            body["task"] = task
        if method != "status":
            body.update(key=key, version=version)
        return s.handle(json.dumps(body).encode("ascii"),
                        {} if payload is None else payload,
                        HostIdentity(actor, epoch, channel))

    def status(self, s, task="t"):
        return self.request(s, "status", "c", task=task)

    def seed_and_submit(self, s, task):
        a = Assignment("p", "q", task, "w", "o", "r", "a")
        approval, d = "approval-" + task, digest("action-" + task)
        s.seed_fixture(a, approval, d)
        return self.request(s, "submit", "c",
                            {"approval_id": approval, "task_id": task,
                             "recipient": "w", "digest": d},
                            task=task, key="submit-" + task)

    def claim(self, s, version, *, actor_epoch=1, key="claim"):
        return self.request(s, "claim", "w", version=version,
                            epoch=actor_epoch, key=key)

    def arm(self, s, lease, version, *, actor_epoch=1, key="arm"):
        return self.request(s, "report.arm", "a", {"epoch": lease},
                            version=version, epoch=actor_epoch, key=key,
                            channel="internal")

    def denied(self, fn, *args, **kwargs):
        with self.assertRaises(SecurityError) as cm:
            fn(*args, **kwargs)
        self.assertEqual(cm.exception.code, "denied")

    def rows(self, path, *tables):
        allowed = {"outbox", "service_replies", "fixture_event_binding",
                   "fixture_event_seen", "fixture_primary_attempt",
                   "fixture_fallback_attempt"}
        self.assertTrue(set(tables) <= allowed)
        with closing(sqlite3.connect(path)) as db:
            return {t: sorted(db.execute("SELECT * FROM " + t).fetchall(), key=repr)
                    for t in tables}

    def test_direct_authority_rotation_invalidates_existing_claim_in_all_four_roles(self):
        # Four independently initialized local cases; not four real participants.
        # Direct rotation has no explicit revoke step and retains the same role.
        for role, subject in PARTIES.items():
            with self.subTest(role=role):
                path, s = self.fixture(role)
                first = self.claim(s, 1)
                peer = FixtureService(path)
                peer.configure_grant(Grant(subject, "p", "q", role, 2))
                closed = self.status(s)
                self.assertEqual((closed["state"], closed["held"], closed["spent"]),
                                 ("QUEUED", False, False))
                self.assertGreater(closed["revision"], first["revision"])
                adapter_epoch = 2 if role == "adapter" else 1
                worker_epoch = 2 if role == "worker" else 1
                # Use the *current* adapter grant and a freshly read CAS version
                # so the denial cannot be explained solely by an old caller/CAS.
                self.denied(self.arm, s, first["epoch"], closed["revision"],
                            actor_epoch=adapter_epoch, key="stale-lease-before-reclaim")
                self.assertEqual(self.status(s), closed)
                second = self.claim(peer, closed["revision"], actor_epoch=worker_epoch,
                                    key="fresh-claim")
                self.assertGreater(second["epoch"], first["epoch"])
                self.denied(self.arm, s, first["epoch"], second["revision"],
                            actor_epoch=adapter_epoch, key="stale-lease-after-reclaim")
                self.assertEqual(self.status(peer), second)
                pending = self.arm(s, second["epoch"], second["revision"],
                                   actor_epoch=adapter_epoch, key="fresh-arm")
                self.assertEqual((pending["state"], pending["held"], pending["spent"]),
                                 ("UNKNOWN", True, True))
                # Rotation *after* spending must not release or unspend.
                peer.configure_grant(Grant(subject, "p", "q", role, 3))
                self.assertEqual(self.status(s), pending)
                self.assertEqual(len(self.rows(path, "outbox")["outbox"]), 1)

    def test_revoked_observer_cannot_replay_or_append_fact_but_current_observer_may_reconcile(self):
        path, s = self.fixture("observer-own-revocation")
        claim = self.claim(s, 1)
        armed = self.arm(s, claim["epoch"], claim["revision"])
        c_payload = {"fact": "C", "evidence_sha256": digest("fixture-completed")}
        e_payload = {"fact": "E", "evidence_sha256": digest("fixture-entire-group-ended")}
        prior = self.request(s, "report.receipt", "o", c_payload, key="C",
                             version=armed["revision"], channel="internal")
        self.assertEqual((prior["state"], prior["held"], prior["spent"]),
                         ("UNKNOWN", True, True))
        peer = FixtureService(path)
        peer.revoke("o", "p", "q")
        saved_replies = self.rows(path, "service_replies")
        self.denied(self.request, s, "report.receipt", "o", c_payload, key="C",
                    version=armed["revision"], channel="internal")
        for epoch in (1, 2):
            with self.subTest(revoked_epoch=epoch):
                self.denied(self.request, s, "report.receipt", "o", e_payload,
                            key="E", version=prior["revision"], channel="internal",
                            epoch=epoch)
        self.assertEqual(self.status(peer), prior)
        self.assertEqual(self.rows(path, "service_replies"), saved_replies)
        # Regrant to same fictional observer at a fresh authority epoch. The
        # original operation, not a replacement task, may now be reconciled.
        peer.configure_grant(Grant("o", "p", "q", "observer", 3))
        self.denied(self.request, s, "report.receipt", "o", e_payload, key="E",
                    version=prior["revision"], channel="internal", epoch=1)
        self.assertEqual(self.status(s), prior)
        released = self.request(peer, "report.receipt", "o", e_payload, key="E",
                                version=prior["revision"], channel="internal", epoch=3)
        self.assertEqual((released["state"], released["held"], released["spent"]),
                         ("RELEASED", False, True))
        self.assertEqual(set(released["facts"]), {"C", "E"})
        self.assertEqual(self.request(s, "report.receipt", "o", e_payload, key="E",
                         version=prior["revision"], channel="internal", epoch=3), released)
        self.assertEqual(self.status(peer), released)

    def test_delayed_event_binding_cannot_revive_after_grant_rotation_and_subscription_renewal(self):
        path, s = self.fixture("event-rotation")
        out = Outbox(Store(path))
        subscription = out.register_fixture_subscription("w", 2000, now=900,
                                                         project="p", queue="q")
        old = out.register_fixture_event("t", now=1000, fallback_approved=True)
        raw = encode_pointer(old.pointer)
        headers = sign_event(old, raw, FIXTURE_HMAC, now=1050)
        self.assertEqual(out.reserve_primary("t", now=1000), (old, 1))
        self.assertEqual(out.record_primary_outcome("t", 1, None, now=1005),
                         "retry_same_event")
        task_before = self.status(s)
        pinned = ("outbox", "fixture_event_binding", "fixture_event_seen",
                  "fixture_primary_attempt", "fixture_fallback_attempt")
        history = self.rows(path, *pinned)

        # Rotation without revoke must still break the previous grant-bound
        # notification, even if the task remains the original queued revision.
        FixtureService(path).configure_grant(Grant("w", "p", "q", "worker", 2))
        for renewed in (False, True):
            with self.subTest(renewed=renewed):
                peer = Outbox(Store(path))
                if renewed:
                    new = peer.register_fixture_subscription("w", 3000, now=1051,
                                                              project="p", queue="q")
                    self.assertGreater(new, subscription)
                checks = (
                    lambda: peer.binding("t", now=1060),
                    lambda: peer.verify("t", raw, headers, FIXTURE_HMAC, now=1060),
                    lambda: peer.reserve_primary("t", now=1060),
                    lambda: peer.reserve_fallback("t", now=1060, approved=True),
                    lambda: peer.register_fixture_event("t", now=1060,
                                                        fallback_approved=True),
                )
                for i, check in enumerate(checks):
                    with self.subTest(operation=i):
                        with self.assertRaises(ValueError):
                            check()
                self.assertEqual(self.rows(path, *pinned), history)
                self.assertEqual(self.status(s), task_before)

        # Positive control: the renewed subscription may bind a *new* synthetic
        # task, whose verified pointer remains an inert notification.
        fresh = self.seed_and_submit(s, "new-task")
        new_binding = out.register_fixture_event("new-task", now=1070)
        new_raw = encode_pointer(new_binding.pointer)
        new_headers = sign_event(new_binding, new_raw, FIXTURE_HMAC, now=1070)
        self.assertNotEqual(new_binding.pointer.event_id, old.pointer.event_id)
        self.assertEqual(out.verify("new-task", new_raw, new_headers,
                                    FIXTURE_HMAC, now=1070), new_binding.pointer)
        self.assertEqual(self.status(s, "new-task"), fresh)
        self.assertEqual(self.status(s), task_before)
        seen = self.rows(path, "fixture_event_seen")["fixture_event_seen"]
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][1:], (new_binding.pointer.event_id, "new-task"))


if __name__ == "__main__":
    unittest.main()
