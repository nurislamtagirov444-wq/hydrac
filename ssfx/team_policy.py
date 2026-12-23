"""Pure team allocation planning. No dispatch, persisted state, or authority grants.
All capacity, principal, approved scope, dependency and base inputs are trusted
host assertions. Role labels do not establish identity, capabilities or consent.
"""
import re
from .coordination import path_ok, within
from .task_journal import validate
from .task_protocol import ID

PLANNED_SLOTS=tuple(f"D{team}-{i:02}" for team,count in ((1,7),(2,5),(3,5)) for i in range(1,count+1))
ROLES=frozenset({"coordinator","worker","reviewer","reserve"})
_REQUEST={"owner_task","task_id","base_sha","paths","dependencies","budget","required_capabilities"}
_AUTH={"role","principal","local_confirmed","acknowledged","available","capabilities","budget_remaining"}
_ACTIVE={"task_id","worker","reviewer","worker_principal","reviewer_principal","paths"}

class PolicyError(ValueError):
    def __init__(self,code):
        super().__init__(code);self.code=code

def _need(ok,code):
    if not ok:raise PolicyError(code)

def _id(v):
    return type(v) is str and ID.fullmatch(v) is not None

def _paths(v):
    _need(type(v) is list and 1<=len(v)<=32 and all(path_ok(p) for p in v),"invalid_paths")
    folded=[p.casefold() for p in v]
    _need(not any(within(p,q) or within(q,p) for i,p in enumerate(folded) for q in folded[i+1:]),"overlapping_scope")
    return list(v)

def _ids(v,maximum=32):
    _need(type(v) is list and len(v)<=maximum and all(_id(i) for i in v) and len(set(v))==len(v),"invalid_identifiers")
    return set(v)

def _budget(n,minimum=0):
    return type(n) is int and minimum<=n<=100000

def _authority(authority):
    _need(type(authority) is dict and set(authority)<=set(PLANNED_SLOTS),"unknown_capacity_slot")
    for slot,row in authority.items():
        _need(type(row) is dict and set(row)==_AUTH,"invalid_capacity_fields")
        _need(type(row["role"]) is str and row["role"] in ROLES and _id(row["principal"]),"invalid_capacity_role")
        _need(slot!="D1-07" or row["role"]=="reserve","reserve_slot_not_dispatchable")
        _need(all(type(row[k]) is bool for k in ("local_confirmed","acknowledged","available"))
              and _budget(row["budget_remaining"]),"invalid_capacity_state")
        _ids(row["capabilities"])
    return authority

def roster_status(authority):
    authority=_authority(authority);out=[]
    for slot in PLANNED_SLOTS:
        row=authority.get(slot)
        confirmed=bool(row and row["local_confirmed"])
        ack=bool(row and row["acknowledged"])
        out.append({"slot":slot,"role":row["role"] if row else ("reserve" if slot=="D1-07" else "unassigned"),
                    "confirmation":"confirmed" if confirmed else ("reported_unconfirmed" if ack else "unconfirmed"),
                    "acknowledged":ack,"available":bool(confirmed and ack and row["available"] and row["role"] in {"worker","reviewer"})})
    out.append({"slot":"D4","role":"unassigned","confirmation":"candidate","acknowledged":False,"available":False})
    return out

