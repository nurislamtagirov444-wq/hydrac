"""Immutable trusted synthetic review ledger; NOT an evidence reducer.

One existing local Store, exact canonical bound context, original spent
lease and authorized PENDING intake. An assigned independent fixture reviewer
may append accept/reject once for each evidence ID. Retain all original rows
and append quarantine references, never fabricated fact X. No task, fact,
intake, grant, reply, outbox, claim, gate or hold mutation is performed.
Proposal is design-only; even RELEASED is not permission or effective
release. Existing EvidenceGate continues to block ALL PENDING intake.

No external evidence/identity attestation, actual execution, endpoint or
provider. Trusted caller owns the same Store._tx(write=True) for resolve_in,
propagates exceptions for rollback, returns success only after commit.
"""
from dataclasses import astuple
import hashlib
import json
import sqlite3

from .evidence_registry import (
    EvidenceError, _validate_statement, _statement_tuple,
)
from .evidence_gate import (
    EvidenceGateError, _check_fixture, _contexts, _registry, _pending_resources,
    _main_database,
)
from .security import HostIdentity, SecurityError, authorize, _identifier, _integer
from .service import current_assignment, current_grant
from .store import Store, RelayError


class ResolutionError(RelayError):
    """Stable fixture error without echoing supplied data."""


_TABLES = frozenset({"fixture_evidence_resolution_meta",
                     "fixture_evidence_resolutions","fixture_evidence_quarantine"})
_SCHEMA = (
    """CREATE TABLE fixture_evidence_resolution_meta (
       singleton INTEGER PRIMARY KEY CHECK(singleton=1),
       version INTEGER NOT NULL CHECK(version=1))""",
    "INSERT INTO fixture_evidence_resolution_meta VALUES(1,1)",
    """CREATE TABLE fixture_evidence_resolutions (
       evidence_id TEXT PRIMARY KEY NOT NULL REFERENCES fixture_evidence_intake(evidence_id),
       task_id TEXT NOT NULL REFERENCES tasks(task_id),
       lease_epoch INTEGER NOT NULL CHECK(lease_epoch>0),
       observed_revision INTEGER NOT NULL CHECK(observed_revision>0),
       reviewer_subject TEXT NOT NULL,
       reviewer_epoch INTEGER NOT NULL CHECK(reviewer_epoch>0),
       decision TEXT NOT NULL CHECK(decision IN ('accept','reject')),
       lineage_sha256 TEXT NOT NULL)""",
    """CREATE TABLE fixture_evidence_quarantine (
       task_id TEXT NOT NULL REFERENCES tasks(task_id),
       lease_epoch INTEGER NOT NULL CHECK(lease_epoch>0),
       reason TEXT NOT NULL CHECK(reason IN ('explicit_x','contradictory_c_n',
            'duplicate_label_digest','intake_conflict_flag','prior_core_conflict')),
       evidence_a TEXT NOT NULL REFERENCES fixture_evidence_intake(evidence_id),
       evidence_b TEXT NOT NULL REFERENCES fixture_evidence_intake(evidence_id),
       PRIMARY KEY(task_id,lease_epoch,reason,evidence_a,evidence_b))""",
)


def _need(condition, reason="denied"):
    if not condition:
        raise ResolutionError(reason)


def _sha(value):
    return type(value) is str and len(value)==64 and all(c in "0123456789abcdef" for c in value)


def _digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=True,sort_keys=True,
                        separators=(",",":"),allow_nan=False).encode("ascii")).hexdigest()


def _names(db):
    return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _reply(row):
    # A stable historical resolution snapshot, not task state.
    return {"evidence_id":row[0],"task_id":row[1],"lease_epoch":row[2],
            "observed_revision":row[3],"reviewer_subject":row[4],
            "reviewer_epoch":row[5],"decision":row[6],"lineage_sha256":row[7],
            "intake_state":"PENDING","applied":False,"effective_release":False,
            "dispatch":False,"execution_verified":False}


