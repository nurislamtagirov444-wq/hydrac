"""Read-only, fail-closed pending evidence gate for the bound Relay fixture.

Call must_allow_resource_in(db, resource_id) immediately before EVERY new
claim and arm, on the same authoritative Store._tx(write=True) as that
transition, after the canonical IntentRegistry.binding_in/resource guard
and current service scope/authority checks. Do not copy resource_id from
a request or from an evidence context. Use the canonical task binding.
Propagate denial out of the transaction. This helper never opens a
connection, starts/commits a transaction, mutates task state, releases
evidence, grants permission, or invokes a provider. None means only
"this pending gate found no blocker"; it is not admission or dispatch.

A registered statement alone is not an intake. Every exact accepted
PENDING intake blocks its canonical resource, even after RELEASED or
observer revoke. It may be nonconflicting; all pending records require
reconciliation. A mismatch or orphan that prevents reliable attribution
blocks globally: isolation is not proved in that damaged fixture. Clean
unrelated canonical resources are not blocked by a well-bound pending
record. The existing per-resource occupancy guard remains necessary.

The module-level function can validate fixture format/schema and active
connection but cannot know an independently chosen file identity from
two arguments. Use EvidenceGate(store).must_allow_resource_in for a
specific Store path check as well. Neither verifies inode incarnation,
stale-copy freshness, external identity, authorization or real effects.
SQLite's Python API does not expose BEGIN IMMEDIATE vs ordinary BEGIN;
the trusted integration MUST own the existing write transaction. There
is no reconciliation, APPLIED state, or automatic release in this version.
Do not expose as an external MCP method or run on a live ledger.
"""
from pathlib import Path
import re
import sqlite3

from .security import _identifier, _integer
from .store import RelayError, Store


class EvidenceGateError(RelayError):
    """Stable fixture blocker; no untrusted data echoed in diagnostics."""


_SHA = re.compile(r"[a-f0-9]{64}", re.ASCII)
_FACTS = frozenset(("C", "E", "N", "L", "X"))
_SPENT = frozenset(("UNKNOWN", "RELEASED", "CONFLICT"))
_REQUIRED = frozenset({
    "control", "approvals", "tasks", "facts", "outbox",
    "service_grants", "service_assignments", "service_claims",
    "fixture_intent_meta", "fixture_resources", "fixture_resource_aliases",
    "fixture_intents", "fixture_task_bindings",
    "fixture_evidence_context", "fixture_evidence_registry", "fixture_evidence_intake",
})


def _need(condition, reason="inconsistent_evidence"):
    if not condition:
        raise EvidenceGateError(reason)


def _sha(value):
    return type(value) is str and _SHA.fullmatch(value) is not None


def _main_database(db):
    return next((row[2] for row in db.execute("PRAGMA database_list")
                 if row[1] == "main"), None)


def _check_fixture(db):
    _need(type(db) is sqlite3.Connection and db.in_transaction,
          "transaction_required")
    main = _main_database(db)
    _need(type(main) is str and bool(main), "fixture_file_required")
    _need(db.execute("PRAGMA query_only").fetchone()[0] == 0,
          "write_transaction_required")
    _need(db.execute("PRAGMA foreign_keys").fetchone()[0] == 1,
          "foreign_keys_required")
    try:
        Store._check_file(db)
    except RelayError:
        raise EvidenceGateError("unsupported_fixture") from None
    names = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    _need(_REQUIRED <= names, "incomplete_fixture")
    meta = db.execute("SELECT singleton,version FROM fixture_intent_meta").fetchall()
    _need(len(meta) == 1 and tuple(meta[0]) == (1, 1), "unsupported_fixture")
    return main


