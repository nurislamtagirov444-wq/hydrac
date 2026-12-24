"""RELAY06 joint fixture acceptance: real bound service + real evidence gate.

The single local synthetic Store is authoritative for these tests. No provider,
remote account, real consent, artifact attestation or external action is tested.
No task state is seeded by direct SQL; the only SQL writes below are deliberate
failure-injection triggers against the disposable fixture reply table.
"""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from ssfx.relay_vnext.evidence_registry import (
    EvidenceContext, EvidenceError, EvidenceRegistry, EvidenceStatement,
)
from ssfx.relay_vnext.security import Assignment, Grant, HostIdentity, SecurityError
from ssfx.relay_vnext.store import Store

MISSING = None
try:
    from ssfx.relay_vnext.bound_service import BoundFixtureService
    from ssfx.relay_vnext.evidence_gate import EvidenceGate, EvidenceGateError
except ModuleNotFoundError as e:
    if e.name not in {"ssfx.relay_vnext.bound_service", "ssfx.relay_vnext.evidence_gate"}:
        raise
    MISSING = e.name


def h(text):
    return sha256(text.encode("ascii")).hexdigest()


def spec(n):
    return h(f"joint-spec-{n}")


def action_digest(n):
    return h(f"joint-action-{n}")


def resource(n):
    return "unit-other" if n == 3 else "unit-shared"


