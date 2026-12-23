"""Z11 bounded synthetic stress cases; never contacts a provider or reads credentials."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest

from ssfx.context_budget import ContextError
from ssfx.coordination import InvalidEvent
from ssfx.google_queue import GoogleQueue, QueueError
from ssfx.relay_protocol import RelayStore
from ssfx.task_journal import validate
from ssfx.task_protocol import compile_task, validate_receipt
from ssfx.watchdog import Watchdog, WatchKey
from ssfx.google_ui_receipt import validate_ui_preflight

import test_ssfx_context_budget as context
import test_ssfx_relay as relay
import test_ssfx_task_protocol as protocol
import test_ssfx_watchdog as watchdog


EXPECTED = dict(journal=48, envelope=48, relay=40, context=32, watchdog=32,
                queue=32, concurrency=16, size=16)
SEEDS = (1101, 1102, 1103)


def shuffled_dict(rng, value):
    pairs = list(value.items())
    rng.shuffle(pairs)
    return dict(pairs)


def digest(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()


class AdversarialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.counts = Counter()
        cls.valid = 0
        cls.rejected = 0

    @classmethod
    def tearDownClass(cls):
        count = sum(cls.counts.values())
        print("Z11_ADVERSARIAL " + json.dumps(
            dict(seeds=SEEDS, cases_per_family=dict(cls.counts), total=count,
                 rejected_cases=cls.rejected, valid_cases=cls.valid,
                 failures=sum(EXPECTED.values())-count), sort_keys=True))
        if dict(cls.counts) != EXPECTED or cls.rejected+cls.valid != count:
            raise AssertionError("Z11 case count mismatch or failed subtest")

    def complete(self, family, rejected=False):
        cls = type(self)
        cls.counts[family] += 1
        if rejected:
            cls.rejected += 1
        else:
            cls.valid += 1

    def test_journal(self):
        rng = random.Random(SEEDS[0])
        for i in range(48):
            with self.subTest(case=i):
                n = rng.randrange(3, 10)
                active = rng.randrange(1, n+1)
                j = {"schema": 1, "tasks": [
                    {"number": k, "reported": k < active,
                     "implementation": "tested" if k < active else
                     ("in_progress" if k == active else "queued"),
                     "evidence": ["fixture-%d-%d" % (i, k)]}
                    for k in range(1, n+1)]}
                self.assertEqual(validate(j), active)
                bad = deepcopy(j)
                mode = i % 8
                if mode == 0:
                    bad["tasks"][active-1]["number"] = True
                elif mode == 1:
                    bad["tasks"][active-1]["reported"] = 1
                elif mode == 2:
                    bad["tasks"][active-1]["evidence"] = []
                elif mode == 3:
                    bad["tasks"].append(deepcopy(bad["tasks"][-1]))
                elif mode == 4:
                    bad["tasks"][active-1]["implementation"] = "tested"
                elif mode == 5:
                    bad["tasks"][active-1]["number"] += 1
                elif mode == 6:
                    bad["tasks"][active-1]["evidence"] = None
                else:
                    permuted = shuffled_dict(rng, j)
                    permuted["tasks"] = [shuffled_dict(rng, row) for row in j["tasks"]]
                    self.assertEqual(validate(permuted), active)
                    self.complete("journal")
                    continue
                before = deepcopy(bad)
                with self.assertRaises(ValueError):
                    validate(bad)
                self.assertEqual(bad, before)
                self.complete("journal", True)

    def test_envelope(self):
        rng = random.Random(SEEDS[1])
        for i in range(48):
            with self.subTest(case=i):
                t, route = protocol.task(), protocol.route()
                t["goal"] = "Синтетический тест %d" % rng.randrange(100000)
                compiled = compile_task(t, route)
                receipt = {"task_id": compiled["id"], "spec_rev": compiled["spec_rev"],
                           "status": "completed", "claims": [{"criterion": "C1",
                              "text": "synthetic", "evidence_refs": ["src"]}],
                           "reported": {"model": route["model"], "effort": route["effort"]}}
                mode = i % 8
                if mode == 0:
                    t["input_refs"][0]["repo"] = "fixture/other"
                elif mode == 1:
                    t["goal"] += "\u202e"
                elif mode == 2:
                    route["current_catalog_rev"] = "stale%d" % i
                elif mode == 3:
                    t["input_refs"][0]["path"] = "../fixture%d" % i
                elif mode == 4:
                    receipt["spec_rev"] = digest("stale%d" % i)
                elif mode == 5:
                    receipt["claims"][0]["evidence_refs"] = ["absent%d" % i]
                elif mode == 6:
                    receipt["reported"]["effort"] = "other"
                    out = validate_receipt(compiled, receipt)
                    self.assertIs(out["identity_attested"], False)
                    self.assertIs(out["reported_match"], False)
                    self.assertEqual(out["status"], "blocked")
                    self.complete("envelope")
                    continue
                else:
                    self.assertEqual(compile_task(shuffled_dict(rng, t), shuffled_dict(rng, route)), compiled)
                    t["constraints"].append("synthetic additional pin %d" % i)
                    self.assertNotEqual(compile_task(t, route)["spec_rev"], compiled["spec_rev"])
                    self.assertIs(validate_receipt(compiled, receipt)["identity_attested"], False)
                    self.complete("envelope")
                    continue
                with self.assertRaises(ValueError):
                    if mode < 4:
                        compile_task(t, route)
                    else:
                        validate_receipt(compiled, receipt)
                self.complete("envelope", True)

    def test_relay_order_replay(self):
        rng = random.Random(SEEDS[2])
        kinds = ["assign", "ack", "start", "submit", "verify"]
        sources = ["trusted-coord", "trusted-lead", "trusted-worker",
                   "trusted-lead", "trusted-verifier"]
        events = [relay.event(k) for k in kinds[:3]] + [
            relay.event("submit", evidence=[relay.PR, relay.COMMIT], paths=["src/synthetic/a.py"]),
            relay.event("verify", evidence=[relay.CI])]
        ci = [("T1", relay.BASE, relay.HEAD, relay.CI)]
        for i in range(40):
            with self.subTest(case=i), TemporaryDirectory() as d:
                path = Path(d)/"relay.db"
                store = RelayStore(path, relay.ROSTER, relay.REPO)
                order = list(range(2, 5))
                rng.shuffle(order)
                # Fix the optional ACK before permuting strictly ordered later states.
                self.assertTrue(store.append(sources[0], events[0]))
                self.assertTrue(store.append(sources[1], events[1]))
                seen = 2
                for index in order:
                    before = store.snapshot()
                    if index < seen:
                        self.assertFalse(store.append(sources[index], events[index], ci))
                        self.assertEqual(store.snapshot(), before)
                    elif index == seen:
                        self.assertTrue(store.append(sources[index], events[index], ci))
                        seen += 1
                    else:
                        with self.assertRaises(InvalidEvent):
                            store.append(sources[index], events[index], ci)
                        self.assertEqual(store.snapshot(), before)
                for index in range(seen, 5):
                    if index == 4:
                        prior = store.snapshot()
                        with self.assertRaises(InvalidEvent):
                            store.append(sources[index], events[index], [("T1", relay.BASE, "c"*40, relay.CI)])
                        self.assertEqual(store.snapshot(), prior)
                    self.assertTrue(store.append(sources[index], events[index], ci))
                before = store.snapshot()
                self.assertFalse(store.append(sources[0], events[0]))
                with self.assertRaises(InvalidEvent):
                    store.append(sources[0], relay.event("assign", message="different"))
                self.assertEqual(store.snapshot(), before)
                snap = RelayStore(path, relay.ROSTER, relay.REPO).snapshot()
                self.assertEqual(snap["accepted_events"], 5)
                self.assertEqual(snap["states"], {"verified": 1})
                self.assertEqual(snap["runtime_verified_workers"], 0)
                self.complete("relay")

    def test_context_order_and_scope(self):
        rng = random.Random(SEEDS[0])
        for i in range(32):
            with self.subTest(case=i):
                private = context.rec("hidden-%d" % i, "PRIVATE-SYNTHETIC-%d" % i, scope=("other",))
                pin = context.rec("pin", "Never authorize synthetic external dispatch", kind="constraint", authority="owner")
                proof = context.rec("proof", "queue test synthetic proof", kind="evidence",
                                    depends_on=(("pin", "v1"),))
                visible = [pin, proof]
                expected = context.pack(visible)
                rows = visible + [private]
                rng.shuffle(rows)
                out = context.pack(rows)
                self.assertEqual(out, expected)
                self.assertEqual(out["selected_ids"], ["pin", "proof"])
                self.assertNotIn(private.record_id, repr(out))
                self.assertNotIn(private.content, repr(out))
                if i % 2:
                    with self.assertRaises(ContextError) as cx:
                        context.pack(rows, required_ids=(private.record_id,))
                    self.assertEqual(cx.exception.code, "required_unavailable")
                    self.complete("context", True)
                else:
                    self.complete("context")

    def test_watchdog_timeline(self):
        rng = random.Random(SEEDS[1])
        for i in range(32):
            with self.subTest(case=i), TemporaryDirectory() as d:
                path = Path(d)/"watch.db"
                w = Watchdog(path)
                key = WatchKey("task-a", watchdog.REV, "worker-a", "op-%d" % i)
                j = watchdog.journal()
                start = 1000 + i*100
                deadline = start+20
                w.register(key, journal=j, owner_number=1, deadline_at=deadline,
                           now=start, event_driven=True)
                pre = w.project(key, journal=j, now=start+rng.randrange(1,20))
                self.assertEqual(pre["state"], "pending")
                self.assertIsNone(pre["last_evidence_at"])
                now = deadline+rng.randrange(0,20)
                out = Watchdog(path).project(key, journal=j, now=now)
                self.assertEqual(out["state"], "unknown")
                self.assertFalse(out["worker_hung_confirmed"])
                self.assertFalse(out["runtime_identity_attested"])
                ticket = w.claim_alert(key, journal=j, now=now)
                self.assertIsNotNone(ticket)
                self.assertIsNone(Watchdog(path).claim_alert(key, journal=j, now=now+1))
                self.complete("watchdog")

    def test_queue_lost_outcome(self):
        rng = random.Random(SEEDS[2])
        for i in range(32):
            with self.subTest(case=i), TemporaryDirectory() as d:
                path = Path(d)/"queue.db"
                q = GoogleQueue(path)
                account = "synthetic-%d" % i
                route = dict(provider="studio_ui", account=account, model="gemini-4-neon", effort="xhigh")
                cap = {**route, "catalog_revision": "v1"}
                nonce = "%032x" % rng.getrandbits(128)
                plan = validate_ui_preflight(
                    request_id="job-%d" % i, source="studio_ui", requested_model=route["model"],
                    requested_effort="xhigh", observed_model=route["model"],
                    observed_effort_label="Extra High", no_api_key_selected=True,
                    expected_nonce_sha256=digest(nonce), payload_sha256=digest("fixture:"+nonce),
                    policy="ui_observed", ui_observation_authorized=True)
                q.configure(account, requests_per_minute=30, max_inflight=1, max_calls=2, max_units=10)
                q.authorize_ui(account, owner_authorized=True)
                q.enqueue_ui(plan, route, reserve_units=5, catalog_revision="v1")
                if i % 2:
                    q.revoke_ui(account)
                    with self.assertRaises(QueueError) as cx:
                        q.claim_ui(plan.request_id, cap, plan,
                                   confirmed_payload_sha256=plan.payload_sha256)
                    self.assertEqual(cx.exception.code, "ui_observation_not_authorized")
                    self.assertEqual(GoogleQueue(path).get(plan.request_id)["state"], "queued")
                    self.complete("queue", True)
                else:
                    q.claim_ui(plan.request_id, cap, plan,
                               confirmed_payload_sha256=plan.payload_sha256)
                    reopened = GoogleQueue(path)
                    out = reopened.recover(plan.request_id, worker_stopped=True)
                    self.assertEqual(out["state"], "unknown")
                    self.assertFalse(out["retry_allowed"])
                    self.assertEqual(reopened.get(plan.request_id)["state"], "unknown")
                    self.complete("queue")

    def test_concurrent_redelivery(self):
        for i in range(16):
            with self.subTest(case=i), TemporaryDirectory() as d:
                path = Path(d)/"relay.db"
                store = RelayStore(path, relay.ROSTER, relay.REPO)
                raw = relay.event("assign", eid="assignment-%d" % i)
                def append(_):
                    return store.append("trusted-coord", raw)
                with ThreadPoolExecutor(max_workers=4) as pool:
                    futures = [pool.submit(append, j) for j in range(8)]
                    outcomes = [f.result(timeout=10) for f in futures]
                self.assertEqual(sum(outcomes), 1)
                snap = RelayStore(path, relay.ROSTER, relay.REPO).snapshot()
                self.assertEqual(snap["accepted_events"], 1)
                self.assertEqual(snap["tasks"], 1)
                self.complete("concurrency")

    def test_size_boundaries(self):
        for i in range(16):
            with self.subTest(case=i):
                t, route = protocol.task(), protocol.route()
                field, limit = [("goal", 4096), ("role", 128), ("deliverable", 1024),
                                ("criterion", 512)][(i // 2) % 4]
                over = i % 2
                # ASCII or Cyrillic, with exact UTF-8 byte length at boundary.
                val = ("x" * (limit+over)) if i < 8 else ("я"*(limit//2) + "x"*over)
                if field == "criterion":
                    t["accept"][0]["criterion"] = val
                else:
                    t[field] = val
                if over:
                    with self.assertRaises(ValueError):
                        compile_task(t, route)
                else:
                    self.assertEqual(compile_task(t, route)["mode"], "compiled")
                self.complete("size", bool(over))


if __name__ == "__main__":
    unittest.main()
