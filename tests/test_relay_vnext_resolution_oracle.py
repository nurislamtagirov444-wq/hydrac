"""Independent finite oracle for the design-only review ledger.

Pinned source: 0ab73b962bfff85a34e3346fa3f5462e74acf8a9
(evidence_resolution.py blob 2bb0d692aa950f24cd129cddcbd562d5487c734e).
All 32 label sets, forward and reverse order for every multi-label set:
58 distinct histories including the empty history, 155 nonempty prefixes
checked both before and after acceptance. Each history has its own freshly
provisioned synthetic SQLite fixture; no copying, provider, or dispatch.
The result is a proposal, never an effective reducer or authorization.
"""
from contextlib import closing
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from ssfx.relay_vnext.bound_service import BoundFixtureService
from ssfx.relay_vnext.evidence_gate import EvidenceGate, EvidenceGateError
from ssfx.relay_vnext.evidence_registry import (
    EvidenceContext, EvidenceRegistry, EvidenceStatement,
)
from ssfx.relay_vnext.evidence_resolution import ResolutionError, ResolutionLedger
from ssfx.relay_vnext.security import Assignment, Grant, HostIdentity
from ssfx.relay_vnext.store import Store


LABELS = "CENLX"

# Independent literal truth table, bit order C,E,N,L,X; do not calculate
# expected state using the production reducer, conflict detector or result.
TRUTH = {
    "UNKNOWN": (
        "00000", "00010", "00100", "01000", "01010", "01100", "10000", "10010",
    ),
    "RELEASED": ("00110", "01110", "11000", "11010"),
    "CONFLICT": (
        "00001", "00011", "00101", "00111", "01001", "01011", "01101", "01111",
        "10001", "10011", "10100", "10101", "10110", "10111", "11001", "11011",
        "11100", "11101", "11110", "11111",
    ),
}
EXPECTED = {bits: state for state, group in TRUTH.items() for bits in group}
BOUND_ROWS = (
    "control", "approvals", "tasks", "facts", "outbox", "service_grants",
    "service_assignments", "service_claims", "service_replies",
    "fixture_intents", "fixture_task_bindings", "fixture_resource_aliases",
    "fixture_resources", "fixture_evidence_context",
)
EVIDENCE_ROWS = ("fixture_evidence_registry", "fixture_evidence_intake")


def bits_for(labels):
    return "".join("1" if label in labels else "0" for label in LABELS)


class Fixture:
    """Trusted, wholly fictional bound approval with original spent lease."""

    def __init__(self, path):
        self.path = path
        self.store = Store(path)
        self.service = BoundFixtureService(self.store)
        self.service.register_resource("resource")
        self.service.register_alias("worker", "resource")
        for role, subject in (("coordinator", "coordinator"), ("worker", "worker"),
                              ("observer", "observer"), ("reviewer", "reviewer"),
                              ("adapter", "adapter")):
            self.service.configure_grant(Grant(subject, "project", "queue", role, 1))
        self.service.register_intent(
            intent_id="intent", owner_subject="owner", action_key="action",
            project="project", queue="queue", resource_id="resource", spec_sha256="b" * 64)
        self.assignment = Assignment(
            "project", "queue", "task", "worker", "observer", "reviewer", "adapter")
        self.service.seed_fixture(
            self.assignment, "approval", "a" * 64, intent_id="intent",
            owner_subject="owner", action_key="action", spec_sha256="b" * 64)
        queued = self.invoke("submit", "coordinator", 0, {
            "approval_id": "approval", "task_id": "task",
            "recipient": "worker", "digest": "a" * 64,
        })
        claim = self.invoke("claim", "worker", queued["revision"], {})
        self.arm = self.invoke("report.arm", "adapter", claim["revision"],
                               {"epoch": claim["epoch"]}, channel="internal")
        self.registry = EvidenceRegistry(self.store)
        self.context = EvidenceContext(
            "project", "queue", "task", "approval", "a" * 64,
            "intent", "worker", "resource")
        self.registry.bind_fixture(self.context)
        self.gate = EvidenceGate(self.store)
        self.ledger = ResolutionLedger(self.store)
        self.reviewer = HostIdentity("reviewer", 1, "member")
        self.observer = HostIdentity("observer", 1, "internal")
        self.service = BoundFixtureService(self.store, resource_gate=self.gate.must_allow_resource_in)

    def invoke(self, method, subject, version, data, channel="member"):
        req = {"v": 1, "method": method, "project": "project", "queue": "queue",
               "key": method, "version": version}
        if method != "submit":
            req["task"] = "task"
        return self.service.handle(json.dumps(req).encode("ascii"), data,
                                   HostIdentity(subject, 1, channel))

    def intake(self, letter):
        statement = EvidenceStatement(
            "ev-" + letter, self.context, self.arm["epoch"], letter,
            sha256(("fixture-evidence-" + letter).encode("ascii")).hexdigest(),
            "observer", 1)
        self.registry.seed_fixture(statement)
        receipt = self.registry.intake(statement, self.observer)
        return statement, receipt

    def resolve(self, statement, receipt, decision="accept"):
        return self.ledger.resolve(statement, self.reviewer,
                                   observed_revision=receipt["observed_revision"], decision=decision)

    def proposal(self):
        return self.ledger.proposal("task", self.reviewer)

    def rows(self, names):
        with closing(sqlite3.connect(self.path)) as db:
            return {name: sorted(db.execute("SELECT * FROM " + name).fetchall(), key=repr)
                    for name in names}


