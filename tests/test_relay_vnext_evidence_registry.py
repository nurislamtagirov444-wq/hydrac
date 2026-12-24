"""Synthetic evidence registry/intake contracts; no external evidence verification."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from ssfx.relay_vnext.evidence_registry import (
    EvidenceContext, EvidenceStatement, EvidenceRegistry, EvidenceError,
)
from ssfx.relay_vnext.security import Assignment, Grant, HostIdentity
from ssfx.relay_vnext.service import FixtureService
from ssfx.relay_vnext.store import Store


class EvidenceRegistryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "fixture.sqlite"
        self.service = FixtureService(self.path)
        self.store = self.service._store
        for subject, role in (("c", "coordinator"), ("w", "worker"),
                              ("o", "observer"), ("r", "reviewer"),
                              ("a", "adapter")):
            self.service.configure_grant(Grant(subject, "p", "q", role, 1))
        self.context = EvidenceContext("p", "q", "t", "approval", "a" * 64,
                                       "intent", "w", "resource")
        self.service.seed_fixture(Assignment("p", "q", "t", "w", "o", "r", "a"),
                                  "approval", "a" * 64)
        self.registry = EvidenceRegistry(self.store)
        self.registry.bind_fixture(self.context)
        self.observer = HostIdentity("o", 1, "internal")

    def invoke(self, method, subject, payload=None, *, version=0, key="op",
               epoch=1, channel="member"):
        raw = {"v": 1, "method": method, "project": "p", "queue": "q",
               "key": key, "version": version}
        if method != "submit":
            raw["task"] = "t"
        return self.service.handle(json.dumps(raw).encode(), payload or {},
                                   HostIdentity(subject, epoch, channel))

    def submit(self):
        return self.invoke("submit", "c", {"approval_id": "approval", "task_id": "t",
                                           "recipient": "w", "digest": "a" * 64})

    def arm(self):
        self.submit()
        self.invoke("claim", "w", version=1)
        return self.invoke("report.arm", "a", {"epoch": 1}, version=2,
                           channel="internal")

    def statement(self, evidence_id="e1", fact="C", sha="b", **changes):
        return replace(EvidenceStatement(evidence_id, self.context, 1, fact,
                                         sha * 64, "o", 1), **changes)

    def rows(self, *tables):
        with closing(sqlite3.connect(self.path)) as db:
            return {name: set(db.execute("SELECT * FROM " + name).fetchall())
                    for name in tables}

    def domain(self):
        return self.rows("tasks", "facts", "outbox", "approvals", "service_grants",
                         "service_assignments", "service_claims", "service_replies")

    def evidence(self):
        return self.rows("fixture_evidence_context", "fixture_evidence_registry",
                         "fixture_evidence_intake")

    def test_requires_existing_service_and_exact_immutable_context(self):
        bare = Store(self.path.parent / "bare.sqlite")
        with self.assertRaises(EvidenceError):
            EvidenceRegistry(bare)
        before = self.evidence()
        self.registry.bind_fixture(self.context)
        for context in (replace(self.context, queue="foreign"),
                        replace(self.context, approval_digest="f" * 64),
                        replace(self.context, resource_alias="different"),
                        replace(self.context, intent_id="different"),
                        replace(self.context, resource_id="different")):
            with self.subTest(context=context), self.assertRaises(EvidenceError):
                self.registry.bind_fixture(context)
        self.assertEqual(self.evidence(), before)

    def test_context_does_not_duplicate_intent_in_standalone_registry(self):
        self.service.seed_fixture(Assignment("p", "q", "t2", "w", "o", "r", "a"),
                                  "approval2", "f" * 64)
        before = self.evidence()
        with self.assertRaises(EvidenceError):
            self.registry.bind_fixture(replace(self.context, task_id="t2",
                                                approval_id="approval2",
                                                approval_digest="f" * 64))
        self.assertEqual(self.evidence(), before)

    def test_prearm_closed_and_old_lease_refused(self):
        self.submit()
        claimed = self.invoke("claim", "w", version=1)
        evidence = self.statement()
        before = self.evidence()
        for attempt in (lambda: self.registry.seed_fixture(evidence),
                        lambda: self.registry.intake(evidence, self.observer)):
            with self.assertRaises(EvidenceError):
                attempt()
        self.store.close_claim("t", claimed["epoch"])
        with self.assertRaises(EvidenceError):
            self.registry.seed_fixture(evidence)
        fresh = self.invoke("claim", "w", version=3, key="fresh")
        self.assertEqual(fresh["epoch"], 2)
        self.invoke("report.arm", "a", {"epoch": 2}, version=4, channel="internal")
        with self.assertRaises(EvidenceError):
            self.registry.seed_fixture(evidence)
        with self.assertRaises(EvidenceError):
            self.registry.intake(evidence, self.observer)
        self.assertEqual(self.evidence(), before)
        new = replace(evidence, lease_epoch=2)
        self.registry.seed_fixture(new)
        self.assertEqual(self.registry.intake(new, self.observer)["state"], "PENDING")

    def test_registry_and_intake_are_immutable_and_idempotent_after_reopen(self):
        self.arm()
        evidence = self.statement()
        before = self.domain()
        self.registry.seed_fixture(evidence)
        self.registry.seed_fixture(evidence)
        first = self.registry.intake(evidence, self.observer)
        self.assertEqual((first["state"], first["conflict_pending"],
                          first["observed_revision"], first["dispatch"],
                          first["applied"]), ("PENDING", False, 3, False, False))
        peer = EvidenceRegistry(Store(self.path))
        self.assertEqual(peer.intake(evidence, self.observer), first)
        saved = self.evidence()
        for bad in (replace(evidence, fact="N"),
                    replace(evidence, evidence_sha256="e" * 64),
                    replace(evidence, evidence_id="other")):
            with self.subTest(bad=bad), self.assertRaises(EvidenceError):
                peer.seed_fixture(bad)
            with self.assertRaises(EvidenceError):
                peer.intake(bad, self.observer)
        self.assertEqual(self.evidence(), saved)
        self.assertEqual(self.domain(), before)
        self.assertEqual(len(saved["fixture_evidence_intake"]), 1)

    def test_unregistered_evidence_and_foreign_or_stale_fields_denied(self):
        self.arm()
        evidence = self.statement()
        before = self.domain()
        with self.assertRaises(EvidenceError):
            self.registry.intake(evidence, self.observer)
        self.registry.seed_fixture(evidence)
        saved = self.evidence()
        for bad in (
            replace(evidence, context=replace(self.context, project="foreign")),
            replace(evidence, context=replace(self.context, task_id="foreign")),
            replace(evidence, context=replace(self.context, approval_id="different")),
            replace(evidence, context=replace(self.context, intent_id="different")),
            replace(evidence, context=replace(self.context, resource_id="other")),
            replace(evidence, context=replace(self.context, resource_alias="other")),
            replace(evidence, lease_epoch=2),
            replace(evidence, observer_subject="r"),
            replace(evidence, observer_epoch=2),
        ):
            with self.subTest(bad=bad), self.assertRaises(EvidenceError):
                self.registry.intake(bad, self.observer)
        for identity in (HostIdentity("w", 1, "internal"),
                         HostIdentity("o", 2, "internal"),
                         HostIdentity("o", 1, "member")):
            with self.subTest(identity=identity), self.assertRaises(EvidenceError):
                self.registry.intake(evidence, identity)
        self.assertEqual(self.evidence(), saved)
        self.assertEqual(self.domain(), before)

    def test_current_observer_revoke_denies_replay_and_new_epoch_adoption(self):
        self.arm()
        evidence = self.statement()
        self.registry.seed_fixture(evidence)
        self.registry.intake(evidence, self.observer)
        saved = self.evidence()
        self.service.revoke("o", "p", "q")
        with self.assertRaises(EvidenceError):
            self.registry.intake(evidence, self.observer)
        self.service.configure_grant(Grant("o", "p", "q", "observer", 3))
        new_identity = HostIdentity("o", 3, "internal")
        with self.assertRaises(EvidenceError):
            self.registry.intake(evidence, new_identity)
        with self.assertRaises(EvidenceError):
            self.registry.seed_fixture(self.statement("other", sha="c", observer_epoch=3))
        self.assertEqual(self.evidence(), saved)
        self.assertEqual(self.store.snapshot("t")["state"], "UNKNOWN")

    def test_worker_revoke_preserves_authorized_observer_intake(self):
        self.arm()
        self.service.revoke("w", "p", "q")
        before = self.domain()
        evidence = self.statement()
        self.registry.seed_fixture(evidence)
        self.assertEqual(self.registry.intake(evidence, self.observer)["state"], "PENDING")
        self.assertEqual(self.domain(), before)

    def test_conflicting_pending_and_late_evidence_never_applied(self):
        self.arm()
        before = self.domain()
        c, n = self.statement(), self.statement("e2", "N", "c")
        for record in (c, n):
            self.registry.seed_fixture(record)
        self.assertFalse(self.registry.intake(c, self.observer)["conflict_pending"])
        self.assertTrue(self.registry.intake(n, self.observer)["conflict_pending"])
        self.assertEqual(self.domain(), before)
        # Existing trusted fixture path simulates a later observed release.
        # Registry itself never calls record_fact or modifies any held state.
        self.store.record_fact("t", "C", "b" * 64)
        self.store.record_fact("t", "E", "d" * 64)
        released = self.domain()
        contradiction = self.statement("e3", "X", "e")
        self.registry.seed_fixture(contradiction)
        late = self.registry.intake(contradiction, self.observer)
        self.assertEqual((late["state"], late["conflict_pending"], late["applied"]),
                         ("PENDING", True, False))
        self.assertEqual(self.store.snapshot("t")["state"], "RELEASED")
        self.assertEqual(self.domain(), released)

    def test_outer_transaction_rollback_and_unbound_helper_refusal(self):
        self.arm()
        evidence = self.statement()
        before, domain = self.evidence(), self.domain()
        with self.assertRaises(RuntimeError):
            with self.store._tx() as db:
                self.registry._seed_in(db, evidence)
                self.registry._intake_in(db, evidence, self.observer)
                raise RuntimeError("fixture rollback")
        self.assertEqual(self.evidence(), before)
        self.assertEqual(self.domain(), domain)
        with closing(self.store._connect()) as db:
            with self.assertRaises(EvidenceError):
                self.registry._seed_in(db, evidence)
        self.registry.seed_fixture(evidence)
        self.assertEqual(self.registry.intake(evidence, self.observer)["state"], "PENDING")

    def test_internal_helper_rejects_another_fixture_database(self):
        other = FixtureService(self.path.parent / "other.sqlite")
        EvidenceRegistry(other._store)
        before = self.evidence()
        with other._store._tx() as db:
            with self.assertRaisesRegex(EvidenceError, "wrong_store"):
                self.registry._bind_in(db, self.context)
        self.assertEqual(self.evidence(), before)

    def test_concurrent_exact_intake_one_row(self):
        self.arm()
        evidence = self.statement()
        self.registry.seed_fixture(evidence)
        before = self.domain()
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda _: self.registry.intake(evidence, self.observer),
                                    range(2)))
        self.assertEqual(replies[0], replies[1])
        self.assertEqual(len(self.evidence()["fixture_evidence_intake"]), 1)
        self.assertEqual(self.domain(), before)

    def test_strict_evidence_field_types(self):
        self.arm()
        before = self.evidence()
        for bad in (self.statement(fact="PASS"), self.statement(lease_epoch=True),
                    self.statement(observer_epoch=True), self.statement(sha="A"),
                    self.statement(evidence_id=""), self.statement(evidence_id="x"*200)):
            with self.subTest(bad=bad), self.assertRaises(EvidenceError):
                self.registry.seed_fixture(bad)
        self.assertEqual(self.evidence(), before)


if __name__ == "__main__":
    unittest.main()
