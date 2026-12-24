"""Opt-in atomic reducer for a TRUSTED local synthetic fixture only.

The exact READY bound service, existing ResolutionLedger, historical spent
claim and current original independent reviewer are prerequisites. The caller
must supply the COMPLETE current registered/intaken/accepted batch and the
pre-fold revision. Only a pristine UNKNOWN spent core with no legacy facts
can be folded. Never reinterpret a prior core fact, infer a missing receipt
or fabricate conflict X. All receipt/resolution/quarantine rows stay intact;
the recorded batch is a separate immutable historical audit, not permission.

Only Store._fact_in changes the synthetic task/facts. All writes, including
the batch row, are in one Store BEGIN IMMEDIATE. Even when the synthetic core
is RELEASED, the unchanged EvidenceGate blocks the same canonical resource
because the original intakes remain PENDING. No projected gate clearance,
claim, admission, dispatch, external identity/effect or provider is verified.
An exact replay may return the old committed batch only while all current
lineage/reviewer/facts/receipt membership still match; a late receipt or
registration denies replay and any second fold. Late conflicts remain in
the original ledger and gate for separate reconciliation.

Trusted callers of apply_in must own the same Store write transaction,
propagate all errors, and not return success until commit. Never expose this
primitive through an endpoint or use on a real ledger. Path+schema checks
cannot attest inode incarnation, rollback freshness or arbitrary SQL writers.
"""
import json
import sqlite3

from .evidence_resolution import ResolutionLedger, _digest, _names
from .security import _identifier, _integer
from .store import RelayError, Store


class ReconcileError(RelayError):
    """Stable local fixture blocker, no user values echoed."""


_TABLES = frozenset({"fixture_evidence_reconcile_meta",
                     "fixture_evidence_applied_batches"})
_SCHEMA = (
    """CREATE TABLE fixture_evidence_reconcile_meta (
       singleton INTEGER PRIMARY KEY CHECK(singleton=1),
       version INTEGER NOT NULL CHECK(version=1))""",
    "INSERT INTO fixture_evidence_reconcile_meta VALUES(1,1)",
    """CREATE TABLE fixture_evidence_applied_batches (
       task_id TEXT PRIMARY KEY NOT NULL REFERENCES tasks(task_id),
       resource_id TEXT NOT NULL REFERENCES fixture_resources(resource_id),
       lease_epoch INTEGER NOT NULL CHECK(lease_epoch>0),
       reviewer_subject TEXT NOT NULL,
       reviewer_epoch INTEGER NOT NULL CHECK(reviewer_epoch>0),
       before_revision INTEGER NOT NULL CHECK(before_revision>0),
       after_revision INTEGER NOT NULL CHECK(after_revision>before_revision),
       batch_json TEXT NOT NULL,
       batch_sha256 TEXT NOT NULL)""",
)
_COLUMNS = ("task_id","resource_id","lease_epoch","reviewer_subject",
            "reviewer_epoch","before_revision","after_revision","batch_json",
            "batch_sha256")


def _need(condition, reason="denied"):
    if not condition:
        raise ReconcileError(reason)


def _json(value):
    return json.dumps(value,ensure_ascii=True,sort_keys=True,separators=(",",":"),
                      allow_nan=False)


def _receipt(row, ids):
    return {"task_id":row[0],"resource_id":row[1],"lease_epoch":row[2],
            "reviewer_subject":row[3],"reviewer_epoch":row[4],
            "before_revision":row[5],"after_revision":row[6],
            "batch_sha256":row[8],"evidence_ids":list(ids),
            "synthetic_state":"RELEASED","synthetic_core_applied":True,
            "historical_batch":True,"spent":True,"intake_state":"PENDING",
            "effective_release":False,"admission":False,"dispatch":False,
            "execution_verified":False}


