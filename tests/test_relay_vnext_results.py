"""Result claims and review decisions do not prove bytes or release resources."""
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from pathlib import Path

from ssfx.relay_vnext.security import Assignment, Grant, HostIdentity
from ssfx.relay_vnext.service import FixtureService
from ssfx.relay_vnext.store import Store

if find_spec("ssfx.relay_vnext.results"):
    from ssfx.relay_vnext.results import ResultLedger
else:
    ResultLedger = None


class FixtureResultContract(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(ResultLedger, "isolated result ledger missing")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "fixture.sqlite"
        self.service = FixtureService(self.path)
        self.store = Store(self.path)
        self.results = ResultLedger(self.store)
        for subject, role in (("coord", "coordinator"), ("worker", "worker"),
                              ("observer", "observer"), ("reviewer", "reviewer"),
                              ("adapter", "adapter"), ("other", "reviewer")):
            self.service.configure_grant(Grant(subject, "p", "q", role, 1))
        self.service.seed_fixture(Assignment("p", "q", "t", "worker", "observer",
                                  "reviewer", "adapter"), "a1", "ab" * 32)
        self.service.handle(self.raw("submit", "submit", 0), {
            "approval_id": "a1", "task_id": "t", "recipient": "worker", "digest": "ab" * 32
        }, HostIdentity("coord", 1))
        self.service.handle(self.raw("claim", "claim", 1), {}, HostIdentity("worker", 1))
        self.data = {"approval_id": "a1", "approval_digest": "ab" * 32,
                     "epoch": 1, "result_version": 1, "artifact_sha256": "cd" * 32,
                     "criteria_sha256": "ef" * 32}

    @staticmethod
    def raw(method, key, version, **changes):
        request = {"v": 1, "method": method, "project": "p", "queue": "q",
                   "key": key, "version": version}
        if method != "submit":
            request["task"] = "t"
        request.update(changes)
        return json.dumps(request).encode("utf-8")

    def arm(self):
        self.service.handle(self.raw("report.arm", "arm", 2),
                            {"epoch": 1}, HostIdentity("adapter", 1, "internal"))

    def submit(self, key="result", version=3, payload=None, identity=None, results=None):
        target = self.results if results is None else results
        return target.submit(self.raw("report.result", key, version),
                             self.data if payload is None else payload,
                             HostIdentity("worker", 1) if identity is None else identity)

    def verify(self, key="verdict", version=3, payload=None, identity=None, results=None):
        target = self.results if results is None else results
        return target.verify(self.raw("report.verify", key, version),
                             dict(self.data, verdict="accept") if payload is None else payload,
                             HostIdentity("reviewer", 1) if identity is None else identity)

    def reopen(self):
        return ResultLedger(Store(self.path))

    def test_submit_only_after_arm_and_no_task_mutation(self):
        before = self.store.snapshot("t")
        with self.assertRaises(ValueError):
            self.submit(version=2)
        self.assertEqual(self.store.snapshot("t"), before)
        self.arm()
        before = self.store.snapshot("t")
        reply = self.submit()
        self.assertEqual(reply["task_id"], "t")
        self.assertEqual(reply["state"], "RESULT_REPORTED")
        self.assertEqual(reply["artifact_sha256"], self.data["artifact_sha256"])
        self.assertEqual(reply["criteria_sha256"], self.data["criteria_sha256"])
        self.assertIs(reply["artifact_verified"], False)
        self.assertIs(reply["execution_verified"], False)
        self.assertEqual(self.store.snapshot("t"), before)
        self.assertTrue(before["held"])

    def test_strict_payload_CAS_approval_binding_and_lease(self):
        self.arm()
        for data in (dict(self.data, result_version=2), dict(self.data, result_version=True),
                     dict(self.data, epoch=2), dict(self.data, epoch=True),
                     dict(self.data, approval_id="a2"), dict(self.data, approval_digest="00" * 32),
                     dict(self.data, criteria_sha256="X"), dict(self.data, artifact_sha256="AB" * 32),
                     dict(self.data, actual_bytes="untrusted content")):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.submit(payload=data)
        with self.assertRaises(ValueError):
            self.submit(version=2)
        self.assertEqual(self.submit()["result_version"], 1)

    def test_exact_replay_after_reopen_no_second_result_or_rebinding(self):
        self.arm()
        one = self.submit()
        self.assertEqual(self.submit(results=self.reopen()), one)
        with self.assertRaises(ValueError):
            self.submit(payload=dict(self.data, artifact_sha256="aa" * 32))
        with self.assertRaises(ValueError):
            self.submit(key="new")
        with self.assertRaises(ValueError):
            self.submit(key="another", payload=dict(self.data, criteria_sha256="bb" * 32))

    def test_review_own_work_and_wrong_role_or_recipient_denied(self):
        self.arm()
        self.submit()
        for identity in (HostIdentity("worker", 1), HostIdentity("other", 1),
                         HostIdentity("observer", 1, "internal"), HostIdentity("reviewer", 2)):
            with self.subTest(identity=identity), self.assertRaises(ValueError):
                self.verify(identity=identity)
        with self.assertRaises(ValueError):
            self.submit(identity=HostIdentity("reviewer", 1))

    def test_review_binds_exact_result_and_never_releases_resource(self):
        self.arm()
        with self.assertRaises(ValueError):
            self.verify()
        self.submit()
        before = self.store.snapshot("t")
        for payload in (dict(self.data, verdict="accept", result_version=2),
                        dict(self.data, verdict="accept", artifact_sha256="aa" * 32),
                        dict(self.data, verdict="accept", criteria_sha256="aa" * 32),
                        dict(self.data, verdict="accept", approval_id="a2"),
                        dict(self.data, verdict="unknown"), dict(self.data, verdict=True)):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.verify(payload=payload)
        result = self.verify()
        self.assertEqual(result["state"], "FIXTURE_ACCEPTED")
        self.assertEqual(result["reviewer"], "reviewer")
        self.assertEqual(result["verdict"], "accept")
        self.assertIs(result["artifact_verified"], False)
        self.assertIs(result["execution_verified"], False)
        self.assertEqual(self.store.snapshot("t"), before)
        self.assertTrue(before["held"])

    def test_reject_is_immutable_and_idempotent(self):
        self.arm()
        self.submit()
        reject = dict(self.data, verdict="reject")
        one = self.verify(payload=reject)
        self.assertEqual(one["state"], "FIXTURE_REJECTED")
        self.assertEqual(self.verify(payload=reject, results=self.reopen()), one)
        with self.assertRaises(ValueError):
            self.verify(payload=dict(self.data, verdict="accept"))
        with self.assertRaises(ValueError):
            self.verify(key="different", payload=reject)
        self.assertTrue(self.store.snapshot("t")["held"])

    def test_current_permissions_even_for_exact_retry(self):
        self.arm()
        self.submit()
        self.verify()
        self.service.revoke("worker", "p", "q")
        self.service.revoke("reviewer", "p", "q")
        for action in (self.submit, self.verify):
            with self.assertRaises(ValueError):
                action()
        self.service.configure_grant(Grant("worker", "p", "q", "worker", 3))
        self.service.configure_grant(Grant("reviewer", "p", "q", "reviewer", 3))
        with self.assertRaises(ValueError):
            self.submit(identity=HostIdentity("worker", 3))
        with self.assertRaises(ValueError):
            self.verify(identity=HostIdentity("reviewer", 3))

    def test_revision_change_replay_vs_new_verdict_precondition(self):
        self.arm()
        original = self.submit()
        self.service.handle(self.raw("report.receipt", "C", 3),
            {"fact": "C", "evidence_sha256": "11" * 32},
            HostIdentity("observer", 1, "internal"))
        self.assertEqual(self.store.snapshot("t")["revision"], 4)
        self.assertEqual(self.submit(), original)
        with self.assertRaises(ValueError):
            self.verify(version=3)
        review = self.verify(version=4)
        self.assertEqual(review["state"], "FIXTURE_ACCEPTED")
        self.assertTrue(self.store.snapshot("t")["held"])

    def test_conflict_forbids_new_result_and_no_bare_fixture_acceptance(self):
        self.arm()
        self.service.handle(self.raw("report.receipt", "conflict", 3),
            {"fact": "X", "evidence_sha256": "33" * 32},
            HostIdentity("observer", 1, "internal"))
        with self.assertRaises(ValueError):
            self.submit(version=4)
        raw_store = Store(Path(self.tmp.name) / "bare.sqlite")
        raw_store.seed_fixture_approval("a1", "t", "worker", "ab" * 32)
        raw_store.submit("a1", "t", "worker", "ab" * 32)
        raw_store.claim("t", "worker")
        raw_store.arm("t", 1)
        with self.assertRaises(ValueError):
            self.submit(results=ResultLedger(raw_store))

    def test_concurrent_new_keys_cannot_duplicate_claim_or_verdict(self):
        self.arm()
        def result(i):
            try:
                self.submit(key=f"result{i}", results=self.reopen())
                return 1
            except ValueError:
                return 0
        def verdict(i):
            try:
                self.verify(key=f"verdict{i}", results=self.reopen())
                return 1
            except ValueError:
                return 0
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(result, range(16))), 1)
            self.assertEqual(sum(pool.map(verdict, range(16))), 1)
        self.assertTrue(self.store.snapshot("t")["held"])