class BoundEvidenceIntegration(unittest.TestCase):
    def setUp(self):
        if MISSING is not None:
            self.fail(f"joint fixture prerequisite missing: {MISSING}")
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "joint.sqlite"
        self.store = Store(self.path)
        self.s = BoundFixtureService(self.store)
        self.s.register_resource("unit-shared")
        self.s.register_resource("unit-other")
        # Distinct worker aliases and distinct queues. Tasks 1/2/4 all
        # reserve the same canonical synthetic resource, while 3 is isolated.
        for n in (1, 2, 3, 4):
            q = f"q{n}"
            self.s.register_alias(f"w{n}", resource(n))
            for subject, role in (("c", "coordinator"), (f"w{n}", "worker"),
                                  (f"o{n}", "observer"), (f"r{n}", "reviewer"),
                                  (f"a{n}", "adapter")):
                self.s.configure_grant(Grant(subject, "p", q, role, 1))
            self.s.register_intent(
                intent_id=f"i{n}", owner_subject="owner",
                action_key=f"action{n}", project="p", queue=q,
                resource_id=resource(n), spec_sha256=spec(n))
            self.s.seed_fixture(
                Assignment("p", q, f"t{n}", f"w{n}", f"o{n}", f"r{n}", f"a{n}"),
                f"g{n}", action_digest(n), intent_id=f"i{n}",
                owner_subject="owner", action_key=f"action{n}", spec_sha256=spec(n))
            queued = self.invoke("submit", n, "c",
                                 {"approval_id": f"g{n}", "task_id": f"t{n}",
                                  "recipient": f"w{n}", "digest": action_digest(n)},
                                 version=0, key=f"submit-{n}")
            self.assertEqual((queued["state"], queued["held"], queued["spent"]),
                             ("QUEUED", False, False))

    def invoke(self, method, n, subject, payload=None, *, service=None,
               version=0, key=None, channel="member", epoch=1):
        raw = {"v": 1, "method": method, "project": "p", "queue": f"q{n}"}
        if method != "submit":
            raw["task"] = f"t{n}"
        if method != "status":
            raw.update(key=key or f"{method}-{n}", version=version)
        return (self.s if service is None else service).handle(
            json.dumps(raw).encode("ascii"),
            {} if payload is None else payload, HostIdentity(subject, epoch, channel))

    def status(self, n, *, service=None):
        return self.invoke("status", n, "c", service=service)

    def state(self, n, expected, *, held, spent, service=None):
        view = self.status(n, service=service)
        self.assertEqual(view["task_id"], f"t{n}")
        self.assertEqual((view["recipient"], view["approval_id"], view["digest"]),
                         (f"w{n}", f"g{n}", action_digest(n)))
        self.assertEqual(view["state"], expected)
        self.assertIs(view["held"], held)
        self.assertIs(view["spent"], spent)
        return view

    def claim(self, n, *, service=None, key=None):
        return self.invoke("claim", n, f"w{n}", service=service, key=key,
                           version=self.status(n, service=service)["revision"])

    def arm(self, n, claimed, *, service=None, key=None):
        return self.invoke("report.arm", n, f"a{n}",
                           {"epoch": claimed["epoch"]}, service=service, key=key,
                           version=claimed["revision"], channel="internal")

    def legacy_receipt(self, n, letter, evidence_hash, *, service=None):
        return self.invoke("report.receipt", n, f"o{n}",
                           {"fact": letter, "evidence_sha256": evidence_hash},
                           service=service, key=f"legacy-{letter}-{n}", channel="internal",
                           version=self.status(n, service=service)["revision"])

    def release_first(self):
        claim = self.claim(1)
        arm = self.arm(1, claim)
        self.assertEqual((arm["state"], arm["held"], arm["spent"]),
                         ("UNKNOWN", True, True))
        self.legacy_receipt(1, "C", h("applied-C"))
        self.state(1, "UNKNOWN", held=True, spent=True)
        self.legacy_receipt(1, "E", h("applied-E"))
        released = self.state(1, "RELEASED", held=False, spent=True)
        self.assertEqual(released["epoch"], claim["epoch"])
        self.assertEqual(released["facts"], {"C": h("applied-C"), "E": h("applied-E")})
        return released

    def install(self):
        # Install after the pre-evidence fixture release. Re-open the exact
        # file, not a copied ledger. The old instance remains useful to test
        # fail-closed behavior when the evidence schema suddenly exists.
        self.old = self.s
        self.registry = EvidenceRegistry(self.store)
        self.reopen_with_gate()

    def reopen_with_gate(self):
        self.store = Store(self.path)
        self.gate = EvidenceGate(self.store)
        self.s = BoundFixtureService(
            self.store, resource_gate=self.gate.must_allow_resource_in)
        self.registry = EvidenceRegistry(self.store)

    def statement(self, letter, evidence_hash=None, *, evidence_id="late-1"):
        # Read the actual canonical binding in the trusted transaction and
        # assert independently known fixture labels before registering evidence.
        # Binding/seed share that transaction; no independent resource resolver
        # or task mutation is introduced in the test.
        with self.store._tx() as db:
            b = self.s.binding_in(db, "t1")
            expected = {"project": "p", "queue": "q1", "task_id": "t1",
                        "approval_id": "g1", "digest": action_digest(1),
                        "intent_id": "i1", "recipient": "w1", "resource_id": "unit-shared"}
            self.assertEqual({k: b[k] for k in expected}, expected)
            context = EvidenceContext(b["project"], b["queue"], b["task_id"],
                                      b["approval_id"], b["digest"], b["intent_id"],
                                      b["recipient"], b["resource_id"])
            self.registry._bind_in(db, context)
            epoch = db.execute("SELECT epoch FROM tasks WHERE task_id=?", ("t1",)).fetchone()[0]
            self.assertEqual(epoch, 1)
            statement = EvidenceStatement(evidence_id, context, epoch, letter,
                                          h("late:" + letter) if evidence_hash is None else evidence_hash,
                                          "o1", 1)
            self.registry._seed_in(db, statement)
        return statement

    def intake(self, statement, *, conflict):
        out = self.registry.intake(statement, HostIdentity("o1", 1, "internal"))
        self.assertEqual(out["state"], "PENDING")
        self.assertIs(out["conflict_pending"], conflict)
        self.assertIs(out["applied"], False)
        self.assertIs(out["dispatch"], False)
        self.assertIs(out["execution_verified"], False)
        return out

    def rows(self):
        # Inspect actual persistent rows so denial cannot secretly consume
        # a request key, modify a grant, add a fact or alter hold/revision.
        with closing(sqlite3.connect(self.path.absolute().as_uri() + "?mode=ro", uri=True)) as db:
            names = [row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            return {name: sorted(db.execute(
                'SELECT * FROM "' + name.replace('"', '""') + '"').fetchall(), key=repr)
                for name in names}

    def denied(self, fn, *args, **kwargs):
        before = self.rows()
        with self.assertRaises(SecurityError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.code, "state_conflict")
        self.assertEqual(self.rows(), before)

    def test_nonconflicting_pending_blocks_free_canonical_aliases_after_reopen(self):
        released = self.release_first()
        self.install()
        # The exact same C hash as an already recorded completion does not
        # signal contradiction. The accepted unapplied intake STILL blocks.
        e = self.statement("C", h("applied-C"))
        record = self.intake(e, conflict=False)
        self.assertEqual(record["observed_revision"], released["revision"])
        self.assertEqual(self.status(1), released)
        self.reopen_with_gate()
        self.assertEqual(self.status(1), released)
        self.denied(self.claim, 2)
        self.denied(self.claim, 4)
        self.state(2, "QUEUED", held=False, spent=False)
        self.state(4, "QUEUED", held=False, spent=False)
        other = self.claim(3)
        self.assertEqual(self.arm(3, other)["state"], "UNKNOWN")
        self.state(3, "UNKNOWN", held=True, spent=True)
        self.assertEqual(self.status(1), released)
        self.assertEqual(self.registry.intake(e, HostIdentity("o1", 1, "internal")), record)

    def test_late_conflict_fences_actual_already_claimed_successor_and_new_claim(self):
        released = self.release_first()
        self.install()
        # Claim through actual BoundFixtureService while gate is clean.
        successor = self.claim(2)
        self.assertEqual(successor["state"], "CLAIMED")
        e = self.statement("N")
        self.intake(e, conflict=True)
        self.assertEqual(self.status(1), released)  # Pending is not a reducer.
        self.reopen_with_gate()
        self.denied(self.arm, 2, successor)
        self.assertEqual(self.status(2), successor)
        # Revoke the unarmed successor's privilege. This removes its local
        # claim occupancy, but must NOT make pending evidence disappear.
        self.s.revoke("w2", "p", "q2")
        self.state(2, "QUEUED", held=False, spent=False)
        self.denied(self.claim, 4)
        self.state(4, "QUEUED", held=False, spent=False)
        other = self.claim(3)
        self.assertEqual(self.arm(3, other)["state"], "UNKNOWN")
        self.assertEqual(self.status(1), released)
        self.assertEqual(len(self.rows()["fixture_evidence_intake"]), 1)

    def test_observer_revocation_preserves_pending_and_fences_after_rotation(self):
        released = self.release_first()
        self.install()
        e = self.statement("X")
        self.intake(e, conflict=True)
        pending = self.rows()["fixture_evidence_intake"]
        self.s.revoke("o1", "p", "q1")
        self.reopen_with_gate()
        before = self.rows()
        with self.assertRaises(EvidenceError):
            self.registry.intake(e, HostIdentity("o1", 1, "internal"))
        self.assertEqual(self.rows(), before)
        self.denied(self.claim, 2)
        self.s.configure_grant(Grant("o1", "p", "q1", "observer", 3))
        self.denied(self.claim, 4)
        self.assertEqual(self.rows()["fixture_evidence_intake"], pending)
        self.assertEqual(self.status(1), released)
        self.assertEqual(self.claim(3)["state"], "CLAIMED")

    def test_uncommitted_intake_rolls_back_then_actual_bound_arm_can_win(self):
        released = self.release_first()
        self.install()
        # Registered evidence alone is not pending; the real bound gate
        # should permit claim without losing any registered statement.
        e = self.statement("N")
        successor = self.claim(2)
        before = self.rows()
        with self.assertRaises(EvidenceGateError):
            with self.store._tx() as db:
                intake = self.registry._intake_in(db, e, HostIdentity("o1", 1, "internal"))
                self.assertEqual(intake["state"], "PENDING")
                self.assertIs(intake["conflict_pending"], True)
                self.gate.must_allow_resource_in(db, "unit-shared")
        self.assertEqual(self.rows(), before)
        self.assertEqual(len(self.rows()["fixture_evidence_intake"]), 0)
        self.reopen_with_gate()
        self.assertEqual(self.status(2), successor)
        self.assertEqual(self.arm(2, successor)["state"], "UNKNOWN")
        self.assertEqual(self.status(1), released)
        self.assertEqual(len(self.rows()["fixture_evidence_registry"]), 1)

    def test_real_gate_claim_and_arm_reply_fault_roll_back_entire_transition(self):
        self.release_first()
        self.install()
        # With actual clean EvidenceGate present, let a write fail after the
        # guarded state transition, at the service's durable reply insertion.
        with self.store._tx() as db:
            db.execute("CREATE TRIGGER fixture_fail_claim BEFORE INSERT ON service_replies "
                       "WHEN NEW.method='claim' BEGIN SELECT RAISE(ABORT,'fixture fault'); END")
        before = self.rows()
        with self.assertRaises(sqlite3.DatabaseError):
            self.claim(2)
        self.assertEqual(self.rows(), before)
        self.state(2, "QUEUED", held=False, spent=False)
        with self.store._tx() as db:
            db.execute("DROP TRIGGER fixture_fail_claim")
        claimed = self.claim(2)
        with self.store._tx() as db:
            db.execute("CREATE TRIGGER fixture_fail_arm BEFORE INSERT ON service_replies "
                       "WHEN NEW.method='report.arm' BEGIN SELECT RAISE(ABORT,'fixture fault'); END")
        before = self.rows()
        with self.assertRaises(sqlite3.DatabaseError):
            self.arm(2, claimed)
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.status(2), claimed)
        with self.store._tx() as db:
            db.execute("DROP TRIGGER fixture_fail_arm")
        self.reopen_with_gate()
        self.assertEqual(self.arm(2, claimed)["state"], "UNKNOWN")
        self.state(2, "UNKNOWN", held=True, spent=True)

    def test_old_bound_instance_without_gate_denies_new_claim_arm_and_legacy_receipt(self):
        released = self.release_first()
        other = self.claim(3)
        self.install()
        self.assertEqual(len(self.rows()["fixture_evidence_intake"]), 0)
        # There is no pending evidence and no competing resource hold for
        # task 2. Denial on the stale instance is specifically fail-closed
        # absence of a configured gate after evidence schema installation.
        self.denied(self.claim, 2, service=self.old)
        self.denied(self.arm, 3, other, service=self.old)
        self.denied(self.legacy_receipt, 1, "N", h("legacy-after-evidence"), service=self.old)
        # Even the correctly gated service cannot bypass intake by sending a
        # new legacy internal receipt.
        self.denied(self.legacy_receipt, 1, "N", h("legacy-after-evidence"))
        self.assertEqual(self.status(1), released)
        self.assertEqual(self.status(3), other)
        self.assertEqual(self.claim(2)["state"], "CLAIMED")
        self.assertEqual(self.arm(3, other)["state"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
