"""Pure planning router. Inputs are independently verified host observations.

Catalog installation/reporting never proves capability. The host supplies current
owner grants and an exact team plan, authenticates the target and evidence, and
must separately obtain any confirmation, reserve actual budget and operation ID
before action. Prior UNKNOWN is a hold; no invocation or fallback account.
Cost is a bounded host estimate in one consistent unit, not billing telemetry.
"""
import re
from .coordination import path_ok, within

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z", re.ASCII)
SHA = re.compile(r"[a-f0-9]{40}\Z", re.ASCII)
KINDS = ("reuse", "connector", "docs", "api", "ui")
ACTIONS = {"read", "write", "send"}
SENSITIVITIES = {"public", "private"}
MAX_TIME = 253402300799
MAX_COST = 10**12
REQUEST = frozenset("owner_task task_id base_sha worker capability action sensitivity account_alias target_id paths model effort budget_units paid_authorized approved_route_ids prior_outcome require_attestation".split())
CANDIDATE = frozenset("route_id kind worker capability actions sensitivity account_alias target_id paths model effort cost_units paid status evidence_grade evidence_ref observed_at expires_at model_attested base_sha".split())

class RouterError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code

def _need(ok, code):
    if not ok:
        raise RouterError(code)

def _id(x):
    return type(x) is str and ID.fullmatch(x) is not None

def _sha(x):
    return type(x) is str and SHA.fullmatch(x) is not None

def _int(x, lo=0, hi=MAX_COST):
    return type(x) is int and lo <= x <= hi

def _enum(x, choices):
    return type(x) is str and x in choices

def _list(x, predicate, *, limit=64, minimum=1):
    return type(x) is list and minimum <= len(x) <= limit and all(predicate(v) for v in x) and len(x)==len(set(x))

def _pair(x):
    return (x["model"] is None and x["effort"] is None) or (_id(x["model"]) and _id(x["effort"]))

def _paths_fit(paths, scope):
    return all(any(within(p,q) for q in scope) for p in paths)

def _result(reason, candidate=None):
    return {"status": "blocked" if candidate is None else "planned", "reason":reason,
            "route_id":None if candidate is None else candidate["route_id"],
            "kind":None if candidate is None else candidate["kind"],
            "estimated_cost_units":None if candidate is None else candidate["cost_units"],
            "selected_evidence_ref":None if candidate is None else candidate["evidence_ref"],
            "dispatch":False,"authority_granted":False}

def route_tool(request, candidates, *, trusted_now, assignment):
    """Select a sufficient authorized route; never execute it or expand grants.

    The exact request binds account, target, revision, approved IDs and scope.
    Verified independent evidence and explicit expiry are supplied by the
    trusted host, not inferred from labels. A route with unknown costs is not
    eligible. Strict model/effort requires separately attested capability.
    Reuse/docs are read-only; public docs must never receive private data.
    """
    r = request
    _need(type(r) is dict and r.keys()==REQUEST, "invalid_request")
    _need(_int(r["owner_task"],1,10000) and _sha(r["base_sha"]) and
          all(_id(r[k]) for k in ("task_id","worker","capability","account_alias","target_id"))
          and _enum(r["action"],ACTIONS) and _enum(r["sensitivity"],SENSITIVITIES)
          and _list(r["paths"],path_ok,limit=16) and _pair(r)
          and _int(r["budget_units"]) and type(r["paid_authorized"]) is bool
          and type(r["require_attestation"]) is bool
          and (not r["require_attestation"] or r["model"] is not None)
          and _list(r["approved_route_ids"],_id,minimum=0)
          and _enum(r["prior_outcome"],{"none","settled","unknown"}), "invalid_request")
    prefix = "Z" + str(r["owner_task"])
    _need(r["task_id"] == prefix or (r["task_id"].startswith(prefix+"-") and len(r["task_id"])>len(prefix)+1), "invalid_request")
    _need(_int(trusted_now,0,MAX_TIME), "invalid_clock")
    _need(type(candidates) is list and len(candidates)<=128, "invalid_candidates")
    ids=set()
    for c in candidates:
        _need(type(c) is dict and c.keys()==CANDIDATE, "invalid_candidate")
        _need(all(_id(c[k]) for k in ("route_id","worker","capability","account_alias","target_id","evidence_ref"))
              and _sha(c["base_sha"]) and _enum(c["kind"],KINDS)
              and _list(c["actions"],lambda x:_enum(x,ACTIONS),limit=3)
              and _enum(c["sensitivity"],SENSITIVITIES)
              and _list(c["paths"],path_ok,limit=16) and _pair(c)
              and (c["cost_units"] is None or _int(c["cost_units"]))
              and type(c["paid"]) is bool and type(c["model_attested"]) is bool
              and _enum(c["status"],{"verified","installed","reported","error"})
              and _enum(c["evidence_grade"],{"independent","catalog","self_report"})
              and _int(c["observed_at"],0,MAX_TIME) and _int(c["expires_at"],0,MAX_TIME)
              and c["observed_at"]<c["expires_at"], "invalid_candidate")
        _need(c["route_id"] not in ids, "duplicate_route_id")
        ids.add(c["route_id"])
    if r["prior_outcome"]=="unknown":
        return _result("unknown_prior_operation")
    if (type(assignment) is not dict or assignment.get("status")!="planned"
        or assignment.get("dispatch") is not False or assignment.get("authority_granted") is not False
        or any(assignment.get(k)!=r[k] for k in ("task_id","worker","base_sha"))
        or not _list(assignment.get("required_capabilities"),_id,minimum=0)
        or r["capability"] not in assignment["required_capabilities"]
        or not _int(assignment.get("budget")) or r["budget_units"]>assignment["budget"]
        # Team plans own up to 32 paths; a single tool operation may use at most 16.
        or not _list(assignment.get("paths"),path_ok,limit=32)
        or not _paths_fit(r["paths"],assignment["paths"])):
        return _result("assignment_mismatch")
    eligible=[]
    for c in candidates:
        if (c["route_id"] not in r["approved_route_ids"] or c["status"]!="verified"
            or c["evidence_grade"]!="independent"
            or not c["observed_at"]<=trusted_now<c["expires_at"]
            or any(c[k]!=r[k] for k in ("base_sha","worker","capability","account_alias","target_id","model","effort"))
            or r["action"] not in c["actions"] or not _paths_fit(r["paths"],c["paths"])
            or r["sensitivity"]=="private" and c["sensitivity"]!="private"
            or c["cost_units"] is None or c["cost_units"]>r["budget_units"]
            or (c["paid"] or c["cost_units"]>0) and not r["paid_authorized"]
            or r["require_attestation"] and not c["model_attested"]
            or c["kind"] in {"reuse","docs"} and r["action"]!="read"
            or c["kind"]=="docs" and r["sensitivity"]!="public"):
            continue
        eligible.append(c)
    if not eligible:
        return _result("no_verified_route")
    choice=min(eligible,key=lambda c:(c["cost_units"],KINDS.index(c["kind"]),c["route_id"]))
    return _result("verified_route_planned",choice)
