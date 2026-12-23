"""Regressions for cancelling local path ownership and truthful route receipts."""
import tempfile
import unittest
from pathlib import Path
import json

from ssfx.coordination import InvalidEvent
from ssfx.relay_protocol import RelayStore
from ssfx.task_protocol import compile_task, validate_receipt

ROSTER = {"root": ("dispatch", "ops", "coordinator"), "lead": ("l", "team-a", "lead"),
          "q": ("v", "review", "verifier")}
BASE, HEAD, REPO = "a"*40, "b"*40, "example/local"
P = ["engine/work"]
URL = "https://github.com/" + REPO


def ev(source, eid, task, kind, status, to, **rest):
    who, team, _ = ROSTER[source]
    return json.dumps({"protocol": "ssfx/1", "from": who, "team": team, "event_id": eid,
                       "task": task, "kind": kind, "status": status, "evidence": [],
                       "to": to, "base_sha": BASE, **rest})


class Z6Cancellation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "local.db"
        self.store = RelayStore(self.path, ROSTER, REPO)
        self.store.append("root", ev("root","a","T1","assign","assigned","team-a",paths=P))

    def test_cancel_releases_path_not_proof_of_external_stop(self):
        self.store.append("lead", ev("lead","b","T1","block","blocked","dispatch"))
        b = ev("root","assign2","T2","assign","assigned","team-a",paths=P)
        with self.assertRaises(InvalidEvent):
            self.store.append("root",b)
        with self.assertRaises(InvalidEvent):
            self.store.append("lead",ev("lead","c0","T1","cancel","cancelled","team-a"))
        with self.assertRaises(InvalidEvent):
            self.store.append("root",ev("root","c0","T1","cancel","cancelled","team-a",paths=P))
        end = ev("root","c1","T1","cancel","cancelled","team-a")
        self.assertTrue(self.store.append("root", end))
        self.assertFalse(self.store.append("root", end))
        self.assertTrue(self.store.append("root",b))
        with self.assertRaises(InvalidEvent):
            self.store.append("lead",ev("lead","stale","T1","start","running","dispatch"))
        with self.assertRaises(InvalidEvent):
            self.store.append("root",ev("root","c2","T1","cancel","cancelled","team-a"))
        snap = RelayStore(self.path, ROSTER, REPO).snapshot()
        self.assertEqual(snap["states"], {"cancelled":1, "assigned":1})
        self.assertEqual(snap["ci_verified_tasks"], 0)
        self.assertEqual(snap["runtime_verified_tasks"], 0)

    def test_cannot_cancel_verified_task(self):
        self.store.append("lead", ev("lead","s","T1","start","running","dispatch"))
        self.store.append("lead", ev("lead","sub","T1","submit","review","dispatch",
                                     paths=P, evidence=[URL+"/pull/1", URL+"/commit/"+HEAD]))
        ci = URL+"/actions/runs/99"
        self.store.append("q",ev("q","v","T1","verify","verified","team-a",evidence=[ci]),
                          checked_ci=(("T1", BASE, HEAD, ci),))
        with self.assertRaises(InvalidEvent):
            self.store.append("root",ev("root","c","T1","cancel","cancelled","team-a"))
        self.assertEqual(self.store.snapshot()["ci_verified_tasks"], 1)


class Z6RouteReceipts(unittest.TestCase):
    def setUp(self):
        self.compiled=compile_task(
            {"v":1,"id":"T2","role":"reader","goal":"Read fixture","constraints":[],
             "input_refs":[{"id":"fixture","evidence":"Synthetic source"}],
             "accept":[{"id":"c","criterion":"Read it"}],"deliverable":"A note"},
            {"provider":"fixture","account_alias":"local","model":"fixture/analyst","effort":"exact",
             "catalog_rev":"v1","current_catalog_rev":"v1","tool_grants":[]})
        self.base={"task_id":"T2","spec_rev":self.compiled["spec_rev"],"status":"completed",
                   "claims":[{"criterion":"c","text":"read","evidence_refs":["fixture"]}]}

    def test_explicit_mismatch_never_becomes_completed(self):
        mismatches = ({"model":"other","effort":"exact"}, {"effort":"wrong"}, {"model":"other"})
        for reported in mismatches:
            with self.subTest(reported=reported):
                r=validate_receipt(self.compiled,dict(self.base,reported=reported))
                self.assertEqual(r["status"],"blocked")
                self.assertEqual(r["claimed_status"],"completed")
                self.assertFalse(r["reported_match"])
                self.assertTrue(r["blockers"])
                self.assertFalse(r["identity_attested"])
                self.assertEqual(r["verification"],"unverified")

    def test_missing_stays_unknown_partial_and_blocked_still_expressible(self):
        for reported in (None, {}, {"effort":"exact"}):
            r=validate_receipt(self.compiled,dict(self.base,reported=reported))
            self.assertIsNone(r["reported_match"])
            self.assertEqual(r["verification"],"unverified")
            self.assertEqual(r["status"],"completed")
        for status in ("blocked","partial"):
            r=validate_receipt(self.compiled,dict(self.base,status=status,
                reported={"model":"other"},blockers=["No matching model available"]))
            self.assertEqual(r["status"],status)
            self.assertFalse(r["reported_match"])
