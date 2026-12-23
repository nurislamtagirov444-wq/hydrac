"""Synthetic continuity handoff decisions: no dispatch or invocation."""
from copy import deepcopy
import unittest
from ssfx.continuity_handoff import recommend_handoff
from ssfx.delivery_contract import DeliveryIntent

NOW=1000
def fixture():
    journal={"schema":1,"tasks":[{"number":i,"reported":i<15,
        "implementation":"tested" if i<15 else "in_progress","evidence":["fixture"]}
        for i in range(1,16)]}
    old=DeliveryIntent(owner_task=15,recipient="D1-01",task_id="Z15-old",spec_rev="a"*64,
        source_sha="b"*40,provider="fixture",account_alias="account",account_revision="v1",
        model="fixture-model",effort="high",catalog_rev="v1",transport="fixture",host_id="host-a",
        tab_id=None,chat_id=None,payload_sha256="c"*64,nonce_sha256="d"*64,operation_id="old-op")
    request=dict(owner_task=15,task_id="Z15-new",base_sha="b"*40,paths=["work/new.py"],
                 dependencies=[],budget=3,required_capabilities=["read_repo"])
    def row(role,principal):
        return dict(role=role,principal=principal,local_confirmed=True,acknowledged=True,
                    available=True,capabilities=["read_repo"],budget_remaining=10)
    authority={"D1-01":row("worker","host-a"),"D1-02":row("reviewer","host-b"),
               "D1-03":row("worker","host-c"),"D1-04":row("reviewer","host-d")}
    active=[dict(task_id=old.task_id,worker=old.recipient,reviewer="D1-02",
                 worker_principal="host-a",reviewer_principal="host-b",paths=["work/old.py"])]
    proof=dict(kind="untouched_independent",task_id=request["task_id"],base_sha=request["base_sha"],
               authority_revision="e"*64,observed_at=900,expires_at=1100,evidence_ref="check-a",
               prior_intent_digest=old.sha256,prior_paths=["work/old.py"],prior_principal="host-a",
               new_operation_id="new-op",new_nonce_sha256="f"*64,independent_confirmed=True,
               lineage_authorized=True)
    projection=dict(operation_id=old.operation_id,owner_task=old.owner_task,task_id=old.task_id,
        intent_digest=old.sha256,source_sha=old.source_sha,spec_rev=old.spec_rev,plan_digest="a"*64,
        authority_revision=proof["authority_revision"],state="reserved",reason="lease_active",
        reserved_at=800,expires_at=1100,checkpoint_at=900,holds_resources=True,
        attempt_consumed=False,retry_allowed=False,dispatch_authorized=False,verified_live=False)
    args=dict(authority=authority,active_assignments=active,completed_dependencies=[],
              expected_base=request["base_sha"],approved_paths=["work"],authority_revision=proof["authority_revision"],
              now=NOW,prior_intent=old,prior_projection=projection,candidate_projection=None,proof=proof)
    return request,journal,args

class HandoffTests(unittest.TestCase):
    def test_independent_untouched_preserves_old_capacity(self):
        r,j,args=fixture();before=deepcopy(args["active_assignments"])
        out=recommend_handoff(r,j,**args)
        self.assertEqual(out["reason"],"distinct_untouched_plan")
        self.assertEqual(out["plan"]["worker"],"D1-03")
        self.assertEqual(out["plan"]["reviewer"],"D1-04")
        self.assertEqual(args["active_assignments"],before)
        self.assertFalse(out["dispatch"]);self.assertFalse(out["authority_granted"]);self.assertFalse(out["retry_allowed"])

    def test_missing_receipt_not_positive_proof_and_holds_count(self):
        r,j,args=fixture()
        args["prior_projection"]=None;args["proof"]["independent_confirmed"]=False
        self.assertEqual(recommend_handoff(r,j,**args)["reason"],"positive_proof_required")
        args["proof"]["independent_confirmed"]=True;args["active_assignments"]=[]
        self.assertEqual(recommend_handoff(r,j,**args)["reason"],"prior_hold_not_accounted")

    def test_armed_unknown_observed_never_retarget_original(self):
        r,j,args=fixture();args["proof"]["kind"]="released_pre_arm"
        for state in ("unknown","observed","definitive_non_execution","reserved"):
            q={**args["prior_projection"],"state":state,"attempt_consumed":state!="reserved"}
            with self.subTest(state=state):
                self.assertEqual(recommend_handoff(r,j,**{**args,"prior_projection":q})["reason"],
                                 "prior_hold_or_review_only")
        args["proof"]["kind"]="untouched_independent";r["paths"]=["WORK/old.py"]
        self.assertEqual(recommend_handoff(r,j,**args)["reason"],"independence_not_proven")

    def test_prearm_release_distinct_lineage_and_no_nonce_reuse(self):
        r,j,args=fixture();args["proof"]["kind"]="released_pre_arm"
        args["prior_projection"].update(state="released",reason="cancelled",holds_resources=False)
        args["active_assignments"]=[]
        out=recommend_handoff(r,j,**args)
        self.assertEqual(out["reason"],"released_pre_arm_new_lineage_plan")
        self.assertNotEqual(out["plan"]["worker"],args["prior_intent"].recipient)
        for key,value in (("new_operation_id",args["prior_intent"].operation_id),
                          ("new_nonce_sha256",args["prior_intent"].nonce_sha256)):
            proof={**args["proof"],key:value}
            self.assertEqual(recommend_handoff(r,j,**{**args,"proof":proof})["reason"],"lineage_mismatch")
        args["prior_projection"]["attempt_consumed"]=True
        self.assertEqual(recommend_handoff(r,j,**args)["reason"],"prior_hold_or_review_only")

    def test_incoherent_prior_projection_preserves_capacity(self):
        r,j,args=fixture()
        for state,held,consumed in (
            ("unknown",False,True),("observed",False,True),
            ("definitive_non_execution",False,True),("reserved",False,False),
            ("unknown",True,False),("observed",True,False),
            ("definitive_non_execution",True,False),("reserved",True,True),
            ("released",True,False),
        ):
            q={**args["prior_projection"],"state":state,"holds_resources":held,
               "attempt_consumed":consumed}
            with self.subTest(state=state,held=held,consumed=consumed):
                out=recommend_handoff(r,j,**{**args,"prior_projection":q})
                self.assertEqual(out["reason"],"prior_projection_mismatch")
                self.assertIsNone(out["plan"])
                self.assertFalse(out["dispatch"])

    def test_stale_projection_and_candidate_reservation(self):
        r,j,args=fixture()
        self.assertEqual(recommend_handoff(r,j,**{**args,"candidate_projection":args["prior_projection"]})["reason"],
                         "candidate_already_reserved")
        self.assertEqual(recommend_handoff(r,j,**{**args,"now":1101})["reason"],"positive_proof_required")
        self.assertEqual(recommend_handoff(r,j,**{**args,"prior_projection":{**args["prior_projection"],"checkpoint_at":1101}})["reason"],
                         "prior_projection_mismatch")
        self.assertEqual(recommend_handoff(r,j,**{**args,"authority_revision":"0"*64})["reason"],"positive_proof_required")

if __name__=="__main__":unittest.main()
