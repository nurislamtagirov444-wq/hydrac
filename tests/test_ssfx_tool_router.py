"""Synthetic routing decisions; no actual tool or provider invocation."""
from copy import deepcopy
import unittest
from ssfx.tool_router import RouterError, route_tool

NOW=1000
def fixture():
    r=dict(owner_task=14,task_id="Z14-tools",base_sha="a"*40,worker="D1-01",
           capability="read_repo",action="read",sensitivity="private",account_alias="approved-account",
           target_id="repo-a",paths=["ssfx/router.py"],model=None,effort=None,budget_units=3,
           paid_authorized=False,approved_route_ids=["connector-a","reuse-a"],prior_outcome="none",
           require_attestation=False)
    c=dict(route_id="connector-a",kind="connector",worker=r["worker"],capability=r["capability"],actions=["read"],
           sensitivity="private",account_alias=r["account_alias"],target_id=r["target_id"],
           paths=["ssfx"],model=None,effort=None,cost_units=0,paid=False,status="verified",
           evidence_grade="independent",evidence_ref="check-1",observed_at=900,expires_at=1100,
           model_attested=False,base_sha=r["base_sha"])
    a=dict(status="planned",reason="planned",worker=r["worker"],reviewer="D1-02",
           task_id=r["task_id"],base_sha=r["base_sha"],paths=["ssfx"],dispatch=False,
           authority_granted=False,required_capabilities=[r["capability"]],budget=r["budget_units"])
    return r,c,a

class RouterTests(unittest.TestCase):
    def plan(self,r,c,a):
        return route_tool(r,c,trusted_now=NOW,assignment=a)

    def test_cheapest_sufficient_deterministic(self):
        r,c,a=fixture();reuse={**c,"route_id":"reuse-a","kind":"reuse"}
        self.assertEqual(self.plan(r,[c,reuse],a),self.plan(r,[reuse,c],a))
        out=self.plan(r,[c,reuse],a)
        self.assertEqual(out["route_id"],"reuse-a");self.assertFalse(out["dispatch"])
        self.assertFalse(out["authority_granted"])

    def test_catalog_report_stale_and_error_hold(self):
        r,c,a=fixture()
        for change in ({"status":"installed"},{"status":"reported"},{"evidence_grade":"self_report"},
                       {"evidence_grade":"catalog"},{"expires_at":NOW},{"status":"error"},
                       {"observed_at":NOW+1}):
            self.assertEqual(self.plan(r,[{**c,**change}],a)["reason"],"no_verified_route")

    def test_scope_account_target_and_budget(self):
        r,c,a=fixture()
        for change in ({"account_alias":"other"},{"target_id":"other"},{"paths":["other"]},
                       {"cost_units":None},{"paid":True},{"cost_units":4},{"sensitivity":"public"},
                       {"base_sha":"b"*40}):
            self.assertEqual(self.plan(r,[{**c,**change}],a)["reason"],"no_verified_route")
        self.assertEqual(self.plan({**r,"paid_authorized":True},[{**c,"cost_units":2,"paid":True}],a)["status"],"planned")

    def test_unknown_and_assignment_mismatch_no_route(self):
        r,c,a=fixture()
        self.assertEqual(self.plan({**r,"prior_outcome":"unknown"},[c],a)["reason"],"unknown_prior_operation")
        self.assertEqual(self.plan(r,[c],{**a,"worker":"D2-01"})["reason"],"assignment_mismatch")
        self.assertEqual(self.plan(r,[c],{**a,"paths":["unrelated"]})["reason"],"assignment_mismatch")

    def test_exact_model_attestation_and_no_write_reuse(self):
        r,c,a=fixture()
        r.update(model="model-a",effort="high",require_attestation=True)
        c.update(model="model-a",effort="high")
        self.assertEqual(self.plan(r,[c],a)["status"],"blocked")
        c["model_attested"]=True
        self.assertEqual(self.plan(r,[c],a)["status"],"planned")
        self.assertEqual(self.plan(r,[{**c,"effort":"low"}],a)["status"],"blocked")
        r,c,a=fixture();r["action"]="write";c.update(kind="reuse",actions=["write"])
        self.assertEqual(self.plan(r,[c],a)["status"],"blocked")

    def test_plan_worker_capability_and_budget_cannot_expand(self):
        r,c,a=fixture()
        self.assertEqual(self.plan(r,[{**c,"worker":"D2-01"}],a)["reason"],"no_verified_route")
        self.assertEqual(self.plan({**r,"capability":"write_repo"},[{**c,"capability":"write_repo"}],a)["reason"],"assignment_mismatch")
        self.assertEqual(self.plan({**r,"budget_units":4},[c],a)["reason"],"assignment_mismatch")
        self.assertEqual(self.plan(r,[c],{**a,"required_capabilities":[]})["reason"],"assignment_mismatch")

    def test_full_plan_path_bounds_keep_narrow_exact_case_route(self):
        r,c,a=fixture()
        for n in (16,17,32):
            paths=["ssfx/router.py"]+["work/file-%d.py"%i for i in range(n-1)]
            with self.subTest(path_count=n):
                self.assertEqual(self.plan(r,[c],{**a,"paths":paths})["status"],"planned")
                self.assertEqual(self.plan(r,[c],{**a,"paths":["SSFX/router.py"]+paths[1:]})["reason"],
                                 "assignment_mismatch")
        self.assertEqual(self.plan(r,[c],{**a,"paths":["ssfx/router.py"]+
                         ["work/file-%d.py"%i for i in range(32)]})["reason"],"assignment_mismatch")
        with self.assertRaises(RouterError):
            self.plan({**r,"paths":["ssfx/file-%d.py"%i for i in range(17)]},[c],a)

    def test_malformed_and_duplicate_reject(self):
        r,c,a=fixture()
        for changes in ({"cost_units":True},{"actions":[[]]},{"expires_at":False}):
            with self.assertRaises(RouterError):self.plan(r,[{**c,**changes}],a)
        with self.assertRaises(RouterError):self.plan(r,[c,deepcopy(c)],a)

if __name__=="__main__":unittest.main()