class ResolutionOracleTests(unittest.TestCase):
    def assert_proposal(self, fixture, expected_state, accepted, unresolved, rejected=()):
        proposal = fixture.proposal()
        self.assertEqual(proposal["proposed_state"], expected_state)
        self.assertEqual(proposal["accepted_evidence_ids"], sorted(accepted))
        self.assertEqual(proposal["unresolved_evidence_ids"], sorted(unresolved))
        self.assertEqual(proposal["rejected_evidence_ids"], sorted(rejected))
        self.assertIs(proposal["design_only"], True)
        for key in ("applied", "effective_release", "dispatch", "execution_verified"):
            self.assertIs(proposal[key], False)
        if expected_state == "CONFLICT":
            self.assertTrue(proposal["quarantine"] or proposal["unrecorded_conflicts"])
        else:
            self.assertEqual(proposal["quarantine"], [])
            self.assertEqual(proposal["unrecorded_conflicts"], [])
        return proposal

    def assert_holds(self, fixture, frozen_rows, evidence_rows):
        self.assertEqual(fixture.rows(BOUND_ROWS), frozen_rows)
        self.assertEqual(fixture.rows(EVIDENCE_ROWS), evidence_rows)
        actual = fixture.store.snapshot("task")
        self.assertEqual(actual, fixture.arm)
        self.assertEqual((actual["state"], actual["held"], actual["spent"], actual["facts"]),
                         ("UNKNOWN", True, True, {}))
        # The pending gate itself still denies, independently of the core hold.
        with self.assertRaises(EvidenceGateError) as caught:
            with fixture.store._tx() as db:
                fixture.gate.must_allow_resource_in(db, "resource")
        self.assertEqual(str(caught.exception), "resource_pending_evidence")
        self.assertTrue(all(row[4] == "PENDING" for row in
                            evidence_rows["fixture_evidence_intake"]))

    def assert_resolution_snapshot(self, resolved, receipt, decision):
        self.assertEqual(resolved["evidence_id"], receipt["evidence_id"])
        self.assertEqual(resolved["observed_revision"], receipt["observed_revision"])
        self.assertEqual(resolved["intake_state"], "PENDING")
        self.assertEqual(resolved["decision"], decision)
        for key in ("applied", "effective_release", "dispatch", "execution_verified"):
            self.assertIs(resolved[key], False)

    def test_literal_truth_table_all_sets_both_directions_and_each_prefix(self):
        keys = {"".join(row) for row in product("01", repeat=5)}
        self.assertEqual(set(EXPECTED), keys)
        self.assertEqual(sum(map(len, TRUTH.values())), 32)
        self.assertEqual({state: len(group) for state, group in TRUTH.items()},
                         {"UNKNOWN": 8, "RELEASED": 4, "CONFLICT": 20})
        histories = prefixes = 0
        for bits in sorted(keys):
            forward = "".join(letter for letter, flag in zip(LABELS, bits) if flag == "1")
            orders = (forward, forward[::-1]) if len(forward) > 1 else (forward,)
            for order in orders:
                with self.subTest(order=order), TemporaryDirectory() as tmp:
                    histories += 1
                    fixture = Fixture(Path(tmp) / "fixture.sqlite")
                    baseline = fixture.rows(BOUND_ROWS)
                    if not order:
                        # Empty history has no authorized intake at all.
                        with self.assertRaises(ResolutionError):
                            fixture.proposal()
                        self.assertEqual(fixture.rows(BOUND_ROWS), baseline)
                        continue
                    accepted = []
                    for index, letter in enumerate(order):
                        prefixes += 1
                        statement, receipt = fixture.intake(letter)
                        eid = receipt["evidence_id"]
                        self.assertEqual(receipt["state"], "PENDING")
                        evidence_before = fixture.rows(EVIDENCE_ROWS)
                        expected = EXPECTED[bits_for(order[:index + 1])]
                        # Unresolved evidence cannot yield RELEASED. A genuine
                        # conflict is still conservative, before reviewer acceptance.
                        prior = "CONFLICT" if expected == "CONFLICT" else "UNKNOWN"
                        self.assert_proposal(fixture, prior, accepted, [eid])
                        self.assert_holds(fixture, baseline, evidence_before)
                        resolved = fixture.resolve(statement, receipt)
                        self.assert_resolution_snapshot(resolved, receipt, "accept")
                        accepted.append(eid)
                        p = self.assert_proposal(fixture, expected, accepted, [])
                        self.assertEqual(p["unrecorded_conflicts"], [])
                        self.assert_holds(fixture, baseline, evidence_before)
        self.assertEqual((histories, prefixes), (58, 155))

    def test_rejected_nonconflicting_evidence_does_not_release_projection(self):
        with TemporaryDirectory() as tmp:
            f = Fixture(Path(tmp) / "fixture.sqlite")
            baseline = f.rows(BOUND_ROWS)
            c, r_c = f.intake("C")
            self.assert_resolution_snapshot(f.resolve(c, r_c), r_c, "accept")
            e, r_e = f.intake("E")
            evidence_before = f.rows(EVIDENCE_ROWS)
            self.assert_proposal(f, "UNKNOWN", ["ev-C"], ["ev-E"])
            self.assert_resolution_snapshot(f.resolve(e, r_e, "reject"), r_e, "reject")
            self.assert_proposal(f, "UNKNOWN", ["ev-C"], [], ["ev-E"])
            self.assert_holds(f, baseline, evidence_before)

    def test_late_rejected_contradiction_keeps_conflict_after_released_proposal(self):
        with TemporaryDirectory() as tmp:
            f = Fixture(Path(tmp) / "fixture.sqlite")
            baseline = f.rows(BOUND_ROWS)
            for letter in "CE":
                statement, receipt = f.intake(letter)
                self.assert_resolution_snapshot(f.resolve(statement, receipt), receipt, "accept")
            self.assert_proposal(f, "RELEASED", ["ev-C", "ev-E"], [])
            self.assert_holds(f, baseline, f.rows(EVIDENCE_ROWS))
            n, r_n = f.intake("N")
            evidence_before = f.rows(EVIDENCE_ROWS)
            self.assert_proposal(f, "CONFLICT", ["ev-C", "ev-E"], ["ev-N"])
            resolution = f.resolve(n, r_n, "reject")
            self.assert_resolution_snapshot(resolution, r_n, "reject")
            p = self.assert_proposal(f, "CONFLICT", ["ev-C", "ev-E"], [], ["ev-N"])
            self.assertTrue(any(row["reason"] == "contradictory_c_n" for row in p["quarantine"]))
            self.assertEqual(p["unrecorded_conflicts"], [])
            ledger_before = f.rows(("fixture_evidence_resolutions", "fixture_evidence_quarantine"))
            self.assertEqual(f.resolve(n, r_n, "reject"), resolution)
            self.assertEqual(f.rows(("fixture_evidence_resolutions", "fixture_evidence_quarantine")),
                             ledger_before)
            self.assert_holds(f, baseline, evidence_before)