class FixtureReconciler:
    """One local synthetic Store with an opt-in, versioned batch ledger."""

    def __init__(self, store):
        _need(type(store) is Store,"genuine_store_required")
        self._store=store
        try:
            # Do not silently invent the prerequisite ledger on an old fixture.
            with store._tx() as db:
                ResolutionLedger._check_resolution_schema(db)
            self._ledger=ResolutionLedger(store)
            with store._tx() as db:
                self._ledger._check_in(db)
                if not (_names(db)&_TABLES):
                    for statement in _SCHEMA:
                        db.execute(statement)
                self._check_schema(db)
        except ReconcileError:
            raise
        except (RelayError,sqlite3.DatabaseError):
            raise ReconcileError("invalid_or_unreadable_fixture") from None

    @staticmethod
    def _check_schema(db):
        _need(_TABLES<=_names(db),"partial_batch_schema")
        rows=db.execute("SELECT * FROM main.fixture_evidence_reconcile_meta")
        _need(tuple(c[0] for c in rows.description)==("singleton","version"),
              "invalid_batch_schema")
        meta=rows.fetchall()
        _need(len(meta)==1 and all(type(x) is int for x in meta[0])
              and tuple(meta[0])==(1,1),"invalid_batch_schema")
        cols=db.execute("SELECT * FROM main.fixture_evidence_applied_batches LIMIT 0")
        _need(tuple(c[0] for c in cols.description)==_COLUMNS,"invalid_batch_schema")

    def apply(self, task_id, identity, *, expected_revision, evidence_ids):
        """Own BEGIN IMMEDIATE; return one historical receipt only after commit."""
        try:
            with self._store._tx() as db:
                return self.apply_in(db,task_id,identity,expected_revision=expected_revision,
                                     evidence_ids=evidence_ids)
        except ReconcileError:
            raise
        except (RelayError,sqlite3.DatabaseError):
            raise ReconcileError("invalid_or_unreadable_fixture") from None

    def apply_in(self, db, task_id, identity, *, expected_revision, evidence_ids):
        """Trusted existing write transaction only; errors require outer rollback."""
        try:
            self._ledger._check_in(db)  # real READY marker, valid canonical source
            self._check_schema(db)
            _need(_identifier(task_id) and _integer(expected_revision,1)
                  and type(evidence_ids) in (tuple,list)
                  and 2<=len(evidence_ids)<=4
                  and all(_identifier(eid) for eid in evidence_ids),
                  "invalid_batch")
            ids=sorted(evidence_ids)
            _need(len(set(ids))==len(ids),"duplicate_evidence_id")
            ctx,assignment,current,claim,records=self._ledger._task_in(db,task_id)
            self._ledger._authorize_reviewer(db,ctx,assignment,claim,identity)
            reviewed=self._ledger._existing(db,task_id,assignment,claim,records)
            conflicts=self._ledger._conflicts(task_id,current,records)
            quarantine=self._ledger._saved_quarantine(db,task_id,records,conflicts)
            _need(not conflicts and not quarantine,"quarantined_evidence")

            # A registration without intake is not proof; do not silently
            # disregard it. Any new/changed membership fences the old fold.
            registered=[r[0] for r in db.execute(
                "SELECT evidence_id FROM fixture_evidence_registry WHERE task_id=?",
                (task_id,))]
            _need(sorted(registered)==ids and sorted(records)==ids
                  and sorted(reviewed)==ids,"incomplete_current_batch")
            _need(all(reviewed[eid][6]=="accept" for eid in ids),
                  "rejected_evidence")

            # Bind every original receipt revision, not just the caller's CAS.
            # In this unchanged Store a pristine arm is revision 2*epoch+1.
            # Any intermediate core fact/unknown provenance is refused.
            lease=current["epoch"]
            _need(expected_revision==2*lease+1
                  and all(records[eid][1]["observed_revision"]==expected_revision
                          for eid in ids),"stale_or_unproven_revision")
            facts={}
            proof=[]
            for eid in ids:
                reg,receipt,lineage=records[eid]
                label=reg["fact"]
                _need(label in ("C","E","N","L") and label not in facts,
                      "invalid_or_duplicate_fact")
                facts[label]=reg["evidence_sha256"]
                proof.append({"evidence_id":eid,"fact":label,
                              "evidence_sha256":reg["evidence_sha256"],
                              "resolution":list(reviewed[eid])})
            labels=set(facts)
            _need(not {"C","N"}<=labels and
                  ({"C","E"}<=labels or {"N","L"}<=labels),
                  "insufficient_consistent_evidence")
            final_revision=expected_revision+len(facts)
            _need(_integer(final_revision,1),"revision_overflow")
            batch_json=_json(proof)
            binding=(task_id,ctx["resource_id"],lease,identity.subject,identity.epoch,
                     expected_revision,final_revision,batch_json)
            row=binding+(_digest(["fixture-reconcile-v1",list(binding),list(ctx)]),)
            prior=db.execute("SELECT * FROM main.fixture_evidence_applied_batches "
                             "WHERE task_id=?",(task_id,)).fetchall()
            view=self._store._view(db,task_id)
            if prior:
                _need(len(prior)==1 and tuple(prior[0])==row,
                      "immutable_or_mismatched_batch")
                self._check_after(view,lease,final_revision,facts)
                return _receipt(row,ids)

            _need(view["state"]=="UNKNOWN" and view["spent"] is True
                  and view["epoch"]==lease and view["revision"]==expected_revision
                  and current["revision"]==expected_revision and not view["facts"],
                  "legacy_or_stale_core")
            # No external calls, no partial commits. The core processes
            # synthetic assertions only; a complete valid pair must yield
            # RELEASED in the core. Original PENDING rows are never updated.
            for label,digest in sorted(facts.items()):
                self._store._fact_in(db,task_id,label,digest)
            self._check_after(self._store._view(db,task_id),lease,final_revision,facts)
            db.execute("INSERT INTO main.fixture_evidence_applied_batches "
                       "VALUES(?,?,?,?,?,?,?,?,?)",row)
            stored=db.execute("SELECT * FROM main.fixture_evidence_applied_batches "
                              "WHERE task_id=?",(task_id,)).fetchall()
            _need(len(stored)==1 and tuple(stored[0])==row,"batch_write_mismatch")
            # Recheck source lineage in the transaction before returning.
            # Under supported writers no other statement can alter this batch.
            self._ledger._check_in(db)
            c2,a2,t2,cl2,r2=self._ledger._task_in(db,task_id)
            self._ledger._authorize_reviewer(db,c2,a2,cl2,identity)
            _need(tuple(c2)==tuple(ctx) and a2==assignment and tuple(cl2)==tuple(claim)
                  and sorted(r2)==ids and
                  self._ledger._existing(db,task_id,a2,cl2,r2)==reviewed
                  and not self._ledger._conflicts(task_id,t2,r2),
                  "post_fold_lineage_mismatch")
            self._check_after(self._store._view(db,task_id),lease,final_revision,facts)
            return _receipt(row,ids)
        except ReconcileError:
            raise
        except (RelayError,sqlite3.DatabaseError):
            raise ReconcileError("invalid_or_unreadable_fixture") from None

    @staticmethod
    def _check_after(view,lease,revision,facts):
        _need(view["state"]=="RELEASED" and view["spent"] is True
              and view["held"] is False and view["epoch"]==lease
              and view["revision"]==revision and view["facts"]==facts,
              "unproven_core_projection")
