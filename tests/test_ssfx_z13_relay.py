"""Strict local delivery journal tests: synthetic bindings only, no dispatch."""
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ssfx.coordination import InvalidEvent
from ssfx.delivery_contract import validate_intent
from ssfx.relay_protocol import RelayStore

ROSTER = {
    "coordinator-host": ("coord", "coord-team", "coordinator"),
    "worker-host": ("D1-01", "team-a", "worker"),
    "other-host": ("D1-02", "team-a", "worker"),
}
JOURNAL = {"schema": 1, "tasks": [
    {"number": 1, "reported": False, "implementation": "in_progress", "evidence": ["fixture"]},
]}
REPO = "fixture-owner/fixture-repo"


def raw_intent(**changes):
    return {**{"owner_task": 1, "recipient": "D1-01", "task_id": "Z1-delivery",
               "spec_rev": "a"*64, "source_sha": "b"*40, "provider": "studio_ui",
               "account_alias": "fixture-account", "account_revision": "a1",
               "model": "fixture-model", "effort": "fixture-effort", "catalog_rev": "c1",
               "transport": "ui_observed", "host_id": "worker-host", "tab_id": "tab-1",
               "chat_id": "chat-1", "payload_sha256": "c"*64, "nonce_sha256": "d"*64,
               "operation_id": "operation-1"}, **changes}


def receipt(intent, outcome="delivered", **changes):
    return {**{"intent_sha256": intent.sha256, "operation_id": intent.operation_id,
               "source": intent.host_id, "outcome": outcome, "evidence_sha256": "e"*64}, **changes}


class StrictRelayTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "relay.db"
        self.store = self.open()
        self.intent = validate_intent(raw_intent(), JOURNAL)

    def open(self):
        return RelayStore(self.path, ROSTER, REPO)

    def claim(self, raw=None, source="coordinator-host", journal=JOURNAL):
        return self.store.claim_delivery(raw_intent() if raw is None else raw, journal, trusted_source=source)

    def record(self, outcome="delivered", *, intent=None, raw=None, source="worker-host", binding=True, context=True):
        intent = self.intent if intent is None else intent
        return self.store.record_delivery_receipt(intent, receipt(intent, outcome) if raw is None else raw,
                    trusted_source=source, observed_binding=intent.binding if binding is True else binding,
                    observed_context=intent.context_binding if context is True else context)

    def test_exact_claim_and_receipt_replay_survive_reopen(self):
        self.assertTrue(self.claim())
        self.store = self.open()
        self.assertFalse(self.claim())
        self.assertEqual(self.store.delivery_state("operation-1"), "claimed")
        self.assertTrue(self.record())
        self.assertTrue(self.record("observed"))
        self.store = self.open()
        self.assertFalse(self.record())
        self.assertFalse(self.record("observed"))
        self.assertFalse(self.claim())
        self.assertEqual(self.store.delivery_state("operation-1"), "observed")
        self.assertEqual(self.store.snapshot()["runtime_verified_workers"], 0)

    def test_unauthorized_claim_and_wrong_recipient_host_fail_closed(self):
        for raw, source in ((raw_intent(), "worker-host"), (raw_intent(), "missing"),
                            (raw_intent(host_id="other-host"), "coordinator-host"),
                            (raw_intent(host_id="missing"), "coordinator-host")):
            with self.subTest(source=source, host=raw["host_id"]), self.assertRaises(ValueError):
                self.claim(raw, source)
        with self.assertRaises(ValueError):
            self.claim(journal={"schema":1,"tasks":[{"number":1,"reported":False,
                              "implementation":"queued","evidence":["fixture"]}]})
        self.assertIsNone(self.store.delivery_state("operation-1"))

    def test_receipt_requires_existing_claim_source_and_observed_binding(self):
        with self.assertRaises(ValueError):
            self.record()
        self.claim()
        for source, binding in (("other-host", True), ("worker-host", None),
                                ("worker-host", {**self.intent.binding, "tab_id": "wrong"}),
                                ("worker-host", {**self.intent.binding, "chat_id": "wrong"}),
                                ("worker-host", {**self.intent.binding, "account_revision": "wrong"})):
            with self.subTest(source=source, binding=binding), self.assertRaises(ValueError):
                self.record(source=source, binding=binding)
        for context in (None, {**self.intent.context_binding, "payload_sha256": "f"*64},
                        {**self.intent.context_binding, "spec_rev": "f"*64},
                        {**self.intent.context_binding, "source_sha": "f"*40}):
            with self.subTest(context=context), self.assertRaises(ValueError):
                self.record(context=context)
        with self.assertRaises(ValueError):
            self.record(raw=receipt(self.intent, intent_sha256="f"*64))
        changed = validate_intent(raw_intent(payload_sha256="f"*64), JOURNAL)
        with self.assertRaises(ValueError):
            self.record(intent=changed)
        self.assertEqual(self.store.delivery_state("operation-1"), "claimed")

    def test_unknown_hold_prevents_retry_and_reassignment(self):
        self.claim()
        with self.assertRaises(ValueError):
            self.record("unknown", binding=None, context={**self.intent.context_binding, "nonce_sha256":"f"*64})
        self.assertTrue(self.record("unknown", binding=None, context=None))
        self.store = self.open()
        self.assertFalse(self.claim())
        for changes in ({"operation_id":"operation-2","nonce_sha256":"f"*64},
                        {"operation_id":"operation-2","nonce_sha256":"f"*64,"recipient":"D1-02","host_id":"other-host"},
                        {"operation_id":"operation-2","nonce_sha256":"f"*64,"spec_rev":"f"*64},
                        {"operation_id":"operation-2","task_id":"Z1-other"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.claim(raw_intent(**changes))
        with self.assertRaises(ValueError):
            self.record("delivered")
        self.assertEqual(self.store.delivery_state("operation-1"), "unknown")
        self.assertTrue(self.record("definitive_non_execution"))
        self.assertFalse(self.record("unknown", binding=None, context=None))
        self.assertFalse(self.claim())
        self.assertEqual(self.store.delivery_state("operation-1"), "definitive_non_execution")

    def test_operation_collision_and_receipt_collision_are_atomic(self):
        self.claim()
        with self.assertRaises(ValueError):
            self.claim(raw_intent(chat_id="different"))
        self.record()
        with self.assertRaises(ValueError):
            self.record(raw=receipt(self.intent, evidence_sha256="f"*64))
        self.assertEqual(self.store.delivery_state("operation-1"), "delivered")
        self.assertTrue(self.record("unknown", binding=None))
        self.assertTrue(self.record("observed"))
        with self.assertRaises(ValueError):
            self.record("definitive_non_execution")

    def test_concurrent_exact_claim_creates_one_reservation(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            outcomes = list(pool.map(lambda _: self.claim(), range(12)))
        self.assertEqual(sum(outcomes), 1)
        self.assertEqual(self.store.delivery_state("operation-1"), "claimed")
        self.assertTrue(self.claim(raw_intent(operation_id="operation-2", task_id="Z1-independent",
                                              nonce_sha256="f"*64)))


if __name__ == "__main__":
    unittest.main()
