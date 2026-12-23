import unittest
from pathlib import Path
import copy
import json
from ssfx import hq_cli as h

REV="ca48e01bde7a85ceb78754b1f2becb12a42721cd"
WHEN="2026-12-23T18:00:00Z"
ROOT=Path(__file__).resolve().parents[1]
def fixture():
    return {"schema":1,"tasks":[{"number":1,"title":"Previous","reported":True,"implementation":"tested","acceptance":"partial","evidence":["https://github.com/"+h.REPO+"/actions/runs/123"],"remaining":"Live not verified."},
            {"number":2,"title":"Active","reported":False,"implementation":"in_progress","acceptance":"pending","evidence":["https://github.com/"+h.REPO+"/commit/"+REV],"remaining":"Not yet reported."},
            {"number":3,"title":"Later","reported":False,"implementation":"queued","acceptance":"pending","evidence":["https://github.com/"+h.REPO+"/commit/"+REV],"remaining":"Await report."}]}
def request(**changes):
    q={"task":2,"recipient":"D1-03","base_sha":REV,"scope":["ssfx/hq_cli.py"],"goal":"Check local snapshot","constraints":["No live traffic"],"acceptance":["Tests use fixtures"],"deliverable":"Report","priority":"normal"}
    q.update(changes);return q
class HQTests(unittest.TestCase):
    def test_pinned_public_journal_projection(self):
        journal=h.read_json(ROOT/"coordination/task-journal.json")
        snap=h.snapshot(journal,REV,WHEN)
        self.assertGreaterEqual(len(snap["journal"]["tasks"]),17)
        self.assertEqual(h.status(journal,REV,WHEN)["next_unreported"],h.validate(journal))
        self.assertEqual(snap["source"]["revision"],REV)
    def test_snapshot_matches_app_contract_and_claims_not_verified(self):
        s=h.snapshot(fixture(),REV,WHEN)
        self.assertEqual(set(s),{"schema","source","journal"})
        self.assertEqual(s["schema"],"ssfx.hq.snapshot.v1")
        self.assertEqual(s["source"],{"revision":REV,"observed_at":WHEN,"kind":"local_import"})
        st=h.status(fixture(),REV,WHEN)
        self.assertEqual(st["next_unreported"],2)
        self.assertEqual(st["reported_count"],1)
        self.assertEqual(st["planned_workers"],17)
        self.assertEqual(st["verified_live_workers"],None)
        self.assertFalse(st["launches_agents"])
    def test_draft_binding_and_app_contract(self):
        d=h.draft(fixture(),REV,WHEN,request())
        row=d["drafts"][0]
        self.assertEqual(d["schema"],"ssfx.hq.drafts.v1")
        self.assertEqual(set(row),{"id","task","command","priority","created_at"})
        command=json.loads(row["command"])
        self.assertEqual(command["recipient"],"D1-03")
        self.assertEqual(command["base_sha"],REV)
        self.assertFalse(command["dispatch"])
        self.assertEqual(command["scope"],["ssfx/hq_cli.py"])
        self.assertEqual(d,h.draft(fixture(),REV,WHEN,request()))
    def test_future_or_invalid_drafts_fail_closed(self):
        for req in [request(task=3),request(task=1),request(task=True),request(recipient="unknown"),request(base_sha="1"*40),request(scope=["../secret"]),request(scope=[".env"]),request(scope=["ssfx/A.py","ssfx/a.py"]),request(api_key="private"),request(goal="x"*5000),request(priority="critical"),request(goal="x"*1801),request(goal="Authorization: Bearer abc")]:
            with self.subTest(req=list(req)),self.assertRaises(ValueError):h.draft(fixture(),REV,WHEN,req)
        j=fixture();j["tasks"][1]["implementation"]="queued"
        with self.assertRaises(ValueError):h.draft(j,REV,WHEN,request())
    def test_unknown_journal_fields_and_malicious_evidence(self):
        for modify in [lambda j:j["tasks"][0].update(token="private"),lambda j:j.update(hidden={"password":"x"}),lambda j:j["tasks"][0].update(evidence=["https://example.com/secret"]),lambda j:j["tasks"][2].update(implementation="in_progress")]:
            j=fixture();modify(j)
            with self.assertRaises(ValueError):h.snapshot(j,REV,WHEN)
    def test_strict_json_decode(self):
        for raw in [b'{"x":1,"x":2}',b'{"x":NaN}',b'{"x":Infinity}',b'x'*131073]:
            with self.assertRaises(ValueError):h.decode(raw)
    def test_bad_revision_and_time(self):
        for rev,when in [("HEAD",WHEN),(REV,"yesterday"),(REV,"2026-02-31T00:00:00Z")]:
            with self.assertRaises(ValueError):h.snapshot(fixture(),rev,when)
