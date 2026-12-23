"""C15 functional regressions: synthetic records, temporary SQLite, IPv4 loopback only."""
import hashlib
import hmac
import json
import secrets
import socket
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from ssfx.continuity_channel import (
    MAX_WIRE, ChannelError, ChannelReceiver, canonical_envelope, make_envelope,
    make_server, send_once, sign,
)
from ssfx.delivery_contract import DeliveryIntent
from ssfx.relay_protocol import RelayStore


REPO = "fixture-owner/fixture-repo"
COORD = "fixture-coordinator"
HOST = "fixture-recipient"
ROSTER = {
    COORD: ("D1", "A", "coordinator"),
    HOST: ("D3", "C", "lead"),
    "fixture-reviewer": ("D2", "B", "verifier"),
}


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@contextmanager
def serving(server):
    try:
        if server.server_address[0] != "127.0.0.1":
            raise AssertionError("test requires IPv4 loopback")
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        thread.start()
        try:
            yield server.server_address[1]
        finally:
            server.shutdown()
            thread.join(3)
            if thread.is_alive():
                raise AssertionError("fixture server failed to stop")
    finally:
        server.server_close()


class ContinuityChannelTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "relay.db"
        self.store = RelayStore(self.path, ROSTER, REPO)
        self.journal = {"schema": 1, "tasks": [{
            "number": 1, "reported": False, "implementation": "in_progress",
            "evidence": ["fixture"],
        }]}
        self.intent = DeliveryIntent(
            owner_task=1, recipient="D3", task_id="Z1-fixture",
            spec_rev=digest("approved read-only scope"), source_sha="a" * 40,
            provider="fixture", account_alias="fixture", account_revision="r1",
            model="fixture-model", effort="fixture", catalog_rev="v1",
            transport="fixture", host_id=HOST, tab_id=None, chat_id=None,
            payload_sha256=digest("fixture payload"),
            nonce_sha256=digest("synthetic challenge"), operation_id="fixture-op",
        )
        self.keys = {s: secrets.token_bytes(32) for s in (COORD, HOST)}
        self.approved = {self.intent.operation_id: (self.intent, COORD)}
        self.receiver = self.new_receiver()

    def new_receiver(self, approved=None):
        return ChannelReceiver(
            self.store, lambda: self.journal,
            self.approved if approved is None else approved, self.keys,
        )

    def envelope(self, kind="task", intent=None, source=None, evidence=None):
        i = self.intent if intent is None else intent
        s = source if source is not None else (COORD if kind == "task" else HOST)
        if kind != "task" and evidence is None:
            evidence = digest("synthetic " + kind)
        return make_envelope(kind, s, kind + ":" + i.operation_id, i, evidence)

    def receive(self, envelope, receiver=None, key=None):
        body = canonical_envelope(envelope)
        signature = sign(body, self.keys[envelope["source"]] if key is None else key)
        return (self.receiver if receiver is None else receiver).receive(body, signature)

    def assert_receipt(self, receipt, envelope, status):
        self.assertEqual(receipt["status"], status)
        self.assertEqual(receipt["kind"], envelope["kind"])
        self.assertEqual(receipt["message_id"], envelope["message_id"])
        self.assertEqual(receipt["operation_id"], self.intent.operation_id)
        self.assertEqual(receipt["intent_sha256"], self.intent.sha256)
        self.assertIs(receipt["execution_verified"], False)
        self.assertIs(receipt["retry_allowed"], False)

    def assert_unknown(self, receipt):
        self.assertEqual(receipt["status"], "unknown")
        self.assertIs(receipt["execution_verified"], False)
        self.assertIs(receipt["retry_allowed"], False)

    def test_exact_task_replay_survives_reopen(self):
        e = self.envelope()
        self.assertEqual(set(e), {
            "schema", "kind", "source", "message_id", "intent", "evidence_sha256",
        })
        self.assertEqual(e["intent"], self.intent.as_dict())
        self.assert_receipt(self.receive(e), e, "recorded")
        self.store = RelayStore(self.path, ROSTER, REPO)
        self.receiver = self.new_receiver()
        self.assert_receipt(self.receive(e), e, "duplicate")
        self.assertEqual(self.store.delivery_state(self.intent.operation_id), "claimed")
        self.assertEqual(self.store.snapshot()["runtime_verified_tasks"], 0)

    def test_concurrent_exact_task_replay(self):
        e = self.envelope()
        other_store = RelayStore(self.path, ROSTER, REPO)
        other = ChannelReceiver(other_store, lambda: self.journal, self.approved, self.keys)
        barrier = threading.Barrier(2, timeout=5)

        def run(receiver):
            barrier.wait()
            return self.receive(e, receiver)["status"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(run, r) for r in (self.receiver, other)]
            self.assertEqual(sorted(job.result(timeout=10) for job in jobs),
                             ["duplicate", "recorded"])
        self.assertEqual(self.store.delivery_state(self.intent.operation_id), "claimed")
        self.assertEqual(self.store.snapshot()["runtime_verified_tasks"], 0)

    def test_ack_and_health_are_transport_metadata_only(self):
        ack, health = self.envelope("ack"), self.envelope("health")
        for e in (ack, health):
            with self.assertRaises(ChannelError):
                self.receive(e)
        self.assertEqual(self.store.snapshot()["unverified_deliveries"], 0)
        self.receive(self.envelope())
        for e in (ack, health):
            self.assert_receipt(self.receive(e), e, "recorded")
            self.assert_receipt(self.receive(e), e, "duplicate")
        with self.assertRaises(ChannelError):
            self.receive(self.envelope("ack", evidence=digest("different evidence")))
        s = self.store.snapshot()
        self.assertEqual(s["unverified_deliveries"], 2)
        self.assertEqual(s["runtime_verified_workers"], 0)
        self.assertEqual(self.store.delivery_state(self.intent.operation_id), "claimed")

    def test_ack_cannot_rebind_existing_claim_after_restart(self):
        self.receive(self.envelope())
        self.store = RelayStore(self.path, ROSTER, REPO)
        changed = replace(self.intent, account_revision="r2")
        receiver = self.new_receiver({changed.operation_id: (changed, COORD)})
        with self.assertRaises(ChannelError):
            self.receive(self.envelope("ack", intent=changed), receiver)
        self.assertEqual(self.store.snapshot()["unverified_deliveries"], 0)
        self.assertEqual(self.store.delivery_state(self.intent.operation_id), "claimed")

    def test_late_health_does_not_clear_unknown(self):
        self.receive(self.envelope())
        i = self.intent
        self.store.record_delivery_receipt(i, {
            "intent_sha256": i.sha256, "operation_id": i.operation_id,
            "source": HOST, "outcome": "unknown", "evidence_sha256": digest("uncertain"),
        }, trusted_source=HOST, observed_binding=None, observed_context=None)
        e = self.envelope("health")
        self.assert_receipt(self.receive(e), e, "recorded")
        self.assertEqual(self.store.delivery_state(i.operation_id), "unknown")
        self.assertEqual(self.store.snapshot()["runtime_verified_tasks"], 0)

    def test_source_authentication_and_role_are_separate(self):
        e = self.envelope()
        with self.assertRaises(ChannelError):
            self.receive(e, key=self.keys[HOST])
        with self.assertRaises(ChannelError):
            self.receive(self.envelope(source=HOST))
        self.assertIsNone(self.store.delivery_state(self.intent.operation_id))
        self.receive(e)
        with self.assertRaises(ChannelError):
            self.receive(self.envelope("ack", source=COORD))
        self.assertEqual(self.store.snapshot()["unverified_deliveries"], 0)

    def test_current_approval_binds_whole_intent_before_claim(self):
        for changed in (
            {"spec_rev": digest("different scope")},
            {"payload_sha256": digest("different payload")},
            {"account_revision": "r2"},
            {"source_sha": "b" * 40},
            {"effort": "different"},
            {"nonce_sha256": digest("different challenge")},
            {"operation_id": "unapproved-op"},
        ):
            with self.subTest(field=next(iter(changed))):
                i = replace(self.intent, **changed)
                with self.assertRaises(ChannelError):
                    self.receive(self.envelope(intent=i))
                self.assertIsNone(self.store.delivery_state(i.operation_id))

    def test_reused_nonce_for_new_approved_operation_is_rejected(self):
        i = replace(self.intent, task_id="Z1-another", operation_id="other-op")
        receiver = self.new_receiver({**self.approved, i.operation_id: (i, COORD)})
        self.receive(self.envelope(), receiver)
        with self.assertRaises(ChannelError):
            self.receive(self.envelope(intent=i), receiver)
        self.assertIsNone(self.store.delivery_state(i.operation_id))
        self.assertEqual(self.store.delivery_state(self.intent.operation_id), "claimed")

    def test_wrong_task_message_id_and_inactive_task_fail_closed(self):
        e = self.envelope()
        with self.assertRaises(ChannelError):
            self.receive({**e, "message_id": "task:other-op"})
        self.journal["tasks"][0]["implementation"] = "queued"
        with self.assertRaises(ChannelError):
            self.receive(e)
        self.assertIsNone(self.store.delivery_state(self.intent.operation_id))

    def test_current_journal_checked_for_followup(self):
        self.receive(self.envelope())
        self.journal["tasks"][0].update(reported=True, implementation="tested")
        for kind in ("task", "ack", "health"):
            with self.subTest(kind=kind), self.assertRaises(ChannelError):
                self.receive(self.envelope(kind))
        self.assertEqual(self.store.snapshot()["unverified_deliveries"], 0)
        self.assertEqual(self.store.delivery_state(self.intent.operation_id), "claimed")

    def test_approved_route_must_still_be_local_lane(self):
        i = replace(self.intent, transport="documented_api")
        with self.assertRaises(ChannelError):
            receiver = self.new_receiver({i.operation_id: (i, COORD)})
            self.receive(self.envelope(intent=i), receiver)
        self.assertIsNone(self.store.delivery_state(i.operation_id))

    def test_noncanonical_or_malformed_wire_does_not_mutate_store(self):
        body = canonical_envelope(self.envelope())
        duplicate = b'{"schema":1,' + body[1:]
        with self.assertRaises(ChannelError):
            self.receiver.receive(b"", "0" * 64)
        for raw in (b"not-json", b"[]", b" " + body, duplicate):
            with self.subTest(size=len(raw)), self.assertRaises(ChannelError):
                self.receiver.receive(raw, sign(raw, self.keys[COORD]))
        with self.assertRaises(ChannelError):
            self.receiver.receive(b"x" * (MAX_WIRE + 1), sign(body, self.keys[COORD]))
        self.assertIsNone(self.store.delivery_state(self.intent.operation_id))

    def test_loopback_roundtrip_and_http_size_bound(self):
        e = self.envelope()
        with serving(make_server(self.receiver, port=0)) as port:
            conn = HTTPConnection("127.0.0.1", port, timeout=2)
            try:
                conn.request(
                    "POST", "/v1/envelope", b"x" * (MAX_WIRE + 1),
                    {"Content-Type": "application/json", "X-SSFX-MAC": "0" * 64},
                )
                response = conn.getresponse()
                self.assertTrue(400 <= response.status < 500)
                response.read()
            finally:
                conn.close()
            self.assertIsNone(self.store.delivery_state(self.intent.operation_id))
            self.assert_receipt(send_once(port, e, self.keys[COORD], timeout=3), e, "recorded")
            ack = self.envelope("ack")
            self.assert_receipt(send_once(port, ack, self.keys[HOST], timeout=3), ack, "recorded")
        self.assertEqual(self.store.delivery_state(self.intent.operation_id), "claimed")

    def test_offline_endpoint_is_unknown_not_retryable(self):
        # Keep the port allocated but not listening: no port-reuse race or remote host.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            result = send_once(s.getsockname()[1], self.envelope(), self.keys[COORD])
        self.assert_unknown(result)
        self.assertIsNone(self.store.delivery_state(self.intent.operation_id))

    def test_uncertain_or_unsigned_response_never_retried(self):
        e = self.envelope()
        plausible = json.dumps({
            "status": "recorded", "kind": e["kind"], "message_id": e["message_id"],
            "operation_id": self.intent.operation_id, "intent_sha256": self.intent.sha256,
            "execution_verified": False, "retry_allowed": False,
        }, sort_keys=True, separators=(",", ":")).encode("ascii")

        class Fixture(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.server.attempts += 1
                if self.server.lose_reply:
                    self.close_connection = True
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(plausible)))
                self.end_headers()
                self.wfile.write(plausible)

        for lose_reply in (True, False):
            with self.subTest(lose_reply=lose_reply):
                server = HTTPServer(("127.0.0.1", 0), Fixture)
                server.attempts, server.lose_reply = 0, lose_reply
                with serving(server) as port:
                    self.assert_unknown(send_once(port, e, self.keys[COORD], timeout=2))
                self.assertEqual(server.attempts, 1)

    def test_signed_reply_for_different_request_is_unknown(self):
        prior = self.envelope("ack", evidence=digest("earlier evidence"))
        outgoing = self.envelope("ack", evidence=digest("new evidence"))
        raw = json.dumps({
            "status": "recorded", "kind": prior["kind"], "message_id": prior["message_id"],
            "operation_id": self.intent.operation_id, "intent_sha256": self.intent.sha256,
            "execution_verified": False, "retry_allowed": False,
        }, sort_keys=True, separators=(",", ":")).encode("ascii")
        tag = hmac.new(self.keys[HOST], b"ssfx.continuity/v1/response\0" +
                       hashlib.sha256(canonical_envelope(prior)).digest() + raw,
                       hashlib.sha256).hexdigest()

        class Fixture(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.server.attempts += 1
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("X-SSFX-MAC", tag)
                self.end_headers()
                self.wfile.write(raw)

        server = HTTPServer(("127.0.0.1", 0), Fixture)
        server.attempts = 0
        with serving(server) as port:
            self.assert_unknown(send_once(port, outgoing, self.keys[HOST], timeout=2))
        self.assertEqual(server.attempts, 1)


if __name__ == "__main__":
    unittest.main()