class ResolutionLedger:
    def __init__(self, store):
        _need(type(store) is Store,"genuine_store_required")
        self._store=store
        try:
            with store._tx() as db:
                self._database=_main_database(db)
                self._check_source(db)
                seen=_names(db)&_TABLES
                if not seen:
                    for statement in _SCHEMA:
                        db.execute(statement)
                self._check_resolution_schema(db)
        except (sqlite3.DatabaseError,EvidenceGateError):
            raise ResolutionError("unreadable_fixture") from None

    def _check_source(self, db):
        _need(type(db) is sqlite3.Connection and db.in_transaction,
              "transaction_required")
        _need(bool(self._database) and _main_database(db)==self._database,"wrong_store")
        # Reuse gate's pure validators, NOT must_allow_resource_in: pending
        # records must remain held but are precisely what we are reviewing.
        _check_fixture(db)
        # A collection of standalone fixture tables is not a READY bound
        # service. Check the real marker on every current transaction before
        # any resolution schema or audit row can be created.
        _need("fixture_bound_service_meta" in _names(db),"bound_service_required")
        try:
            marker=db.execute("SELECT * FROM main.fixture_bound_service_meta")
            _need(tuple(col[0] for col in marker.description)==("singleton","version","phase"),
                  "invalid_bound_service_marker")
            rows=marker.fetchall()
        except sqlite3.DatabaseError:
            raise ResolutionError("invalid_bound_service_marker") from None
        _need(len(rows)==1 and type(rows[0][0]) is int and type(rows[0][1]) is int
              and tuple(rows[0])==(1,1,"READY"),"invalid_bound_service_marker")
        contexts=_contexts(db)
        entries=_registry(db,contexts)
        _pending_resources(db,entries)

    @staticmethod
    def _check_resolution_schema(db):
        _need(_TABLES<=_names(db),"partial_resolution_schema")
        rows=db.execute("SELECT singleton,version FROM fixture_evidence_resolution_meta").fetchall()
        _need(len(rows)==1 and tuple(rows[0])==(1,1),"unsupported_resolution_schema")

    def _check_in(self, db):
        self._check_source(db)
        self._check_resolution_schema(db)

    def _task_in(self, db, task):
        """Read exact task, context and all genuine intakes in one tx."""
        _need(_identifier(task))
        context=db.execute("SELECT * FROM fixture_evidence_context WHERE task_id=?",
                           (task,)).fetchone()
        assignment=current_assignment(db,task)
        current=db.execute("SELECT state,epoch,revision FROM tasks WHERE task_id=?",
                           (task,)).fetchone()
        claim=db.execute("""SELECT lease_epoch,worker_epoch,observer_epoch,
                                   reviewer_epoch,adapter_epoch
                             FROM service_claims WHERE task=?""",(task,)).fetchone()
        # The gate's canonical joins already checked scope, approval, worker,
        # resource and assigned observer, including all evidence-side rows.
        canonical=db.execute("""SELECT i.owner_subject,i.action_key,i.spec_sha256,
                                       b.intent_id,b.resource_id
                                FROM fixture_task_bindings b
                                JOIN fixture_intents i ON i.intent_id=b.intent_id
                                WHERE b.task_id=?""",(task,)).fetchone()
        _need(context is not None and assignment is not None and current is not None
              and claim is not None and canonical is not None)
        parties=(assignment.worker,assignment.observer,assignment.reviewer,assignment.adapter)
        _need(all(_identifier(x) for x in parties) and len(set(parties))==4
              and current["state"] in ("UNKNOWN","RELEASED","CONFLICT")
              and _integer(current["epoch"],1) and _integer(current["revision"],1)
              and all(_integer(x,1) for x in claim)
              and claim["lease_epoch"]==current["epoch"]
              and _identifier(canonical["owner_subject"])
              and _identifier(canonical["action_key"]) and _sha(canonical["spec_sha256"])
              and (canonical["intent_id"],canonical["resource_id"]) ==
                  (context["intent_id"],context["resource_id"]))
        records={}
        for reg in db.execute("SELECT * FROM fixture_evidence_registry WHERE task_id=?",
                              (task,)).fetchall():
            receipt=db.execute("SELECT * FROM fixture_evidence_intake WHERE evidence_id=?",
                               (reg["evidence_id"],)).fetchone()
            if receipt is None:
                continue  # registered alone is not an authorized intake
            _need(reg["lease_epoch"]==current["epoch"]
                  and reg["observer_subject"]==assignment.observer
                  and reg["observer_epoch"]==claim["observer_epoch"]
                  and receipt["received_subject"]==reg["observer_subject"]
                  and receipt["received_epoch"]==reg["observer_epoch"]
                  and receipt["state"]=="PENDING"
                  and _integer(receipt["observed_revision"],1)
                  # Revision 1=submit; each claim plus close (or final arm)
                  # adds at least two transitions. Reject pre-arm lineage.
                  and 2*reg["lease_epoch"]+1 <= receipt["observed_revision"] <= current["revision"])
            lineage=_digest([tuple(context),tuple(canonical),astuple(assignment),
                             tuple(claim),tuple(reg),tuple(receipt)])
            records[reg["evidence_id"]]=(reg,receipt,lineage)
        _need(bool(records),"no_authorized_intake")
        return context,assignment,current,claim,records

    @staticmethod
    def _authorize_reviewer(db, context, assignment, claim, identity):
        _need(type(identity) is HostIdentity and _identifier(identity.subject)
              and identity.subject==assignment.reviewer
              and _integer(identity.epoch,1) and identity.epoch==claim["reviewer_epoch"])
        grant=current_grant(db,identity.subject,context["project"],context["queue"])
        request={"v":1,"method":"report.verify","project":context["project"],
                 "queue":context["queue"],"task":context["task_id"],
                 "key":"resolution","version":0}
        try:
            authorize(request,identity=identity,grant=grant,assignment=assignment)
        except SecurityError:
            raise ResolutionError("denied") from None
        # Do NOT reauthorize today's observer: the durable intake records
        # original authorization. A later revoke cannot erase valid history.

    @staticmethod
    def _resolution_values(eid, task, claim, assignment, record, decision):
        reg,receipt,lineage=record
        return (eid,task,reg["lease_epoch"],receipt["observed_revision"],
                assignment.reviewer,claim["reviewer_epoch"],decision,lineage)

    def _existing(self, db, task, assignment, claim, records):
        existing={}
        # Check both directions: a corrupted task reference must not hide a
        # resolution belonging to an evidence ID of the current task.
        for raw in db.execute("SELECT * FROM fixture_evidence_resolutions").fetchall():
            eid=raw["evidence_id"]
            if raw["task_id"]!=task and eid not in records:
                continue
            _need(eid in records and raw["decision"] in ("accept","reject")
                  and type(raw["decision"]) is str,"corrupt_resolution")
            expected=self._resolution_values(eid,task,claim,assignment,records[eid],
                                              raw["decision"])
            _need(tuple(raw)==expected,"corrupt_resolution")
            existing[eid]=expected
        return existing

    @staticmethod
    def _conflicts(task, current, records):
        """References to genuine intake IDs only, including unreviewed ones.

        Never use legacy facts as accepted proof. A prior upstream conflict
        flag or core CONFLICT is conservative quarantine, not a fabricated X.
        """
        lease=current["epoch"]
        ids=sorted(records)
        rows=set()
        for i,eid in enumerate(ids):
            reg,receipt,_=records[eid]
            if reg["fact"]=="X":
                rows.add((task,lease,"explicit_x",eid,eid))
            if receipt["conflict_pending"]==1:
                rows.add((task,lease,"intake_conflict_flag",eid,eid))
            if current["state"]=="CONFLICT":
                rows.add((task,lease,"prior_core_conflict",eid,eid))
            for other in ids[i+1:]:
                previous=records[other][0]
                if {reg["fact"],previous["fact"]}=={"C","N"}:
                    rows.add((task,lease,"contradictory_c_n",eid,other))
                if reg["fact"]==previous["fact"] and reg["evidence_sha256"]!=previous["evidence_sha256"]:
                    rows.add((task,lease,"duplicate_label_digest",eid,other))
        return rows

    @staticmethod
    def _saved_quarantine(db, task, records, candidates):
        saved=set()
        for raw in db.execute("SELECT * FROM fixture_evidence_quarantine").fetchall():
            if raw["task_id"]!=task and raw["evidence_a"] not in records and raw["evidence_b"] not in records:
                continue
            row=tuple(raw)
            _need(row in candidates,"corrupt_quarantine")
            saved.add(row)
        return saved

    def resolve(self, statement, identity, *, observed_revision, decision):
        """Trusted fixture review: append exactly one record, return only after commit."""
        try:
            with self._store._tx() as db:
                return self.resolve_in(db,statement,identity,
                    observed_revision=observed_revision,decision=decision)
        except sqlite3.DatabaseError:
            raise ResolutionError("unreadable_fixture") from None

    def resolve_in(self, db, statement, identity, *, observed_revision, decision):
        """Existing write tx only. All errors must escape for outer rollback."""
        try:
            self._check_in(db)
            _validate_statement(statement)
            _need(_integer(observed_revision,1) and type(decision) is str
                  and decision in ("accept","reject"))
            task=statement.context.task_id
            context,assignment,current,claim,records=self._task_in(db,task)
            self._authorize_reviewer(db,context,assignment,claim,identity)
            eid=statement.evidence_id
            _need(eid in records and tuple(context)==astuple(statement.context))
            reg,receipt,_=records[eid]
            _need(tuple(reg)==_statement_tuple(statement)
                  and receipt["observed_revision"]==observed_revision)
            existing=self._existing(db,task,assignment,claim,records)
            candidates=self._conflicts(task,current,records)
            saved=self._saved_quarantine(db,task,records,candidates)
            values=self._resolution_values(eid,task,claim,assignment,records[eid],decision)
            if eid in existing:
                _need(existing[eid]==values,"immutable_resolution")
                return _reply(existing[eid])
            db.execute("INSERT INTO fixture_evidence_resolutions VALUES(?,?,?,?,?,?,?,?)",values)
            for row in sorted(candidates-saved):
                db.execute("INSERT INTO fixture_evidence_quarantine VALUES(?,?,?,?,?)",row)
            return _reply(values)
        except (EvidenceError,EvidenceGateError,sqlite3.DatabaseError):
            raise ResolutionError("invalid_or_unreadable_fixture") from None

    def proposal(self, task_id, identity):
        """Read-only design projection; NEVER clears evidence or capacity."""
        try:
            with self._store._tx(write=False) as db:
                return self.proposal_in(db,task_id,identity)
        except sqlite3.DatabaseError:
            raise ResolutionError("unreadable_fixture") from None

    def proposal_in(self, db, task_id, identity):
        try:
            self._check_in(db)
            context,assignment,current,claim,records=self._task_in(db,task_id)
            self._authorize_reviewer(db,context,assignment,claim,identity)
            existing=self._existing(db,task_id,assignment,claim,records)
            candidates=self._conflicts(task_id,current,records)
            saved=self._saved_quarantine(db,task_id,records,candidates)
            accepted=sorted(eid for eid,row in existing.items() if row[6]=="accept")
            rejected=sorted(eid for eid,row in existing.items() if row[6]=="reject")
            unresolved=sorted(set(records)-set(existing))
            labels={records[eid][0]["fact"] for eid in accepted}
            if candidates:
                proposed="CONFLICT"
            elif unresolved or rejected:
                proposed="UNKNOWN"
            elif {"C","E"} <= labels or {"N","L"} <= labels:
                proposed="RELEASED"
            else:
                proposed="UNKNOWN"

            def rendered(rows):
                return [dict(task_id=r[0],lease_epoch=r[1],reason=r[2],
                             evidence_a=r[3],evidence_b=r[4]) for r in sorted(rows)]
            return {"task_id":task_id,"lease_epoch":current["epoch"],
                    "proposed_state":proposed,"accepted_evidence_ids":accepted,
                    "rejected_evidence_ids":rejected,"unresolved_evidence_ids":unresolved,
                    "quarantine":rendered(saved),
                    "unrecorded_conflicts":rendered(candidates-saved),
                    "design_only":True,"applied":False,"effective_release":False,
                    "dispatch":False,"execution_verified":False}
        except (EvidenceGateError,sqlite3.DatabaseError):
            raise ResolutionError("invalid_or_unreadable_fixture") from None
