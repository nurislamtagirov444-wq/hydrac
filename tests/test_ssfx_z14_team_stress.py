"""Bounded synthetic Z14 team assignment/router integration stress.
No network, provider calls, dispatch, or independently attested real workers.
"""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import random
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from ssfx.team_policy import plan_assignment, roster_status, PolicyError
from ssfx.tool_router import route_tool, RouterError


SEED=1401
FAMILIES={key:8 for key in ("overlap","stale","unknown","roles","planned",
                           "determinism","review","budget")}
BASE="a"*40
NOW=10000


def fixture(family,i):
    # Distinct bounded task IDs and synthetic path names. No real account data.
    task_id=f"Z14-{family}-{i}"
    path=f"ssfx/synthetic-{i}/file.py"
    journal={"schema":1,"tasks":[{"number":n,"reported":n<14,
             "implementation":"tested" if n<14 else ("in_progress" if n==14 else "queued"),
             "evidence":["synthetic-fixture"]} for n in range(1,16)]}
    def slot(role,principal,**kw):
        row={"role":role,"principal":principal,"local_confirmed":True,"acknowledged":True,
             "available":True,"capabilities":["read_refs"],"budget_remaining":10}
        row.update(kw)
        return row
    auth={"D1-01":slot("worker","worker-fixture"),"D1-05":slot("reviewer","review-fixture")}
    req={"owner_task":14,"task_id":task_id,"base_sha":BASE,"paths":[path],
         "dependencies":[],"budget":2,"required_capabilities":["read_refs"]}
    args={"authority":auth,"active_assignments":[],"completed_dependencies":[],
          "expected_base":BASE,"approved_paths":["ssfx"]}
    return dict(journal=journal,request=req,args=args,path=path,slot=slot)


def cli(f,command,candidates=None,route=None):
    manifest={"schema":1,**f["args"],"candidates":candidates or [],"trusted_now":NOW}
    with TemporaryDirectory() as d:
        argv=[sys.executable,"-m","ssfx.team_cli",command]
        items=[("journal",f["journal"]),("manifest",manifest)]
        if route is not None:items.append(("request",{"assignment":f["request"],"route":route}))
        for name,value in items:
            path=Path(d)/(name+".json");path.write_text(json.dumps(value),encoding="utf-8")
            argv += ["--"+name,str(path)]
        result=subprocess.run(argv,text=True,capture_output=True,timeout=10)
        return result.returncode,json.loads(result.stdout)


def selected(f):
    return plan_assignment(f["request"],f["journal"],**f["args"])


def route_fixture(f,plan):
    r={"owner_task":14,"task_id":f["request"]["task_id"],"base_sha":BASE,
       "worker":plan["worker"],"capability":"read_refs","action":"read",
       "sensitivity":"public","account_alias":"fixture","target_id":"target",
       "paths":[f["path"]],"model":None,"effort":None,"budget_units":2,
       "paid_authorized":False,"approved_route_ids":["route-a","route-b","route-c"],
       "prior_outcome":"none","require_attestation":False}
    def c(rid,kind="connector",cost=0,**kw):
        out={"route_id":rid,"kind":kind,"worker":plan["worker"],"capability":"read_refs","actions":["read"],
             "sensitivity":"public","account_alias":"fixture","target_id":"target",
             "paths":[f["path"]],"model":None,"effort":None,"cost_units":cost,
             "paid":False,"status":"verified","evidence_grade":"independent",
             "evidence_ref":"fixture-evidence","observed_at":NOW-10,"expires_at":NOW+10,
             "model_attested":False,"base_sha":BASE}
        out.update(kw)
        return out
    return r,c


