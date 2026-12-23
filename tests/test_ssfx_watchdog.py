"""Offline watchdog regression tests; synthetic identities, no external actions."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
import unittest

from ssfx.watchdog import Watchdog, WatchdogError, WatchKey


REV = "a" * 40
DIGEST = "b" * 64


def journal(active=True):
    return {"schema": 1, "tasks": [
        {"number": 1, "reported": not active,
         "implementation": "in_progress" if active else "tested", "evidence": ["fixture"]},
        {"number": 2, "reported": False, "implementation": "queued", "evidence": ["fixture"]},
    ]}


class WatchdogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "watchdog.sqlite3"
        self.w = Watchdog(self.path)
        self.key = WatchKey("task-a", REV, "worker-a", "op-a")
        self.j = journal()

    def register(self, key=None, **changes):
        args = dict(journal=self.j, owner_number=1, deadline_at=120, now=100,
                    event_driven=True)
        args.update(changes)
        return self.w.register(key or self.key, **args)

    def event(self, event_id, kind, now=110, source="monitor", key=None,
              evidence_digest=DIGEST, reason=None, sequence=None, occurred_at="default"):
        return self.w.record(key or self.key, event_id, source=source,
                             evidence_kind=kind, evidence_digest=evidence_digest,
                             observed_at=now, sequence=now if sequence is None else sequence,
                             occurred_at=now if occurred_at == "default" else occurred_at,
                             reason=reason)

    def read(self, now=110, key=None, j=None):
        return self.w.project(key or self.key, journal=j or self.j, now=now)

    def alert(self, now=120, key=None, j=None):
        return self.w.claim_alert(key or self.key, journal=j or self.j, now=now)

    def rejected(self, code, fn, *args, **kwargs):
        with self.assertRaises(WatchdogError) as cx:
            fn(*args, **kwargs)
        self.assertEqual(cx.exception.code, code)

    def test_journal_gate_and_immutable_attempt(self):
        self.rejected("inactive_owner_task", self.register, owner_number=2)
        self.rejected("inactive_owner_task", self.register, journal=journal(False))
        self.assertTrue(self.register())
        self.assertFalse(self.register(now=101))
        self.rejected("registration_conflict", self.register, deadline_at=121)
        self.rejected("revision_conflict", self.register, replace(self.key, revision="c"*40))
        self.rejected("unknown_attempt", self.read, key=replace(self.key, operation_id="other"))
        # The monitor does not alter the owner journal or start a later task.
        self.assertEqual(self.j, journal())
        self.assertFalse(self.read(j=journal(False))["active_owner_task"])
        self.assertIsNone(self.alert(j=journal(False)))

    def test_event_driven_deadline_and_no_fictitious_heartbeat(self):
        self.register()
        pending = self.read(now=119)
        self.assertEqual(pending["state"], "pending")
        self.assertEqual(pending["recommendation"], "wait_event")
        self.assertEqual(pending["next_wake_at"], 120)
        self.assertIsNone(pending["last_evidence_at"])
        self.assertIsNone(self.alert(now=119))
        expired = self.read(now=120)
        self.assertEqual(expired["state"], "unknown")
        self.assertEqual(expired["reason"], "deadline_missed")
        self.assertEqual(expired["recorded_state"], "pending")
        self.assertEqual(expired["recommendation"], "reconcile_only")
        self.assertFalse(expired["runtime_identity_attested"])
        self.assertFalse(expired["worker_hung_confirmed"])
        self.assertIsNone(expired["last_evidence_at"])
        self.assertEqual(self.read(now=121)["state"], "unknown")
        other = replace(self.key, operation_id="op-b")
        self.register(other, event_driven=False)
        self.assertEqual(self.read(now=119, key=other)["recommendation"], "check_at_deadline")

    def test_duplicate_collision_wrong_revision_and_clock_rollback(self):
        self.register()
        self.assertTrue(self.event("auth", "coordinator_assignment", now=101))
        self.assertFalse(self.event("auth", "coordinator_assignment", now=117,
                                    sequence=101, occurred_at=101))
        self.assertEqual(self.read()["last_evidence_at"], 101)
        self.rejected("event_id_collision", self.event, "auth", "coordinator_assignment",
                      now=110, sequence=101, occurred_at=101, evidence_digest="c"*64)
        self.rejected("revision_conflict", self.event, "stale", "self_report",
                      key=replace(self.key, revision="c"*40), source=self.key.participant)
        other = replace(self.key, operation_id="another")
        self.register(other)
        self.rejected("event_id_collision", self.event, "auth", "coordinator_assignment", key=other)
        self.rejected("clock_rollback", self.event, "past", "self_report", now=100,
                      source=self.key.participant, sequence=104)
        self.rejected("stale_sequence", self.event, "stale-seq", "self_report", now=110,
                      source=self.key.participant, sequence=100, occurred_at=109)
        self.rejected("stale_occurrence", self.event, "old-record", "self_report", now=110,
                      source=self.key.participant, sequence=110, occurred_at=100)
        self.assertTrue(self.event("notice", "transport_receipt", now=112))
        self.assertEqual(self.read(now=113)["last_evidence_at"], 101)
        self.rejected("clock_rollback", self.read, now=111)

    def test_report_and_independent_artifact_are_distinct(self):
        self.register()
        self.event("auth", "coordinator_assignment", now=101)
        self.event("report", "shared_login_ack", now=102, source=self.key.participant)
        self.assertEqual(self.read()["state"], "reported")
        self.assertFalse(self.read()["runtime_identity_attested"])
        self.rejected("independent_source_required", self.event, "bad-proof", "ci_artifact",
                      now=103, source=self.key.participant)
        self.event("artifact", "ci_artifact", now=104, source="independent-checker")
        self.event("new-weak-report", "self_report", now=115, source=self.key.participant)
        out = self.read(now=130)
        self.assertEqual(out["state"], "observed")
        self.assertEqual(out["last_evidence_kind"], "ci_artifact")
        self.assertEqual(out["last_evidence_at"], 104)
        self.assertTrue(out["artifact_observed"])
        self.assertFalse(out["runtime_identity_attested"])
        self.assertFalse(out["worker_hung_confirmed"])
        self.assertIsNone(out["next_wake_at"])
        self.assertIsNone(self.alert(now=130))

    def test_blocker_and_unknown_have_distinct_recommendations(self):
        self.register()
        self.event("denied", "confirmed_local_error", now=101, reason="permission_denied")
        out = self.read()
        self.assertEqual(out["state"], "blocked")
        self.assertEqual(out["reason"], "permission_denied")
        self.assertEqual(out["recommendation"], "evaluate_authorized_alternative")
        self.assertFalse(out["retry_allowed"])
        self.assertIsNotNone(self.alert())
        other = replace(self.key, operation_id="op-b")
        self.register(other)
        self.event("auth-other", "coordinator_assignment", now=101, key=other)
        self.event("timeout", "ambiguous_outcome", now=102, key=other)
        self.assertEqual(self.read(key=other)["recommendation"], "reconcile_only")
        self.rejected("invalid_transition", self.event, "retry", "coordinator_assignment", key=other)
        # A current permission error does not settle an earlier ambiguous operation.
        self.rejected("invalid_transition", self.event, "new-denial", "confirmed_local_error",
                      now=111, key=other, reason="permission_denied")
        self.event("late-report", "self_report", now=112, key=other, source=other.participant)
        self.assertEqual(self.read(now=113, key=other)["state"], "unknown")
        self.event("late-proof", "independent_readback", now=114, key=other, source="checker")
        self.assertEqual(self.read(now=115, key=other)["state"], "observed")

    def test_reading_old_evidence_does_not_freshen_occurrence(self):
        self.register()
        self.event("auth", "coordinator_assignment", now=101)
        self.event("old-comment", "self_report", now=119, occurred_at=102,
                   source=self.key.participant)
        self.assertEqual(self.read(now=119)["last_evidence_at"], 102)
        self.assertEqual(self.read(now=119)["last_checked_at"], 119)
        self.assertEqual(self.read(now=120)["state"], "unknown")
        key = replace(self.key, operation_id="new-operation")
        self.register(key)
        self.event("undated", "coordinator_assignment", now=110, occurred_at=None, key=key)
        self.assertEqual(self.read(key=key)["state"], "authorized")
        self.assertIsNone(self.read(key=key)["last_evidence_at"])

    def test_deadline_unknown_cannot_be_resolved_by_late_permission_or_assignment(self):
        self.register()
        self.event("auth", "coordinator_assignment", now=101)
        self.assertEqual(self.read(now=120)["state"], "unknown")
        self.rejected("invalid_transition", self.event, "late-permission", "confirmed_local_error",
                      now=120, reason="permission_denied")
        self.rejected("invalid_transition", self.event, "late-assignment",
                      "coordinator_assignment", now=120)
        self.rejected("invalid_transition", self.event, "late-unrelated-ci", "ci_artifact",
                      now=120, source="checker")
        # A rejected write leaves the previous evidence/state untouched. A supplemental
        # report persists the deadline hold but cannot settle the external operation.
        self.assertEqual(self.read(now=120)["recorded_state"], "authorized")
        self.event("late-report", "self_report", now=121, source=self.key.participant,
                   occurred_at=119)
        held = self.read(now=121)
        self.assertEqual(held["recorded_state"], "unknown")
        self.assertEqual(held["reason"], "deadline_missed")
        self.assertEqual(held["last_evidence_at"], 101)
        self.assertEqual(held["recommendation"], "reconcile_only")
        self.event("exact-outcome", "independent_readback", now=122, source="checker")
        self.assertEqual(self.read(now=122)["state"], "observed")

        # Even a pending attempt cannot be freshly authorized at or after deadline.
        key = replace(self.key, operation_id="pending-other")
        self.register(key)
        self.rejected("invalid_transition", self.event, "after-expiry",
                      "coordinator_assignment", now=120, key=key)
        ticket = self.alert(now=120, key=key)
        self.assertEqual(ticket["recorded_state"], "unknown")
        self.assertIsNone(ticket["last_evidence_at"])
        self.assertEqual(ticket["reason"], "deadline_missed")
        self.rejected("invalid_transition", self.event, "denied-after-alert",
                      "confirmed_local_error", now=121, key=key, reason="permission_denied")
        self.event("confirmed-no-execution", "confirmed_local_error", now=122,
                   key=key, reason="definitive_non_execution")
        settled = self.read(now=122, key=key)
        self.assertEqual(settled["state"], "blocked")
        self.assertEqual(settled["reason"], "definitive_non_execution")
        self.assertFalse(settled["retry_allowed"])

    def test_deadline_projection_persists_rollback_guard_across_restart(self):
        self.register()
        self.assertEqual(self.read(now=120)["state"], "unknown")
        restarted = Watchdog(self.path)
        self.rejected("clock_rollback", restarted.project, self.key,
                      journal=self.j, now=110)
        self.rejected("clock_rollback", restarted.record, self.key, "rollback-auth",
                      source="monitor", evidence_kind="coordinator_assignment",
                      evidence_digest=DIGEST, observed_at=110, sequence=110,
                      occurred_at=110)
        self.assertEqual(restarted.project(self.key, journal=self.j, now=120)["state"],
                         "unknown")

    def test_weak_supplement_does_not_block_earlier_exact_readback(self):
        self.register()
        self.event("auth", "coordinator_assignment", now=101)
        self.event("timeout", "ambiguous_outcome", now=102)
        self.event("weak-later", "self_report", now=119, source=self.key.participant)
        self.assertEqual(self.read(now=119)["state"], "unknown")
        self.event("exact-prior-result", "independent_readback", now=120,
                   occurred_at=110, source="checker")
        out = self.read(now=120)
        self.assertEqual(out["state"], "observed")
        self.assertEqual(out["last_evidence_at"], 110)

    def test_exact_readback_can_settle_unknown_with_pre_timeout_result(self):
        self.register()
        self.event("auth", "coordinator_assignment", now=101)
        self.event("timeout", "ambiguous_outcome", now=119)
        self.rejected("stale_occurrence", self.event, "old-weak", "self_report",
                      now=120, occurred_at=110, source=self.key.participant)
        self.rejected("stale_occurrence", self.event, "pre-registration",
                      "independent_readback", now=120, occurred_at=99, source="checker")
        self.event("exact-result", "independent_readback", now=120,
                   occurred_at=110, source="checker")
        out = self.read(now=120)
        self.assertEqual(out["state"], "observed")
        self.assertEqual(out["last_evidence_at"], 110)
        self.assertFalse(out["retry_allowed"])
        # Retain the occurrence watermark despite accepting prior exact outcome.
        self.rejected("stale_occurrence", self.event, "old-after-proof", "self_report",
                      now=121, occurred_at=115, source=self.key.participant)
        self.assertEqual(self.read(now=121)["state"], "observed")

    def test_durable_concurrent_alert_claim_does_not_repeat(self):
        self.register()
        def claim(_):
            return Watchdog(self.path).claim_alert(self.key, journal=self.j, now=120)
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(claim, range(16)))
        tickets = [v for v in outcomes if v is not None]
        self.assertEqual(len(tickets), 1)
        self.assertEqual(tickets[0]["reason"], "deadline_missed")
        w = Watchdog(self.path)
        self.assertIsNone(w.claim_alert(self.key, journal=self.j, now=130))
        out = w.project(self.key, journal=self.j, now=130)
        self.assertEqual(out["state"], "unknown")
        self.assertIsNone(out["last_evidence_at"])
        self.assertFalse(out["retry_allowed"])
        self.assertTrue(out["alert_claimed"])
        self.assertEqual(out["recommendation"], "reconcile_only")

    def test_fixed_shapes_no_raw_data_or_invalid_mutation(self):
        self.register()
        self.rejected("invalid_identifier", self.event, "raw", "transport_receipt",
                      source="user@example.com")
        self.rejected("invalid_digest", self.event, "raw", "transport_receipt",
                      evidence_digest="synthetic raw prompt")
        self.rejected("invalid_reason", self.event, "raw", "confirmed_local_error",
                      reason="private operational error text")
        self.rejected("invalid_evidence_kind", self.event, "raw", "runtime_attested")
        self.rejected("invalid_time", self.event, "raw", "transport_receipt", now=True)
        self.rejected("invalid_transition", self.event, "report-first", "self_report",
                      source=self.key.participant)
        self.event("safe", "coordinator_assignment")
        with sqlite3.connect(self.path) as db:
            dump = "\n".join(db.iterdump())
        self.assertNotIn("synthetic raw prompt", dump)
        self.assertNotIn("user@example.com", dump)
        self.assertNotIn("private operational error text", dump)


if __name__ == "__main__":
    unittest.main()
