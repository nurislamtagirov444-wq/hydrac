"""Explicit opt-in applied-evidence gate for trusted LOCAL synthetic fixtures.

A pure, additional resource check. Call immediately before each NEW claim
and arm in the same genuine Store BEGIN IMMEDIATE, after the BoundFixtureService
canonical binding, current authority and independent occupancy guard. None
only means this evidence check found no blocker. Do not use the callable
alone to grant admission. CLAIMED is handled by the occupancy guard; this
gate considers EVERY spent task, including legacy RELEASED without evidence.
The old EvidenceGate remains unchanged and conservative.

No schema creation, updates, caller-provided identity, provider, actual
resource effect, routing, dispatch, proof of remote consent or API. A
historically accepted reviewer/observer remains part of immutable lineage
after their current grant is revoked/rotated; current admission still needs
the new task's valid service authority. Exact original spent lease, current
complete receipt/registration/review membership, exact batch serialization,
core facts and final revision are rechecked every time, not cached.
An attributed unresolved/conflicting/legacy or stale batch blocks its resource.
Ambiguous canonical mappings, orphan/misbound records and invalid shared
source structures fail closed for the whole fixture; never ignore them via a
filtering inner join. Separate clean resources can pass despite validly
attributed holds on another unit. Do not expose this as a remote endpoint.

SQLite does not attest BEGIN IMMEDIATE vs BEGIN or inode incarnation. Only
the trusted existing Store transaction caller is supported. No arbitrary
writers, rewinds, copied databases, attached DBs or temporary shadow tables.
"""
from dataclasses import astuple
from pathlib import Path
import sqlite3

from .evidence_gate import (
    EvidenceGateError, _check_fixture, _contexts, _registry, _pending_resources,
)
from .evidence_reconcile_fixture import FixtureReconciler, _json
from .evidence_resolution import ResolutionLedger, _digest, _sha
from .security import Assignment, _identifier, _integer
from .store import RelayError, Store, _SPENT


class AppliedEvidenceGateError(EvidenceGateError):
    """Stable fixture blocker; never echoes untrusted fields."""


def _need(condition, reason="inconsistent_fixture"):
    if not condition:
        raise AppliedEvidenceGateError(reason)


def _rows(db, table, columns):
    # Fixed internal table/column literals only, never request strings.
    cursor=db.execute("SELECT * FROM main."+table)
    _need(tuple(c[0] for c in cursor.description)==tuple(columns.split()),
          "invalid_fixture_schema")
    return cursor.fetchall()


def _index(rows, key):
    result={}
    for row in rows:
        k=row[key]
        _need(_identifier(k) and k not in result,"ambiguous_fixture_key")
        result[k]=row
    return result


def _distinct(rows, keys):
    found=set()
    for row in rows:
        key=tuple(row[k] for k in keys)
        _need(key not in found,"ambiguous_fixture_binding")
        found.add(key)