class Z14TeamStress(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.counts=Counter()

    @classmethod
    def tearDownClass(cls):
        count=sum(cls.counts.values())
        print("Z14_TEAM_STRESS "+json.dumps({"seed":SEED,"cases_per_family":dict(cls.counts),
              "total":count,"failures":sum(FAMILIES.values())-count,"synthetic_only":True,
              "provider_calls":0,"dispatch_authorized":False,"identity_attested":False},sort_keys=True))
        if dict(cls.counts)!=FAMILIES:
            raise AssertionError("Z14 scenario coverage mismatch")

    def complete(self,family):
        type(self).counts[family]+=1

    def no_dispatch(self,row):
        self.assertIs(row["dispatch"],False)
        self.assertIs(row["authority_granted"],False)

    def plan(self,f):
        plan=selected(f)
        self.no_dispatch(plan)
        self.assertEqual(plan["status"],"planned")
        self.assertEqual(plan["worker"],"D1-01")
        self.assertEqual(plan["reviewer"],"D1-05")
        self.assertEqual(plan["budget"],f["request"]["budget"])
        self.assertEqual(plan["required_capabilities"],f["request"]["required_capabilities"])
        return plan

    def route(self,req,candidates,plan,now=NOW):
        result=route_tool(req,candidates,trusted_now=now,assignment=plan)
        self.no_dispatch(result)
        return result

    def test_overlap_paths(self):
        for i in range(8):
            with self.subTest(case=i):
                f=fixture("overlap",i)
                f["args"]["authority"].update({"D2-01":f["slot"]("worker","other-worker"),
                                               "D2-05":f["slot"]("reviewer","other-reviewer")})
                path=f["path"]
                conflict=[path,path.rsplit("/",1)[0],path.upper(),path.rsplit("/",1)[0].upper()][i%4]
                f["args"]["active_assignments"]=[{"task_id":"Z14-other","worker":"D2-01",
                                                "reviewer":"D2-05","worker_principal":"other-worker",
                                                "reviewer_principal":"other-reviewer","paths":[conflict]}]
                result=selected(f);self.no_dispatch(result)
                self.assertEqual(result["status"],"blocked")
                self.assertEqual(result["reason"],"path_conflict")
                # Conflicting existing reservations cannot be silently accepted, even when
                # neither path belongs to the new request.
                first={"task_id":"Z14-active-a","worker":"D2-01","reviewer":"D2-05",
                       "worker_principal":"a-worker","reviewer_principal":"a-reviewer",
                       "paths":["ssfx/occupied"]}
                second={"task_id":"Z14-active-b","worker":"D3-01","reviewer":"D3-05",
                        "worker_principal":"b-worker","reviewer_principal":"b-reviewer",
                        "paths":["SSFX/OCCUPIED/child.py"]}
                f["args"]["active_assignments"]=[first,second]
                with self.assertRaises(PolicyError) as cx:selected(f)
                self.assertEqual(cx.exception.code,"conflicting_active_paths")
                second["paths"]=["ssfx/nonoverlap.py"]
                second["worker_principal"]=first["worker_principal"]
                with self.assertRaises(PolicyError) as cx:selected(f)
                self.assertEqual(cx.exception.code,"conflicting_active_capacity")
                fresh=fixture("overlap",i)
                fresh["args"]["approved_paths"]=["SSFX"]
                with self.assertRaises(PolicyError) as cx:selected(fresh)
                self.assertEqual(cx.exception.code,"scope_not_approved")
                plan=self.plan(fixture("overlap",i));req,c=route_fixture(fresh,plan)
                upper=deepcopy(req);upper["paths"]=[fresh["path"].upper()]
                self.assertEqual(self.route(upper,[c("route-a",paths=upper["paths"])],plan)["reason"],"assignment_mismatch")
                self.assertEqual(self.route(req,[c("route-a",paths=[fresh["path"].upper()])],plan)["reason"],"no_verified_route")
                self.complete("overlap")

    def test_stale_capability(self):
        for i in range(8):
            with self.subTest(case=i):
                f=fixture("stale",i);plan=self.plan(f);req,c=route_fixture(f,plan)
                changes=[{"expires_at":NOW-1},{"observed_at":NOW+1,"expires_at":NOW+10},
                         {"base_sha":"b"*40},{"status":"installed"},
                         {"evidence_grade":"self_report"},{"status":"reported"},
                         {"status":"error"},{"evidence_grade":"catalog"}][i]
                result=self.route(req,[c("route-a",**changes)],plan)
                self.assertEqual(result["status"],"blocked")
                self.assertEqual(result["reason"],"no_verified_route")
                self.complete("stale")

    def test_unknown_prevents_fallback(self):
        for i in range(8):
            with self.subTest(case=i):
                f=fixture("unknown",i);plan=self.plan(f);req,c=route_fixture(f,plan)
                req["prior_outcome"]="unknown"
                candidates=[c("route-b","connector",1),c("route-a","reuse",0)]
                result=self.route(req,candidates,plan)
                self.assertEqual(result["status"],"blocked")
                self.assertEqual(result["reason"],"unknown_prior_operation")
                self.complete("unknown")

    def test_role_and_action_gate(self):
        for i in range(8):
            with self.subTest(case=i):
                f=fixture("roles",i);plan=self.plan(f);req,c=route_fixture(f,plan)
                if i%2==0:
                    f["args"]["authority"]["D1-01"]["role"]="reviewer"
                    result=selected(f);self.no_dispatch(result)
                    self.assertEqual(result["status"],"blocked")
                    self.assertEqual(result["reason"],"no_eligible_worker")
                else:
                    wrong=deepcopy(req);wrong["worker"]="D1-05"
                    result=self.route(wrong,[c("route-a")],plan)
                    self.assertEqual(result["status"],"blocked")
                    self.assertEqual(result["reason"],"assignment_mismatch")
                    rc,projection=cli(f,"plan",[c("route-a")],wrong)
                    self.assertEqual(rc,2);self.no_dispatch(projection)
                    result=self.route(req,[c("route-a",worker="D1-05")],plan)
                    self.assertEqual(result["status"],"blocked")
                    self.assertEqual(result["reason"],"no_verified_route")
                    wrong_cap=deepcopy(req);wrong_cap["capability"]="other-cap"
                    candidate=c("route-a",capability="other-cap")
                    result=self.route(wrong_cap,[candidate],plan)
                    self.assertEqual(result["status"],"blocked")
                    self.assertEqual(result["reason"],"assignment_mismatch")
                    rc,projection=cli(f,"plan",[candidate],wrong_cap)
                    self.assertEqual(rc,2);self.no_dispatch(projection)
                    req["action"]="write"
                    result=self.route(req,[c("route-a")],plan)
                    self.assertEqual(result["status"],"blocked")
                    self.assertEqual(result["reason"],"no_verified_route")
                self.complete("roles")

    def test_planned_not_verified(self):
        for i in range(8):
            with self.subTest(case=i):
                f=fixture("planned",i)
                key=("local_confirmed","acknowledged","available","local_confirmed")[i%4]
                f["args"]["authority"]["D1-01"][key]=False
                roster=roster_status(f["args"]["authority"])
                self.assertEqual(len(roster),18)
                self.assertEqual(len([r for r in roster if r["slot"]!="D4"]),17)
                d4=next(r for r in roster if r["slot"]=="D4")
                self.assertEqual(d4["confirmation"],"candidate")
                self.assertFalse(d4["available"])
                rc,projection=cli(f,"roster")
                self.assertEqual(rc,0);self.no_dispatch(projection)
                self.assertEqual(projection["planned_slots"],roster[:-1])
                self.assertEqual(projection["onboarding"],d4)
                self.assertEqual(projection["evidence_basis"],"supplied_local_snapshot_not_authenticated")
                worker=next(r for r in roster if r["slot"]=="D1-01")
                self.assertFalse(worker["available"])
                self.assertEqual(worker["confirmation"],"reported_unconfirmed" if key=="local_confirmed" else "confirmed")
                altered=deepcopy(f["args"]["authority"])
                altered["D4"]=f["slot"]("worker","candidate-only")
                with self.assertRaises(PolicyError) as cx:
                    roster_status(altered)
                self.assertEqual(cx.exception.code,"unknown_capacity_slot")
                result=selected(f);self.no_dispatch(result)
                self.assertEqual(result["status"],"blocked")
                self.assertEqual(result["reason"],"no_eligible_worker")
                self.complete("planned")

    def test_deterministic_routing(self):
        rng=random.Random(SEED)
        for i in range(8):
            with self.subTest(case=i):
                f=fixture("determinism",i);plan=self.plan(f);req,c=route_fixture(f,plan)
                req["paid_authorized"]=True # synthetic planner permission only; never executes or charges
                candidates=[c("route-a","connector",1),c("route-b","reuse",0),c("route-c","docs",0)]
                rng.shuffle(candidates)
                result=self.route(req,candidates,plan)
                self.assertEqual(result["status"],"planned")
                self.assertEqual(result["route_id"],"route-b")
                self.assertEqual(result["estimated_cost_units"],0)
                auth=list(f["args"]["authority"].items());rng.shuffle(auth)
                f["args"]["authority"]=dict(auth)
                self.assertEqual(selected(f),plan)
                self.assertEqual(self.route(req,list(reversed(candidates)),plan),result)
                rc,projection=cli(f,"plan",candidates,req)
                self.assertEqual(rc,0);self.no_dispatch(projection)
                self.assertEqual(projection["assignment"],plan)
                self.assertEqual(projection["route"],result)
                self.assertEqual(projection["evidence_basis"],"supplied_local_snapshot_not_authenticated")
                # Allocation can hold 17/32 disjoint paths. A route request remains narrow.
                wide=fixture("determinism",i)
                size=17 if i%2==0 else 32
                wide["request"]["paths"]=[wide["path"]]+[f"ssfx/wide-{j}.py" for j in range(size-1)]
                wide_plan=self.plan(wide)
                self.assertEqual(len(wide_plan["paths"]),size)
                narrow,maker=route_fixture(wide,wide_plan)
                self.assertEqual(self.route(narrow,[maker("route-a")],wide_plan)["status"],"planned")
                narrow["paths"]=wide["request"]["paths"][:17]
                with self.assertRaises(RouterError):self.route(narrow,[maker("route-a")],wide_plan)
                self.complete("determinism")

    def test_independent_reviewer(self):
        for i in range(8):
            with self.subTest(case=i):
                f=fixture("review",i)
                f["args"]["authority"]["D1-05"]["principal"]="worker-fixture"
                result=selected(f);self.no_dispatch(result)
                self.assertEqual(result["status"],"blocked")
                self.assertEqual(result["reason"],"no_independent_reviewer")
                # An original busy principal remains unavailable under a different
                # slot even after the host rotates or removes the old authority row.
                fresh=fixture("review",i)
                if i%2:
                    fresh["args"]["authority"]["D2-01"]=fresh["slot"]("worker","rotated-worker")
                fresh["args"]["active_assignments"]=[{"task_id":"Z14-busy","worker":"D2-01",
                    "reviewer":"D2-05","worker_principal":"worker-fixture",
                    "reviewer_principal":"other-reviewer","paths":["ssfx/unrelated.py"]}]
                result=selected(fresh);self.no_dispatch(result)
                self.assertEqual(result["status"],"blocked")
                self.assertEqual(result["reason"],"no_eligible_worker")
                self.complete("review")

    def test_exact_budget(self):
        for i in range(8):
            with self.subTest(case=i):
                f=fixture("budget",i)
                f["args"]["authority"]["D1-01"]["budget_remaining"]=2
                plan=self.plan(f);req,c=route_fixture(f,plan)
                req["paid_authorized"]=True # fixture-only explicit budget permission
                good=self.route(req,[c("route-a","connector",2)],plan)
                self.assertEqual(good["status"],"planned")
                self.assertEqual(good["estimated_cost_units"],2)
                excess=deepcopy(req);excess["budget_units"]=3
                candidate=c("route-a","connector",3)
                result=self.route(excess,[candidate],plan)
                self.assertEqual(result["status"],"blocked")
                self.assertEqual(result["reason"],"assignment_mismatch")
                rc,projection=cli(f,"plan",[candidate],excess)
                self.assertEqual(rc,2);self.no_dispatch(projection)
                unpaid=deepcopy(req);unpaid["paid_authorized"]=False
                self.assertEqual(self.route(unpaid,[c("route-a","connector",2)],plan)["status"],"blocked")
                bad=self.route(req,[c("route-a","connector",3)],plan)
                self.assertEqual(bad["status"],"blocked")
                self.assertEqual(bad["reason"],"no_verified_route")
                f["args"]["authority"]["D1-01"]["budget_remaining"]=1
                result=selected(f);self.no_dispatch(result)
                self.assertEqual(result["status"],"blocked")
                self.assertEqual(result["reason"],"no_eligible_worker")
                self.complete("budget")


if __name__=="__main__":
    unittest.main()
