"""CLI tests with synthetic local inputs; no workers or tools invoked."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from ssfx.team_cli import main

BASE = "a"*40
JOURNAL = {"schema":1,"tasks":[{"number":1,"reported":False,
            "implementation":"in_progress","evidence":["fixture"]}]}
MANIFEST = {"schema":1,"authority":{},"active_assignments":[],
            "completed_dependencies":[],"expected_base":BASE,"approved_paths":["src"],
            "candidates":[],"trusted_now":100}
REQUEST = {"assignment":{"owner_task":1,"task_id":"Z1-demo","base_sha":BASE,"paths":["src/a.py"],
            "dependencies":[],"budget":1,"required_capabilities":["read_refs"]},
           "route":{"owner_task":1,"task_id":"Z1-demo","base_sha":BASE,"worker":"D1-01",
            "capability":"read_refs","action":"read","sensitivity":"public","account_alias":"fixture",
            "target_id":"target","paths":["src/a.py"],"model":None,"effort":None,"budget_units":1,
            "paid_authorized":False,"approved_route_ids":["fixture-route"],"prior_outcome":"none","require_attestation":False}}


class TeamCliTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def invoke(self, command, *, journal=JOURNAL, manifest=MANIFEST, request=None):
        args = [command]
        for name, value in (("journal",journal),("manifest",manifest),("request",request)):
            if value is not None:
                p = self.root / (name+".json")
                p.write_text(value if isinstance(value,str) else json.dumps(value),encoding="utf-8")
                args += ["--"+name,str(p)]
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            rc=main(args)
        response=json.loads(out.getvalue())
        self.assertIs(response["dispatch"],False)
        self.assertIs(response["authority_granted"],False)
        return rc,response

    def test_roster_and_status_do_not_invent_confirmations(self):
        rc,data=self.invoke("roster")
        self.assertEqual(rc,0)
        self.assertEqual(len(data["planned_slots"]),17)
        self.assertEqual(data["onboarding"]["slot"],"D4")
        self.assertTrue(all(x["confirmation"]=="unconfirmed" for x in data["planned_slots"]))
        self.assertEqual(data["evidence_basis"],"supplied_local_snapshot_not_authenticated")
        rc,data=self.invoke("status")
        self.assertEqual((rc,data["next_unreported"],data["journal_state"]),(0,1,"in_progress"))

    def test_plan_and_explain_block_without_confirmed_workers(self):
        for command in ("plan","explain"):
            with self.subTest(command=command):
                rc,data=self.invoke(command,request=REQUEST)
                self.assertEqual(rc,3)
                self.assertEqual(data["status"],"blocked")
                self.assertEqual(data["assignment"]["status"],"blocked")
                self.assertIsNone(data["route"])

    def test_invalid_input_not_echoed(self):
        for manifest in ('{"schema":1,"schema":1}',{**MANIFEST,"secret_fixture":"do-not-echo"},
                         {**MANIFEST,"trusted_now":True}):
            rc,data=self.invoke("roster",manifest=manifest)
            self.assertEqual(rc,2)
            self.assertEqual(data["status"],"invalid")
            self.assertNotIn("do-not-echo",json.dumps(data))

    def test_request_required_and_unknown_keys_rejected(self):
        rc,data=self.invoke("plan")
        self.assertEqual(rc,2)
        rc,data=self.invoke("plan",request={**REQUEST,"dispatch":True})
        self.assertEqual(rc,2)
        rc,data=self.invoke("status",request=REQUEST)
        self.assertEqual(rc,2)

    def test_route_cannot_expand_assignment_capability_or_budget(self):
        for changed in ({"capability":"other_capability"},{"budget_units":2},{"budget_units":True}):
            with self.subTest(changed=changed):
                req={**REQUEST,"route":{**REQUEST["route"],**changed}}
                rc,data=self.invoke("plan",request=req)
                self.assertEqual((rc,data["status"]),(2,"invalid"))

    def test_route_worker_must_match_selected_worker(self):
        row={"role":"worker","principal":"worker-1","local_confirmed":True,
             "acknowledged":True,"available":True,"capabilities":["read_refs"],"budget_remaining":1}
        manifest={**MANIFEST,"authority":{"D1-01":row,
                   "D1-02":{**row,"role":"reviewer","principal":"reviewer-1"}}}
        req={**REQUEST,"route":{**REQUEST["route"],"worker":"D1-03"}}
        rc,data=self.invoke("plan",manifest=manifest,request=req)
        self.assertEqual((rc,data["status"]),(2,"invalid"))
        # Same exact worker is eligible; absence of verified routes blocks, not sends.
        rc,data=self.invoke("plan",manifest=manifest,request=REQUEST)
        self.assertEqual(rc,3)
        self.assertEqual(data["assignment"]["worker"],"D1-01")
        self.assertEqual(data["route"]["status"],"blocked")

    def test_invalid_journal_rejected(self):
        rc,data=self.invoke("status",journal={"schema":1,"tasks":[{"number":2}]})
        self.assertEqual(rc,2)


if __name__=="__main__":
    unittest.main()
