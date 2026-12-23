"""LIVE project isolation: local synthetic databases, no provider or network use.

Host must choose one distinct database per logical project. RelayStore binds
repository + roster, not an arbitrary project ID; Watchdog has no repository
manifest, and delivery intents do not carry a project identity. These tests
demonstrate the supported isolated-DB pattern, not multi-tenant shared storage,
authenticated cross-project routing, remote failover or provider execution.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ssfx.coordination import InvalidEvent
from ssfx.relay_protocol import RelayStore
from ssfx.watchdog import Watchdog, WatchdogError, WatchKey
import test_ssfx_relay as relay
import test_ssfx_z15_continuity as continuity


OTHER_REPO = "fixture-owner/other-fixture-repo"


class LiveProjectIsolationTests(unittest.TestCase):
    def assert_relay_rejected(self, reason, operation, *args, **kwargs):
        with self.assertRaises(InvalidEvent) as caught:
            operation(*args, **kwargs)
        self.assertEqual(str(caught.exception), reason)

    def test_project_local_report_events_and_manifest_mismatch_after_reopen(self):
        with TemporaryDirectory() as root:
            a = Path(root) / "project-a" / "relay.db"
            b = Path(root) / "project-b" / "relay.db"
            left = RelayStore(a, relay.ROSTER, relay.REPO)
            right = RelayStore(b, relay.ROSTER, OTHER_REPO)

            # The same task and event ID are valid independently in two files.
            # Different local data must not be interpreted as a global replay.
            first = relay.event("assign", "shared-event")
            second = relay.event("assign", "shared-event", paths=["other/synthetic"])
            self.assertTrue(left.append("trusted-coord", first))
            self.assertEqual(right.snapshot()["accepted_events"], 0)
            self.assertTrue(right.append("trusted-coord", second))
            self.assertFalse(left.append("trusted-coord", first))
            self.assertFalse(right.append("trusted-coord", second))
            self.assertTrue(left.append("trusted-lead", relay.event("ack", "shared-ack")))
            self.assertTrue(left.record_untrusted("shared-delivery", "a" * 64, "fixture"))
            self.assertTrue(right.record_untrusted("shared-delivery", "b" * 64, "fixture"))

            before_a = left.snapshot()
            before_b = right.snapshot()
            self.assertEqual(before_a["accepted_events"], 2)
            self.assertEqual(before_b["accepted_events"], 1)
            self.assertEqual(before_a["states"], {"acknowledged": 1})
            self.assertEqual(before_b["states"], {"assigned": 1})
            self.assertEqual((before_a["unverified_deliveries"], before_b["unverified_deliveries"]), (1, 1))

            # A different repository may not open either existing relay file.
            self.assert_relay_rejected("journal bound to a different roster/repository",
                                       RelayStore, a, relay.ROSTER, OTHER_REPO)
            self.assert_relay_rejected("journal bound to a different roster/repository",
                                       RelayStore, b, relay.ROSTER, relay.REPO)
            self.assertEqual(RelayStore(a, relay.ROSTER, relay.REPO).snapshot(), before_a)
            self.assertEqual(RelayStore(b, relay.ROSTER, OTHER_REPO).snapshot(), before_b)

    def test_same_operation_lease_and_pool_are_local_and_unknown_hold_survives_restart(self):
        with TemporaryDirectory() as root:
            a = Path(root) / "project-a" / "relay.db"
            b = Path(root) / "project-b" / "relay.db"

            def open_a():
                return RelayStore(a, continuity.ROSTER, continuity.REPO)

            def open_b():
                return RelayStore(b, continuity.ROSTER, OTHER_REPO)

            raw, opts = continuity.job(1, budget=3)
            op, lease = raw["operation_id"], opts["lease_id"]
            j = continuity.JOURNAL

            def reserve(store, now=10, expires_at=20, **changes):
                flags = dict(opts, pool="shared-fixture-pool", budget_limit=3,
                             capacity_limit=1, now=now, expires_at=expires_at)
                flags.update(changes)
                return store.reserve_continuity(raw, j, **flags)

            def arm(store, now=11, **changes):
                flags = dict(opts, now=now, authorized=True)
                flags.update(changes)
                return store.arm_continuity(raw, j, **flags)

            def checkpoint(store, now, lease_id=lease):
                return store.checkpoint_continuity(op, trusted_source=continuity.COORD,
                                                   lease_id=lease_id, now=now)

            def state(store, now):
                row = store.continuity_state(op, now=now)
                for flag in ("retry_allowed", "dispatch_authorized", "verified_live"):
                    self.assertIs(row[flag], False)
                return row

            def release(store, now, lease_id=lease):
                return store.release_continuity(op, trusted_source=continuity.COORD,
                                                lease_id=lease_id, reason="expired", now=now)

            left, right = open_a(), open_b()
            self.assertTrue(reserve(left))
            self.assertTrue(arm(left))
            self.assertTrue(checkpoint(left, 30))
            self.assertIsNone(right.delivery_state(op))
            self.assertIsNone(right.continuity_state(op, now=10))
            self.assertTrue(reserve(right))
            # Deliberately identical intent, nonce, pool, lease, paths and
            # principals; different databases are the actual isolation boundary.
            self.assertEqual(state(right, 12)["state"], "reserved")
            self.assertEqual(state(left, 30)["state"], "unknown")

            left, right = open_a(), open_b()
            saved = state(left, 30)
            self.assertTrue(saved["holds_resources"])
            self.assertTrue(saved["attempt_consumed"])
            self.assertEqual(left.delivery_state(op), "unknown")
            self.assertEqual(right.delivery_state(op), "claimed")
            self.assert_relay_rejected("continuity_clock_rollback", state, left, 29)
            self.assert_relay_rejected("continuity_not_reserved", arm, left, now=31)
            self.assert_relay_rejected("continuity_hold_unknown", release, left, 31)
            self.assert_relay_rejected("continuity_operation_collision", reserve, left,
                                       now=31, expires_at=41, lease_id=continuity.digest("new-a"))

            # B can safely close its own unarmed expired reservation, without
            # consuming or clearing A's armed UNKNOWN hold or clock watermark.
            self.assertTrue(checkpoint(right, 20))
            self.assertEqual(state(right, 20)["reason"], "lease_expired_unarmed")
            self.assertTrue(release(right, 21))
            self.assertEqual(state(right, 21)["state"], "released")
            self.assertEqual(state(open_a(), 30), saved)
            new_lease = continuity.digest("new-b")
            self.assertTrue(reserve(right, now=22, expires_at=32, lease_id=new_lease))
            self.assert_relay_rejected("continuity_lease_mismatch", arm, right, now=23)
            self.assertTrue(arm(right, now=23, lease_id=new_lease))
            self.assertEqual(state(open_b(), 23)["state"], "unknown")
            self.assertEqual(state(open_a(), 30), saved)

    def test_watchdog_event_clock_alerts_and_outcome_are_per_database(self):
        with TemporaryDirectory() as root:
            a = Path(root) / "project-a" / "watchdog.db"
            b = Path(root) / "project-b" / "watchdog.db"
            left, right = Watchdog(a), Watchdog(b)
            j = continuity.JOURNAL
            key = WatchKey("shared-task", "a" * 40, "fixture-worker", "shared-operation")

            def register(watch, deadline):
                return watch.register(key, journal=j, owner_number=1,
                                      deadline_at=deadline, now=100)

            def event(watch, event_id, kind, now, digest):
                return watch.record(key, event_id, source="fixture-monitor",
                                    evidence_kind=kind, evidence_digest=digest,
                                    observed_at=now, sequence=now, occurred_at=now)

            def project(watch, now):
                result = watch.project(key, journal=j, now=now)
                self.assertIs(result["retry_allowed"], False)
                self.assertIs(result["runtime_identity_attested"], False)
                return result

            self.assertTrue(register(left, 120))
            with self.assertRaises(WatchdogError) as caught:
                project(right, 101)
            self.assertEqual(caught.exception.code, "unknown_attempt")
            self.assertTrue(register(right, 140))
            self.assertTrue(event(left, "shared-event", "coordinator_assignment", 101, "b" * 64))
            self.assertTrue(event(right, "shared-event", "coordinator_assignment", 101, "c" * 64))

            # The left deadline/checkpoint and alert dedupe never alter the
            # right history, even on restart with identical logical identifiers.
            self.assertEqual(project(left, 120)["state"], "unknown")
            self.assertEqual(project(right, 119)["state"], "authorized")
            alert = left.claim_alert(key, journal=j, now=120)
            self.assertIsNotNone(alert)
            self.assertTrue(alert["alert_claimed"])
            self.assertIsNone(right.claim_alert(key, journal=j, now=120))
            self.assertTrue(event(right, "right-readback", "independent_readback", 121, "d" * 64))

            left, right = Watchdog(a), Watchdog(b)
            with self.assertRaises(WatchdogError) as caught:
                project(left, 119)
            self.assertEqual(caught.exception.code, "clock_rollback")
            expired = project(left, 121)
            observed = project(right, 121)
            self.assertEqual(expired["state"], "unknown")
            self.assertEqual(expired["recommendation"], "reconcile_only")
            self.assertTrue(expired["alert_claimed"])
            self.assertIsNone(left.claim_alert(key, journal=j, now=121))
            self.assertEqual(observed["state"], "observed")
            self.assertEqual(observed["recommendation"], "stop_monitoring")
            self.assertFalse(observed["alert_claimed"])
            self.assertIsNone(right.claim_alert(key, journal=j, now=121))


if __name__ == "__main__":
    unittest.main()
