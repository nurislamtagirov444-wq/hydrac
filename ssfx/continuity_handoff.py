"""Pure handoff recommendation. No reservation, authority, dispatch or retry.

The trusted host must independently observe that the NEW logical work is
untouched, authenticate proof/authority, read the exact continuity projection
and preserve all active holds. Missing projection is not evidence of no attempt.
A returned team plan is a candidate only; the continuity coordinator must reserve
and revalidate it independently. Do not retry or reroute the prior operation.
"""
import re
from .coordination import path_ok, within
from .delivery_contract import DeliveryIntent
from .team_policy import plan_assignment, PolicyError

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z",re.ASCII)
_SHA = re.compile(r"[a-f0-9]{64}\Z",re.ASCII)
PROOF = set("kind task_id base_sha authority_revision observed_at expires_at evidence_ref prior_intent_digest prior_paths prior_principal new_operation_id new_nonce_sha256 independent_confirmed lineage_authorized".split())
PROJECTION = set("operation_id owner_task task_id intent_digest source_sha spec_rev plan_digest authority_revision state reason reserved_at expires_at checkpoint_at holds_resources attempt_consumed retry_allowed dispatch_authorized verified_live".split())

def _id(v):
    return type(v) is str and _ID.fullmatch(v) is not None

def _digest(v):
    return type(v) is str and _SHA.fullmatch(v) is not None

def _time(v):
    return type(v) is int and 0<=v<=253402300799

def _paths(v):
    return type(v) is list and 1<=len(v)<=32 and all(path_ok(p) for p in v)

def _overlap(a,b):
    return any(within(p.casefold(),q.casefold()) or within(q.casefold(),p.casefold()) for p in a for q in b)

def _result(reason,plan=None):
    return {"status":"planned" if plan is not None else "blocked","reason":reason,
            "plan":plan,"dispatch":False,"authority_granted":False,"retry_allowed":False}

def recommend_handoff(request,journal,*,authority,active_assignments,completed_dependencies,
                      expected_base,approved_paths,authority_revision,now,prior_intent,
                      prior_projection,candidate_projection,proof):
    """Recommend distinct untouched work, or distinct authorized lineage after
    explicit pre-arm release. A post-arm outcome is never reopened here.
    Candidate projection must be absent AND positive independent proof recent.
    """
    if candidate_projection is not None:
        return _result("candidate_already_reserved")
    if type(prior_intent) is not DeliveryIntent or type(proof) is not dict or set(proof)!=PROOF:
        return _result("positive_proof_required")
    p=proof
    if (p["independent_confirmed"] is not True or p["lineage_authorized"] is not True
        or not _id(p["evidence_ref"]) or not _id(p["prior_principal"])
        or not _id(p["new_operation_id"]) or not _digest(p["new_nonce_sha256"])
        or not _digest(authority_revision) or p["authority_revision"]!=authority_revision
        or not _time(now) or not _time(p["observed_at"]) or not _time(p["expires_at"])
        or not p["observed_at"]<=now<p["expires_at"] or not _paths(p["prior_paths"])):
        return _result("positive_proof_required")
    if (type(request) is not dict or p["task_id"]!=request.get("task_id")
        or p["base_sha"]!=request.get("base_sha") or p["base_sha"]!=expected_base
        or p["prior_intent_digest"]!=prior_intent.sha256
        or p["prior_principal"]!=prior_intent.host_id
        or request.get("task_id")==prior_intent.task_id
        or p["new_operation_id"]==prior_intent.operation_id
        or p["new_nonce_sha256"]==prior_intent.nonce_sha256):
        return _result("lineage_mismatch")
    if prior_projection is not None:
        q=prior_projection
        if (type(q) is not dict or set(q)!=PROJECTION
            or q["operation_id"]!=prior_intent.operation_id
            or q["owner_task"]!=prior_intent.owner_task or q["task_id"]!=prior_intent.task_id
            or q["intent_digest"]!=prior_intent.sha256 or q["source_sha"]!=prior_intent.source_sha
            or q["spec_rev"]!=prior_intent.spec_rev or not _digest(q["plan_digest"])
            or not _digest(q["authority_revision"]) or not _time(q["checkpoint_at"])
            or not _time(q["reserved_at"]) or not _time(q["expires_at"])
            or not q["reserved_at"]<=q["checkpoint_at"]<=now or q["expires_at"]<=q["reserved_at"]
            or q["retry_allowed"] is not False or q["dispatch_authorized"] is not False
            or q["verified_live"] is not False or q["state"] not in ("reserved","unknown","observed","definitive_non_execution","released")
            or type(q["attempt_consumed"]) is not bool
            or type(q["holds_resources"]) is not bool
            or q["holds_resources"] != (q["state"]!="released")
            or (q["state"]=="reserved" and q["attempt_consumed"] is not False)
            or (q["state"] in ("unknown","observed","definitive_non_execution")
                and q["attempt_consumed"] is not True)):
            return _result("prior_projection_mismatch")
    if prior_projection is None or prior_projection["holds_resources"] is True:
        if (type(active_assignments) is not list or not any(type(a) is dict and
                a.get("task_id")==prior_intent.task_id and a.get("worker")==prior_intent.recipient
                and a.get("worker_principal")==p["prior_principal"] and a.get("paths")==p["prior_paths"]
                for a in active_assignments)):
            return _result("prior_hold_not_accounted")
    if p["kind"]=="released_pre_arm":
        q=prior_projection
        if (q is None or q["state"]!="released" or q["attempt_consumed"] is not False
            or q["holds_resources"] is not False or q["reason"] not in ("cancelled","revoked","expired")):
            return _result("prior_hold_or_review_only")
        if q["reason"]=="expired" and q["checkpoint_at"]<q["expires_at"]:
            return _result("prior_projection_mismatch")
    elif p["kind"]=="untouched_independent":
        if not _paths(request.get("paths")) or _overlap(request["paths"],p["prior_paths"]):
            return _result("independence_not_proven")
    else:
        return _result("positive_proof_required")
    # Keep every existing assignment and hold. Never drop the old principal
    # or paths from active_assignments. Exclude prior recipient/principal from
    # candidate capacity without changing the caller's authority mapping.
    if type(authority) is not dict:
        return _result("invalid_plan_inputs")
    rows={}
    for slot,row in authority.items():
        if type(row) is not dict:
            return _result("invalid_plan_inputs")
        rows[slot]=dict(row)
        if slot==prior_intent.recipient or row.get("principal")==p["prior_principal"]:
            rows[slot]["available"]=False
    try:
        plan=plan_assignment(request,journal,authority=rows,active_assignments=active_assignments,
                             completed_dependencies=completed_dependencies,expected_base=expected_base,
                             approved_paths=approved_paths)
    except (PolicyError,TypeError,KeyError,ValueError):
        return _result("invalid_plan_inputs")
    if plan["status"]!="planned":
        return _result(plan["reason"])
    return _result("distinct_untouched_plan" if p["kind"]=="untouched_independent" else
                   "released_pre_arm_new_lineage_plan",plan)