def _source(db):
    """Validate schema, globally attribute every task and evidence-side row."""
    marker=_rows(db,"fixture_bound_service_meta","singleton version phase")
    _need(len(marker)==1 and type(marker[0][0]) is int and type(marker[0][1]) is int
          and tuple(marker[0])==(1,1,"READY"),"bound_service_not_ready")
    ResolutionLedger._check_resolution_schema(db)
    FixtureReconciler._check_schema(db)
    _need(not db.execute("PRAGMA main.foreign_key_check").fetchone(),
          "orphan_fixture_record")

    resources=_index(_rows(db,"fixture_resources","resource_id unit_capacity"),"resource_id")
    for row in resources.values():
        _need(type(row["unit_capacity"]) is int and row["unit_capacity"]==1)
    aliases=_index(_rows(db,"fixture_resource_aliases","subject resource_id"),"subject")
    _need(all(a["resource_id"] in resources for a in aliases.values()))
    intents=_index(_rows(db,"fixture_intents",
        "intent_id owner_subject action_key project queue resource_id spec_sha256"),"intent_id")
    _distinct(intents.values(),("owner_subject","action_key"))
    for i in intents.values():
        _need(all(_identifier(i[k]) for k in ("owner_subject","action_key","project","queue"))
              and i["resource_id"] in resources and _sha(i["spec_sha256"]))

    approvals=_index(_rows(db,"approvals","approval_id task_id recipient digest"),"task_id")
    bindings=_index(_rows(db,"fixture_task_bindings",
        "task_id intent_id approval_id recipient digest resource_id"),"task_id")
    assigned=_index(_rows(db,"service_assignments",
        "task project queue worker observer reviewer adapter approval_id digest"),"task")
    _need(approvals.keys()==bindings.keys()==assigned.keys(),"unbound_fixture_approval")
    for k in ("approval_id","digest"):
        _distinct(approvals.values(),(k,))
    _distinct(bindings.values(),("intent_id",))
    # Start at every approval, not just evidence contexts or occupied rows.
    # Prove resource attribution even for an old RELEASED task with no receipts.
    for task,b in bindings.items():
        a=approvals[task]
        i=intents.get(b["intent_id"])
        s=assigned[task]
        alias=aliases.get(b["recipient"])
        _need(i is not None and alias is not None
              and b["resource_id"] in resources
              and b["resource_id"]==alias["resource_id"]==i["resource_id"]
              and _identifier(b["approval_id"]) and _sha(b["digest"])
              and tuple(a)==(b["approval_id"],task,b["recipient"],b["digest"])
              and (s["project"],s["queue"],s["worker"],s["approval_id"],s["digest"])==
                  (i["project"],i["queue"],b["recipient"],b["approval_id"],b["digest"]),
              "ambiguous_canonical_resource")
        parties=tuple(s[k] for k in ("worker","observer","reviewer","adapter"))
        _need(all(_identifier(p) for p in parties) and len(set(parties))==4)

    tasks=_index(_rows(db,"tasks","task_id state epoch revision"),"task_id")
    claims=_index(_rows(db,"service_claims",
        "task lease_epoch worker_epoch observer_epoch reviewer_epoch adapter_epoch"),"task")
    for task,t in tasks.items():
        _need(task in bindings and t["state"] in ("QUEUED","CLAIMED",*_SPENT)
              and _integer(t["epoch"],0) and _integer(t["revision"],1))
        if t["state"]!="QUEUED":
            _need(t["epoch"]>0 and task in claims,"missing_claim_lineage")
    for task,claim in claims.items():
        _need(task in tasks and all(_integer(v,1) for v in tuple(claim)[1:])
              and claim["lease_epoch"]==tasks[task]["epoch"],"invalid_claim_lineage")

    facts={task:{} for task in tasks}
    for task,label,digest in _rows(db,"facts","task_id fact evidence_sha256"):
        _need(task in tasks and tasks[task]["state"] in _SPENT
              and label in ("C","E","N","L","X") and _sha(digest)
              and label not in facts[task],"invalid_core_fact")
        facts[task][label]=digest

    # Use the existing pure global evidence validators to ensure reliable
    # attribution and original observer binding. They do not reauthorize
    # current grants or mutate PENDING receipts.
    canonical_contexts=_contexts(db)
    entries=_registry(db,canonical_contexts)
    _pending_resources(db,entries)
    contexts=_index(_rows(db,"fixture_evidence_context",
        "project queue task_id approval_id approval_digest intent_id resource_alias resource_id"),"task_id")
    regs=_index(_rows(db,"fixture_evidence_registry",
        "evidence_id task_id lease_epoch fact evidence_sha256 observer_subject observer_epoch"),"evidence_id")
    receipts=_index(_rows(db,"fixture_evidence_intake",
        "evidence_id observed_revision received_subject received_epoch state conflict_pending"),"evidence_id")
    reviews=_index(_rows(db,"fixture_evidence_resolutions",
        "evidence_id task_id lease_epoch observed_revision reviewer_subject reviewer_epoch decision lineage_sha256"),"evidence_id")
    _need(regs.keys()==entries.keys() and contexts.keys()==canonical_contexts.keys())
    by_task={task:[] for task in tasks}
    for eid,reg in regs.items():
        task=reg["task_id"]
        _need(task in tasks and task in contexts and tasks[task]["state"] in _SPENT
              and entries[eid][0]==bindings[task]["resource_id"],"misbound_registry")
        by_task[task].append(eid)
    for eid,row in reviews.items():
        _need(eid in regs and eid in receipts and row["task_id"]==regs[eid]["task_id"],
              "orphan_or_misbound_resolution")

    quarantine=set()
    seen=set()
    for raw in _rows(db,"fixture_evidence_quarantine",
                     "task_id lease_epoch reason evidence_a evidence_b"):
        task,lease,reason,e1,e2=tuple(raw)
        _need(task in tasks and e1 in regs and e1 in receipts and e2 in regs and e2 in receipts
              and regs[e1]["task_id"]==task==regs[e2]["task_id"]
              and tuple(raw) not in seen,"orphan_or_misbound_quarantine")
        seen.add(tuple(raw))
        quarantine.add(task)

    batches=_index(_rows(db,"fixture_evidence_applied_batches",
        "task_id resource_id lease_epoch reviewer_subject reviewer_epoch before_revision after_revision batch_json batch_sha256"),"task_id")
    for task,batch in batches.items():
        _need(task in tasks and tasks[task]["state"] in _SPENT
              and batch["resource_id"]==bindings[task]["resource_id"],
              "orphan_or_misbound_batch")

    return (resources,bindings,intents,assigned,tasks,claims,facts,contexts,regs,
            receipts,reviews,by_task,quarantine,batches)