def _contexts(db):
    """Validate all contexts, including seed-only ones, against canonical data.

    No inner join may hide an unbound context. Iterate from the evidence-side
    table, then require exactly the complete canonical tuple per task.
    """
    contexts = {}
    for raw in db.execute("""SELECT project,queue,task_id,approval_id,approval_digest,
                              intent_id,resource_alias,resource_id
                              FROM fixture_evidence_context"""):
        row = tuple(raw)
        project, queue, task, approval, digest, intent, alias, resource = row
        _need(all(_identifier(x) for x in (project, queue, task, approval,
                                           intent, alias, resource))
              and _sha(digest) and task not in contexts)
        canonical = db.execute("""SELECT i.project,i.queue,b.task_id,b.approval_id,
                b.digest,b.intent_id,b.recipient,b.resource_id,s.observer
            FROM fixture_task_bindings b
            JOIN fixture_intents i ON i.intent_id=b.intent_id
            JOIN fixture_resource_aliases a ON a.subject=b.recipient
            JOIN fixture_resources u ON u.resource_id=b.resource_id
            JOIN approvals g ON g.task_id=b.task_id
            JOIN service_assignments s ON s.task=b.task_id
            WHERE b.task_id=? AND i.resource_id=b.resource_id
              AND a.resource_id=b.resource_id AND u.unit_capacity=1
              AND g.approval_id=b.approval_id AND g.recipient=b.recipient
              AND g.digest=b.digest
              AND s.project=i.project AND s.queue=i.queue
              AND s.approval_id=b.approval_id AND s.digest=b.digest
              AND s.worker=b.recipient""", (task,)).fetchall()
        _need(len(canonical) == 1)
        binding = tuple(canonical[0])
        _need(binding[:8] == row and _identifier(binding[8]))
        contexts[task] = (resource, binding[8])
    return contexts


def _registry(db, contexts):
    entries = {}
    # Start from every registry statement: do not skip orphans or stale
    # leases through a filtering join. Exact historical spent lineage only.
    for raw in db.execute("""SELECT evidence_id,task_id,lease_epoch,fact,
                          evidence_sha256,observer_subject,observer_epoch
                          FROM fixture_evidence_registry"""):
        eid, task, lease, fact, digest, observer, epoch = tuple(raw)
        _need(_identifier(eid) and eid not in entries and task in contexts
              and _integer(lease, 1) and type(fact) is str and fact in _FACTS
              and _sha(digest) and _identifier(observer) and _integer(epoch, 1))
        resource, assigned_observer = contexts[task]
        _need(observer == assigned_observer)
        t = db.execute("SELECT state,epoch,revision FROM tasks WHERE task_id=?",
                       (task,)).fetchone()
        claim = db.execute("""SELECT lease_epoch,observer_epoch
                              FROM service_claims WHERE task=?""", (task,)).fetchone()
        _need(t is not None and t[0] in _SPENT and t[1] == lease
              and _integer(t[2], 1) and claim is not None
              and tuple(claim) == (lease, epoch))
        # Deliberately do NOT require today's active observer grant: intake
        # records were authorized at insertion. A later revoke cannot erase
        # durable pending evidence. Intake itself still checks current auth.
        entries[eid] = (resource, observer, epoch, t[2])
    return entries


def _pending_resources(db, entries):
    pending, seen = set(), set()
    for raw in db.execute("""SELECT evidence_id,observed_revision,received_subject,
                           received_epoch,state,conflict_pending
                           FROM fixture_evidence_intake"""):
        eid, revision, subject, epoch, state, conflict = tuple(raw)
        _need(_identifier(eid) and eid not in seen and eid in entries)
        resource, observer, observer_epoch, task_revision = entries[eid]
        _need(_integer(revision, 1) and revision <= task_revision
              and _identifier(subject) and subject == observer
              and _integer(epoch, 1) and epoch == observer_epoch
              and state == "PENDING" and type(conflict) is int and conflict in (0, 1))
        seen.add(eid)
        pending.add(resource)
    return pending


def must_allow_resource_in(db, resource_id):
    """Pure check in caller-owned write transaction; raise or return None."""
    try:
        _check_fixture(db)
        _need(_identifier(resource_id), "invalid_resource")
        unit = db.execute("SELECT unit_capacity FROM fixture_resources WHERE resource_id=?",
                          (resource_id,)).fetchall()
        _need(len(unit) == 1 and tuple(unit[0]) == (1,), "unknown_resource")
        contexts = _contexts(db)
        entries = _registry(db, contexts)
        pending = _pending_resources(db, entries)
        _need(resource_id not in pending, "resource_pending_evidence")
    except sqlite3.DatabaseError:
        # A missing/damaged table or SQLite read failure never grants capacity.
        raise EvidenceGateError("unreadable_fixture") from None


class EvidenceGate:
    """Optional path-bound wrapper for trusted BoundFixtureService integration."""

    def __init__(self, store):
        _need(type(store) is Store, "genuine_store_required")
        self._uri = store._uri

    def must_allow_resource_in(self, db, resource_id):
        try:
            _need(type(db) is sqlite3.Connection and db.in_transaction,
                  "transaction_required")
            main = _main_database(db)
            _need(type(main) is str and bool(main)
                  and Path(main).absolute().as_uri() == self._uri, "wrong_store")
        except sqlite3.DatabaseError:
            raise EvidenceGateError("unreadable_fixture") from None
        return must_allow_resource_in(db, resource_id)
