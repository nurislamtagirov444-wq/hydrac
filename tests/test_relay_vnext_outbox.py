"""Single-ledger, durable, fixture-only notification reservations."""
import json
import secrets
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from pathlib import Path

from ssfx.relay_vnext.events import encode_pointer, sign_event
from ssfx.relay_vnext.store import Store

if find_spec("ssfx.relay_vnext.outbox"):
    from ssfx.relay_vnext.outbox import Outbox
else:
    Outbox = None


class OutboxContract(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(Outbox, "transaction-bound outbox module missing")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "fixture.sqlite"
        self.store = Store(self.path)
        self.out = Outbox(self.store, allow_bare_fixture=True)
        self.key = secrets.token_bytes(32)
        self.out.register_fixture_subscription("worker.1", 2000, now=900)
        self.task = "task." + "a" * 91
        self.store.seed_fixture_approval("a1", self.task, "worker.1", "ab" * 32)
        self.store.submit("a1", self.task, "worker.1", "ab" * 32)
        self.b = self.out.register_fixture_event(self.task, now=1000, fallback_approved=True)
        self.raw = encode_pointer(self.b.pointer)
        self.headers = sign_event(self.b, self.raw, self.key, now=1050)

    def reopen(self):
        return Outbox(Store(self.path), allow_bare_fixture=True)

    def test_existing_task_and_immutable_pointer_with_bounded_id(self):
        self.assertEqual(self.b.pointer.task_id, self.task)
        self.assertEqual(self.b.pointer.digest, "ab" * 32)
        self.assertEqual(self.b.pointer.revision, 1)
        self.assertLessEqual(len(self.b.pointer.event_id), 96)
        self.assertEqual(self.b.recipient, "worker.1")
        self.assertEqual(self.reopen().binding(self.task, now=1010).pointer, self.b.pointer)
        with self.assertRaises(ValueError):
            self.out.register_fixture_event("unknown", now=1001)
        with self.assertRaises(ValueError):
            self.out.register_fixture_event(self.task, now=1001, fallback_approved=True)
        self.assertEqual(self.b, self.out.register_fixture_event(self.task, now=1000,
                         fallback_approved=True))

    def test_seen_is_durable_and_bad_signature_does_not_consume(self):
        bad = dict(self.headers, **{"webhook-signature": "v1,invalid"})
        with self.assertRaises(ValueError):
            self.out.verify(self.task, self.raw, bad, self.key, now=1050)
        self.assertEqual(self.out.verify(self.task, self.raw, self.headers, self.key,
                                         now=1050), self.b.pointer)
        retry = sign_event(self.b, self.raw, self.key, now=1051)
        with self.assertRaises(ValueError):
            self.reopen().verify(self.task, self.raw, retry, self.key, now=1051)
        self.assertEqual(self.store.snapshot(self.task)["state"], "QUEUED")

    def test_concurrent_replay_only_one_receiver_reservation(self):
        def receive(_):
            try:
                self.reopen().verify(self.task, self.raw, self.headers, self.key, now=1050)
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(receive, range(16))), 1)

    def test_primary_reservation_race_and_bounded_retries_after_explicit_outcome(self):
        def attempt(_):
            try:
                return self.reopen().reserve_primary(self.task, now=1000)
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=8) as pool:
            reservations = [x for x in pool.map(attempt, range(16)) if x]
        self.assertEqual(reservations, [(self.b, 1)])
        self.assertEqual(self.out.record_primary_outcome(self.task, 1, None, now=1005),
                         "retry_same_event")
        self.assertEqual(self.reopen().reserve_primary(self.task, now=1005), (self.b, 2))
        self.assertEqual(self.out.record_primary_outcome(self.task, 2, 503, now=1010),
                         "retry_same_event")
        self.assertEqual(self.reopen().reserve_primary(self.task, now=1010), (self.b, 3))
        self.assertEqual(self.out.record_primary_outcome(self.task, 3, 429, now=1015), "stop")
        with self.assertRaises(ValueError):
            self.reopen().reserve_primary(self.task, now=1016)
        with self.assertRaises(ValueError):
            self.out.record_primary_outcome(self.task, 2, 200, now=1016)
        self.assertEqual(self.out.record_primary_outcome(self.task, 2, 503, now=1016),
                         "retry_same_event")

    def test_2xx_is_not_claim_and_fallback_uses_original_event_once(self):
        self.out.reserve_primary(self.task, now=1000)
        self.assertEqual(self.out.record_primary_outcome(self.task, 1, 202, now=1001),
                         "http_received")
        self.assertEqual(self.store.snapshot(self.task)["epoch"], 0)
        with self.assertRaises(ValueError):
            self.reopen().reserve_primary(self.task, now=1002)
        with self.assertRaises(ValueError):
            self.out.reserve_fallback(self.task, now=1059, approved=True)
        with self.assertRaises(ValueError):
            self.out.reserve_fallback(self.task, now=1060, approved=False)
        self.assertEqual(self.out.reserve_fallback(self.task, now=1060, approved=True), self.b)
        self.assertTrue(self.out.record_fallback_receipt(self.task, now=1300, status=200))
        with self.assertRaises(ValueError):
            self.reopen().reserve_fallback(self.task, now=1300, approved=True)
        self.assertEqual(self.store.snapshot(self.task)["state"], "QUEUED")
        self.assertEqual(self.store.snapshot(self.task)["epoch"], 0)

    def test_fallback_late_receipt_not_success_and_does_not_claim(self):
        self.out.reserve_fallback(self.task, now=1300, approved=True)
        self.assertFalse(self.out.record_fallback_receipt(self.task, now=1301, status=204))
        self.assertFalse(self.reopen().record_fallback_receipt(self.task, now=1302, status=204))
        self.assertEqual(self.store.snapshot(self.task)["epoch"], 0)

    def test_gone_or_too_large_are_terminal(self):
        for i, status in enumerate((410, 413), start=1):
            t = f"terminal{i}"
            self.store.seed_fixture_approval(f"approval{i}", t, "worker.1", f"{i:064x}")
            self.store.submit(f"approval{i}", t, "worker.1", f"{i:064x}")
            self.out.register_fixture_event(t, now=1000, fallback_approved=True)
            self.out.reserve_primary(t, now=1000)
            self.assertEqual(self.out.record_primary_outcome(t, 1, status, now=1001), "stop")
            with self.assertRaises(ValueError):
                self.reopen().reserve_primary(t, now=1002)
            with self.assertRaises(ValueError):
                self.reopen().reserve_fallback(t, now=1060, approved=True)

    def test_requeued_task_is_not_original_unacked_assignment(self):
        epoch = self.store.claim(self.task, "worker.1")["epoch"]
        self.store.close_claim(self.task, epoch)
        self.assertEqual(self.store.snapshot(self.task)["state"], "QUEUED")
        for action in (lambda: self.out.binding(self.task, now=1060),
                       lambda: self.out.reserve_primary(self.task, now=1060),
                       lambda: self.out.reserve_fallback(self.task, now=1060, approved=True),
                       lambda: self.out.verify(self.task, self.raw, self.headers, self.key, now=1060),
                       lambda: self.out.register_fixture_event(self.task, now=1060)):
            with self.assertRaises(ValueError):
                action()

    def test_revocation_and_reenrolment_do_not_revive_existing_event(self):
        self.out.revoke_fixture_subscription("worker.1")
        with self.assertRaises(ValueError):
            self.out.binding(self.task, now=1050)
        self.out.register_fixture_subscription("worker.1", 3000, now=1051)
        for action in (lambda: self.reopen().reserve_primary(self.task, now=1051),
                       lambda: self.out.verify(self.task, self.raw, self.headers, self.key, now=1051),
                       lambda: self.out.reserve_fallback(self.task, now=1060, approved=True),
                       lambda: self.out.register_fixture_event(self.task, now=1051)):
            with self.assertRaises(ValueError):
                action()

    def test_pause_and_expiry_fail_closed(self):
        self.store.set_paused(True)
        with self.assertRaises(ValueError):
            self.reopen().binding(self.task, now=1050)
        with self.assertRaises(ValueError):
            self.out.verify(self.task, self.raw, self.headers, self.key, now=1050)
        self.store.set_paused(False)
        self.assertEqual(self.out.binding(self.task, now=1051), self.b)
        with self.assertRaises(ValueError):
            self.out.binding(self.task, now=2000)

    def test_fixture_fallback_requires_pinned_approval(self):
        t = "noFallback"
        self.store.seed_fixture_approval("a2", t, "worker.1", "bb" * 32)
        self.store.submit("a2", t, "worker.1", "bb" * 32)
        self.out.register_fixture_event(t, now=1000, fallback_approved=False)
        with self.assertRaises(ValueError):
            self.out.reserve_fallback(t, now=1060, approved=True)
        with self.assertRaises(ValueError):
            self.out.register_fixture_event(t, now=1000, fallback_approved=True)

    def test_default_no_service_grants_not_authorized(self):
        strict = Outbox(self.store)
        with self.assertRaises(ValueError):
            strict.binding(self.task, now=1050)
        with self.assertRaises(ValueError):
            strict.register_fixture_subscription("worker.2", 2000, now=1000)

    def test_service_worker_permission_epoch_checked_in_same_ledger(self):
        if not find_spec("ssfx.relay_vnext.service"):
            self.fail("service grant integration missing")
        from ssfx.relay_vnext.service import FixtureService
        from ssfx.relay_vnext.security import Grant, Assignment
        path = Path(self.tmp.name) / "scoped.sqlite"
        service = FixtureService(path)
        # Trusted fixture grant setup. No caller-supplied identity authenticates itself.
        for subject, role in (("worker", "worker"), ("observer", "observer"),
                              ("reviewer", "reviewer"), ("adapter", "adapter")):
            service.configure_grant(Grant(subject, "project", "queue", role, 1))
        service.seed_fixture(Assignment("project", "queue", "task", "worker",
                             "observer", "reviewer", "adapter"), "approval", "cc" * 32)
        store = Store(path)
        store.submit("approval", "task", "worker", "cc" * 32)
        out = Outbox(store)
        out.register_fixture_subscription("worker", 2000, now=900,
                                          project="project", queue="queue")
        b = out.register_fixture_event("task", now=1000, fallback_approved=True)
        raw = encode_pointer(b.pointer)
        headers = sign_event(b, raw, self.key, now=1050)
        with self.assertRaises(ValueError):
            out.register_fixture_subscription("observer", 2000, now=900,
                                              project="project", queue="queue")
        with self.assertRaises(ValueError):
            Outbox(store, allow_bare_fixture=True).register_fixture_subscription(
                "worker", 2000, now=900)
        service.revoke("worker", "project", "queue")
        with self.assertRaises(ValueError):
            out.verify("task", raw, headers, self.key, now=1050)
        with self.assertRaises(ValueError):
            out.reserve_primary("task", now=1050)
        with self.assertRaises(ValueError):
            out.reserve_fallback("task", now=1060, approved=True)
