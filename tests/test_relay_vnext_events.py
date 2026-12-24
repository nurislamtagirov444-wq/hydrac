"""Isolated Standard Webhooks byte-contract and notification-only policy."""
import base64
import hashlib
import hmac
import json
import secrets
import unittest
from dataclasses import replace
from importlib.util import find_spec

if find_spec("ssfx.relay_vnext") and find_spec("ssfx.relay_vnext.events"):
    from ssfx.relay_vnext import events
else:
    events = None


class EventPolicyContract(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(events, "new isolated event policy component is missing")
        self.key = secrets.token_bytes(32)
        self.p = events.Pointer("t1", 1, "ab" * 32, "e1")
        self.b = events.Binding(self.p, "r1", 1000, 3000)
        self.raw = events.encode_pointer(self.p)
        self.seen = set()

    def reserve(self, eid):
        if eid in self.seen:
            return False
        self.seen.add(eid)
        return True

    def headers(self, raw=None, event_id="e1", stamp="1050"):
        raw = self.raw if raw is None else raw
        msg = event_id.encode("ascii") + b"." + stamp.encode("ascii") + b"." + raw
        tag = base64.b64encode(hmac.digest(self.key, msg, hashlib.sha256)).decode("ascii")
        return {"webhook-id": event_id, "webhook-timestamp": stamp,
                "webhook-signature": "v1," + tag}

    def verify(self, headers=None, raw=None, now=1050, b=None, reserve=None):
        return events.verify_event(self.b if b is None else b,
            self.raw if raw is None else raw, self.headers() if headers is None else headers,
            self.key, now=now, reserve_seen=self.reserve if reserve is None else reserve)

    def test_wire_and_standard_signature_are_interoperable_without_extra_data(self):
        self.assertEqual(json.loads(self.raw), {"task_id": "t1", "revision": 1,
                         "digest": "ab" * 32, "event_id": "e1"})
        expected = self.headers()
        self.assertEqual(events.sign_event(self.b, self.raw, self.key, now=1050), expected)
        self.assertEqual(self.verify(expected), self.p)
        self.assertEqual(self.seen, {"e1"})

    def test_signing_rejects_rebinding_content_to_existing_event_id(self):
        for changed in (replace(self.p, digest="bb" * 32),
                        replace(self.p, task_id="other"), replace(self.p, event_id="other"),
                        replace(self.p, revision=2)):
            raw = events.encode_pointer(changed)
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                events.sign_event(self.b, raw, self.key, now=1050)
            with self.assertRaises(ValueError):
                self.verify(self.headers(raw, changed.event_id), raw=raw)
        self.assertFalse(self.seen)

    def test_retry_resigns_the_same_event_and_replay_is_rejected(self):
        first = events.sign_event(self.b, self.raw, self.key, now=1050)
        retry = events.sign_event(self.b, self.raw, self.key, now=1051)
        self.assertEqual(first["webhook-id"], retry["webhook-id"])
        self.assertNotEqual(first["webhook-signature"], retry["webhook-signature"])
        self.verify(first)
        with self.assertRaises(ValueError):
            self.verify(retry, now=1051)

    def test_verify_exact_body_time_id_and_atomic_dedupe(self):
        for header, raw, now in [
                (self.headers(), self.raw + b" ", 1050),
                (dict(self.headers(), **{"webhook-timestamp": "1051"}), self.raw, 1051),
                (self.headers(event_id="different"), self.raw, 1050),
                (self.headers(), self.raw, 1400),
                (self.headers(stamp="1600"), self.raw, 1050),
                (dict(self.headers(), **{"webhook-signature": "v1,invalid"}), self.raw, 1050),
                (dict(self.headers(), **{"Webhook-ID": "e1"}), self.raw, 1050),
                (self.headers(stamp="01050"), self.raw, 1050)]:
            with self.subTest(header=header["webhook-timestamp"]), self.assertRaises(ValueError):
                self.verify(header, raw, now)
        self.assertFalse(self.seen)
        with self.assertRaises(ValueError):
            self.verify(reserve=lambda _: None)
        with self.assertRaises(ValueError):
            self.verify(reserve=lambda _: 1)
        self.assertEqual(self.verify(), self.p)

    def test_even_correctly_signed_unknown_duplicate_and_oversize_payloads_fail(self):
        bad = [self.raw.replace(b'"task_id":', b'"task_id":"t1","task_id":'),
               self.raw.replace(b'"revision":1', b'"revision":true'),
               self.raw[:-1] + b',"prompt":"not allowed"}',
               self.raw[:-1] + b',"url":"private"}', b'[]', b'null', b"[" * 1200,
               b" " * 9000 + self.raw]
        for raw in bad:
            with self.subTest(size=len(raw)), self.assertRaises(ValueError):
                self.verify(self.headers(raw), raw)
        self.assertFalse(self.seen)

    def test_binding_clock_and_authority_checked_on_send_and_receive(self):
        for b, now in [(replace(self.b, active=False), 1050),
                       (replace(self.b, active=1), 1050),
                       (self.b, 3000), (self.b, 999)]:
            with self.subTest(now=now), self.assertRaises(ValueError):
                events.sign_event(b, self.raw, self.key, now=now)
            with self.assertRaises(ValueError):
                self.verify(self.headers(stamp=str(now)), now=now, b=b)
        self.assertFalse(self.seen)

    def test_http_success_is_not_ack_retry_is_bounded_and_no_redirects(self):
        for status in (200, 202, 204, 299):
            self.assertEqual(events.delivery_outcome(status, 1), "http_received")
        for status in (301, 307, 400, 401, 403, 404, 410, 413):
            self.assertEqual(events.delivery_outcome(status, 1), "stop")
        for status in (None, 408, 429, 500, 503):
            self.assertEqual(events.delivery_outcome(status, 1), "retry_same_event")
            self.assertEqual(events.delivery_outcome(status, 3), "stop")
        for attempt in (0, True, 4):
            with self.assertRaises(ValueError):
                events.delivery_outcome(503, attempt)

    def test_fallback_only_for_same_pending_authorized_delivery_in_60_300s(self):
        def decide(b=None, candidate=None, recipient="r1", **changes):
            kwargs = dict(now=1060, ledger_pending=True, approved=True, previously_sent=False)
            kwargs.update(changes)
            return events.fallback_decision(self.b if b is None else b,
                self.p if candidate is None else candidate, recipient, **kwargs)
        self.assertEqual(decide(), "notify_same_event")
        self.assertEqual(decide(now=1300), "notify_same_event")
        for change in (dict(now=1059), dict(now=1301), dict(ledger_pending=False),
                       dict(ledger_pending=1), dict(approved=False), dict(previously_sent=True),
                       dict(recipient="r2"), dict(candidate=replace(self.p, event_id="new")),
                       dict(candidate=replace(self.p, revision=2)),
                       dict(b=replace(self.b, expires_at=1060)),
                       dict(b=replace(self.b, active=False))):
            with self.subTest(change=change):
                self.assertNotEqual(decide(**change), "notify_same_event")