def plan_assignment(request,journal,*,authority,active_assignments,completed_dependencies,expected_base,approved_paths):
    """Plan one worker + independent reviewer, without reserving or invoking anything.
    Repeat calls with updated host assignments/capacity before using another plan.
    Capability labels merely constrain selection; tool_router must check current authority.
    Budget is in nonmonetary abstract integer units, matching router budget_units.
    Plan output is detached from mutable request data; the trusted host must preserve it.
    """
    _need(type(request) is dict and set(request)==_REQUEST,"invalid_request_fields")
    try:current=validate(journal)
    except (ValueError,TypeError,KeyError,AttributeError,RecursionError):raise PolicyError("invalid_journal") from None
    n=request["owner_task"];tid=request["task_id"]
    _need(type(n) is int and n==current and journal["tasks"][n-1]["implementation"]=="in_progress","owner_task_not_active")
    prefix=f"Z{n}"
    _need(_id(tid) and (tid==prefix or tid.startswith(prefix+"-") and len(tid)>len(prefix)+1),"wrong_task_lineage")
    base=request["base_sha"]
    _need(type(expected_base) is str and re.fullmatch(r"[a-f0-9]{40}",expected_base)
          and type(base) is str and base==expected_base,"stale_base")
    paths=_paths(request["paths"]);approved=_paths(approved_paths)
    _need(all(any(within(p,q) for q in approved) for p in paths),"scope_not_approved")
    deps=_ids(request["dependencies"]);done=_ids(completed_dependencies,256)
    _need(tid not in deps,"self_dependency")
    caps=_ids(request["required_capabilities"])
    budget=request["budget"];_need(_budget(budget,1),"invalid_budget")
    authority=_authority(authority)
    _need(type(active_assignments) is list and len(active_assignments)<=128,"invalid_active_assignments")
    busy=set();busy_principals=set();seen=set();occupied=[]
    # Active rows carry original trusted principals; current roster may rotate or remove them.
    for a in active_assignments:
        _need(type(a) is dict and set(a)==_ACTIVE and _id(a["task_id"]) and a["task_id"] not in seen,
              "invalid_active_assignment")
        _need(type(a["worker"]) is str and a["worker"] in PLANNED_SLOTS and type(a["reviewer"]) is str
              and a["reviewer"] in PLANNED_SLOTS and a["worker"]!=a["reviewer"],"invalid_active_slots")
        _need(_id(a["worker_principal"]) and _id(a["reviewer_principal"])
              and a["worker_principal"]!=a["reviewer_principal"],"invalid_active_principals")
        _need(not ({a["worker"],a["reviewer"]}&busy)
              and not ({a["worker_principal"],a["reviewer_principal"]}&busy_principals),"conflicting_active_capacity")
        ap=_paths(a["paths"])
        _need(not any(within(p.casefold(),q.casefold()) or within(q.casefold(),p.casefold())
                      for p in ap for q in occupied),"conflicting_active_paths")
        seen.add(a["task_id"])
        occupied.extend(ap)
        busy.update((a["worker"],a["reviewer"]))
        busy_principals.update((a["worker_principal"],a["reviewer_principal"]))
    def result(status,reason,worker=None,reviewer=None):
        return {"status":status,"reason":reason,"worker":worker,"reviewer":reviewer,
                "task_id":tid,"base_sha":base,"paths":list(paths),"required_capabilities":sorted(caps),"budget":budget,
                "dispatch":False,"authority_granted":False}
    if tid in seen:return result("blocked","already_assigned")
    if any(within(p.casefold(),q.casefold()) or within(q.casefold(),p.casefold()) for p in paths for q in occupied):
        return result("blocked","path_conflict")
    if not deps<=done:return result("blocked","dependency_pending")
    def eligible(slot,role,minimum,required):
        row=authority.get(slot)
        return bool(row and row["role"]==role and row["local_confirmed"] and row["acknowledged"]
                    and row["available"] and slot not in busy and row["principal"] not in busy_principals
                    and row["budget_remaining"]>=minimum and required<=set(row["capabilities"]))
    workers=[s for s in PLANNED_SLOTS if eligible(s,"worker",budget,caps)]
    if not workers:return result("blocked","no_eligible_worker")
    reviewers=[s for s in PLANNED_SLOTS if eligible(s,"reviewer",1,set())]
    for worker in workers:
        for reviewer in reviewers:
            if worker!=reviewer and authority[worker]["principal"]!=authority[reviewer]["principal"]:
                return result("planned","eligible_pair",worker,reviewer)
    return result("blocked","no_independent_reviewer")