def _check_spent(task,data):
    (_,bindings,intents,assigned,tasks,claims,facts,contexts,regs,
     receipts,reviews,by_task,quarantine,batches)=data
    t=tasks[task]
    _need(t["state"]=="RELEASED","resource_spent_unknown_or_conflict")
    _need(task not in quarantine,"resource_quarantined")
    _need(task in batches and task in contexts,"unproven_legacy_release")
    b=bindings[task]
    i=intents[b["intent_id"]]
    s=assigned[task]
    assignment=Assignment(s["project"],s["queue"],task,s["worker"],s["observer"],
                          s["reviewer"],s["adapter"])
    ctx=contexts[task]
    claim=tuple(claims[task])[1:]  # exact five original lease/participant epochs
    lease=t["epoch"]
    _need(claim[0]==lease and tuple(ctx)==(i["project"],i["queue"],task,b["approval_id"],
              b["digest"],b["intent_id"],b["recipient"],b["resource_id"]))
    ids=sorted(by_task[task])
    _need(2<=len(ids)<=4 and all(eid in receipts and eid in reviews for eid in ids),
          "incomplete_current_evidence")
    before=2*lease+1
    after=before+len(ids)
    _need(_integer(before,1) and _integer(after,1) and t["revision"]==after,
          "stale_core_revision")

    # Reconstruct the exact version-1 resolution lineage and applied-batch
    # bytes independently from current original source rows. Do not trust a
    # batch's self-reported digest, JSON, fact label or historical grant epoch.
    canonical=(i["owner_subject"],i["action_key"],i["spec_sha256"],
               b["intent_id"],b["resource_id"])
    valid_facts={}
    proof=[]
    for eid in ids:
        reg=regs[eid]
        receipt=receipts[eid]
        reviewed=reviews[eid]
        fact=reg["fact"]
        _need(fact in ("C","E","N","L") and fact not in valid_facts
              and reg["lease_epoch"]==lease and reg["observer_subject"]==assignment.observer
              and reg["observer_epoch"]==claim[2] and receipt["received_subject"]==assignment.observer
              and receipt["received_epoch"]==claim[2]
              and receipt["state"]=="PENDING" and receipt["observed_revision"]==before
              and type(receipt["conflict_pending"]) is int and receipt["conflict_pending"]==0,
              "unproven_or_conflicting_evidence")
        lineage=_digest([tuple(ctx),canonical,astuple(assignment),claim,tuple(reg),tuple(receipt)])
        expected=(eid,task,lease,before,assignment.reviewer,claim[3],"accept",lineage)
        _need(tuple(reviewed)==expected,"unproven_or_rejected_resolution")
        valid_facts[fact]=reg["evidence_sha256"]
        proof.append({"evidence_id":eid,"fact":fact,"evidence_sha256":reg["evidence_sha256"],
                      "resolution":list(expected)})
    labels=set(valid_facts)
    _need(not {"C","N"}<=labels and ({"C","E"}<=labels or {"N","L"}<=labels),
          "insufficient_consistent_evidence")
    _need(valid_facts==facts[task],"unproven_core_facts")
    batch=(task,b["resource_id"],lease,assignment.reviewer,claim[3],before,after,_json(proof))
    expected_batch=batch+(_digest(["fixture-reconcile-v1",list(batch),list(ctx)]),)
    _need(tuple(batches[task])==expected_batch,"unproven_applied_batch")
    # Current grants intentionally not queried. Original accepted review is
    # historical; today's admission belongs to the separate service guard.


class AppliedEvidenceGate:
    """No connection or provisioning at construction. Bound to one Store path."""

    def __init__(self,store):
        _need(type(store) is Store,"genuine_store_required")
        self._uri=store._uri

    def must_allow_resource_in(self,db,resource_id):
        """Read only, inside caller-owned genuine Store write transaction."""
        try:
            main=_check_fixture(db)
            _need(Path(main).absolute().as_uri()==self._uri and db.row_factory is sqlite3.Row,
                  "wrong_store")
            _need(all(row[1] in ("main","temp") for row in db.execute("PRAGMA database_list"))
                  and not db.execute("SELECT 1 FROM sqlite_temp_master LIMIT 1").fetchone(),
                  "unsupported_shadow_schema")
            _need(_identifier(resource_id),"invalid_resource")
            data=_source(db)
            resources,bindings,_,_,tasks,*_=data
            _need(resource_id in resources,"unknown_resource")
            for task,t in tasks.items():
                if t["state"] in _SPENT and bindings[task]["resource_id"]==resource_id:
                    _check_spent(task,data)
            return None
        except AppliedEvidenceGateError:
            raise
        except (RelayError,sqlite3.DatabaseError,TypeError,ValueError,KeyError,IndexError):
            raise AppliedEvidenceGateError("invalid_or_unreadable_fixture") from None
