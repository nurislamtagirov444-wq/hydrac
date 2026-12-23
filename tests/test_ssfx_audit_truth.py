"""Historical snapshot integrity, not a claim about agents currently online."""
import json
from pathlib import Path
import unittest

ROOT=Path(__file__).resolve().parents[1]/"coordination"

def load(name):
    return json.loads((ROOT/name).read_text(encoding="utf-8"))

class AuditTruth(unittest.TestCase):
    def test_historical_roster(self):
        roster=load("roster-z5.json")
        groups=roster["teams"]
        self.assertEqual([len(x["slots"]) for x in groups],[7,5,5])
        self.assertEqual(len({s["id"] for x in groups for s in x["slots"]}),17)
        self.assertEqual(groups[0]["slots"][-1]["status"],"reserved")
        self.assertTrue(all(s["status"]=="not-confirmed" for team in groups[1:] for s in team["slots"]))
    def test_snapshot_is_not_live(self):
        snap=load("snapshot-z5.json")
        self.assertEqual([t["observed_workers"] for t in snap["teams"]],[6,None,None])
        self.assertEqual([t["subscription"] for t in snap["teams"]],["verified","not_confirmed","not_confirmed"])
        self.assertIn("не удостоверен",snap["protocol"]["validation_state"])
    def test_audit_evidence(self):
        journal=load("task-journal.json")
        for t in journal["tasks"]:
            self.assertTrue(t["remaining"])
            self.assertTrue(all(x.startswith("https://github.com/nurislamtagirov444-wq/hydrac/") for x in t["evidence"]))
        self.assertEqual(journal["tasks"][0]["acceptance"],"not_accepted")
        self.assertEqual(journal["tasks"][3]["acceptance"],"fixture_only")
        self.assertTrue(all(t["acceptance"]!="live_verified" for t in journal["tasks"][:5]))
