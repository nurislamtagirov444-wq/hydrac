"""Offline D15 projection contract. Synthetic inputs only; these tests were not run here."""
import copy
import json
import unittest

from ssfx.continuity_audit import project_audit


ROOT = "https://github.com/nurislamtagirov444-wq/hydrac"
REV = "1" * 40
OLD = "2" * 40
NOW = "2026-12-23T12:00:00Z"
RECENT = "2026-12-23T11:59:30Z"
EXPIRED = "2026-12-23T11:58:00Z"
FUTURE = "2026-12-23T12:00:01Z"
# The projection must not dereference these fixture references.
RUN = ROOT + "/actions/runs/123"
COMMIT = ROOT + "/commit/" + OLD
COMMENT = ROOT + "/pull/4#issuecomment-1"
OP = "a1" * 16


def journal():
    return {
        "schema": 1,
        "tasks": [
            dict(number=1, title="Offline adapter", reported=True,
                 implementation="tested", acceptance="partial",
                 evidence=[RUN, COMMIT], remaining="Live acceptance unconfirmed."),
            dict(number=2, title="Continuity review", reported=False,
                 implementation="in_progress", acceptance="pending",
                 evidence=[RUN], remaining="Original operation needs reconciliation."),
            dict(number=3, title="Later review", reported=False,
                 implementation="queued", acceptance="pending",
                 evidence=[COMMENT], remaining="Await preceding report."),
        ],
    }


def check(**changes):
    return dict(dict(task=1, ref=RUN, revision=REV, checked_at=RECENT,
                     status="verified"), **changes)


def recovery(**changes):
    return dict(dict(task=2, operation_id=OP, revision=REV, checked_at=RECENT,
                     relay_state="observed", watchdog_state="observed"), **changes)


def audit(j=None, **changes):
    args = dict(revision=REV, observed_at=NOW, max_age_s=60)
    args.update(changes)
    return project_audit(journal() if j is None else j, **args)


class ContinuityAuditTests(unittest.TestCase):
    def assert_no_authority(self, result):
        self.assertIs(result["dispatch"], False)
        self.assertIs(result["authority_granted"], False)
        self.assertIs(result["retry_allowed"], False)
        self.assertEqual(result["planned_workers"], 17)
        self.assertIsNone(result["verified_live_workers"])

    def test_summary_is_separate_and_no_journal_task_or_reference_disappears(self):
        j = journal()
        original = copy.deepcopy(j)
        result = audit(j)
        self.assertEqual(result["schema"], "ssfx.continuity.audit.v1")
        self.assertEqual(result["source"]["revision"], REV)
        self.assertEqual(result["source"]["observed_at"], NOW)
        self.assert_no_authority(result)
        self.assertNotIn(RUN, json.dumps(result["summary"]))
        self.assertEqual(len(result["tasks"]), len(j["tasks"]))
        for expected, actual in zip(j["tasks"], result["tasks"]):
            self.assertEqual({k: actual[k] for k in expected}, expected)
        expected_pairs = [(t["number"], ref) for t in j["tasks"] for ref in t["evidence"]]
        self.assertCountEqual([(r["task"], r["ref"]) for r in result["evidence_checks"]],
                              expected_pairs)
        for row in result["evidence_checks"]:
            self.assertEqual(row["classification"], "reported_only")
            self.assertIsNone(row["checked_at"])
            self.assertIsNone(row["revision"])
        self.assertEqual(result["duplicate_evidence_refs"], {RUN: [1, 2]})
        self.assertEqual(audit(j), result)
        result["tasks"][0]["evidence"].clear()
        result["duplicate_evidence_refs"][RUN].append(99)
        self.assertEqual(j, original)

    def test_exact_task_and_ref_binding_no_promotion_of_other_tasks(self):
        checks = [check()]
        untouched = copy.deepcopy(checks)
        result = audit(evidence_checks=checks)
        self.assertEqual(checks, untouched)
        matches = {r["task"]: r for r in result["evidence_checks"] if r["ref"] == RUN}
        self.assertEqual(matches[1]["classification"], "host_verified")
        self.assertEqual(matches[1]["checked_at"], RECENT)
        self.assertIs(matches[1]["stale"], False)
        self.assertEqual(matches[2]["classification"], "reported_only")
        self.assertEqual(result["tasks"][0]["acceptance"], "partial")
        self.assertIs(result["tasks"][1]["reported"], False)
        self.assert_no_authority(result)

    def test_check_dispositions_and_stale_evidence_are_visible(self):
        cases = [
            (check(status="unverified"), "reported_unverified", False),
            (check(status="blocked"), "blocked", False),
            (check(status="unknown"), "unknown", False),
            (check(revision=OLD), "stale", True),
            (check(checked_at=EXPIRED), "stale", True),
            (check(status="unknown", revision=OLD), "unknown", True),
            (check(status="blocked", checked_at=EXPIRED), "blocked", True),
        ]
        for item, classification, stale in cases:
            with self.subTest(item=item):
                result = audit(evidence_checks=[item])
                row = next(r for r in result["evidence_checks"]
                           if r["task"] == 1 and r["ref"] == RUN)
                for k, v in item.items():
                    self.assertEqual(row[k], v)
                self.assertEqual(row["classification"], classification)
                self.assertIs(row["stale"], stale)
                self.assert_no_authority(result)

    def test_duplicate_or_conflicting_checks_are_not_silently_overwritten(self):
        for other in (check(), check(status="blocked")):
            with self.subTest(other=other), self.assertRaises(ValueError):
                audit(evidence_checks=[check(), other])

    def test_invalid_checks_and_metadata_rejected(self):
        bad = [
            dict(revision="not-a-revision"), dict(observed_at="2026-02-30T00:00:00Z"),
            dict(max_age_s=True), dict(max_age_s=31536001),
            dict(evidence_checks=[check(task=True)]),
            dict(evidence_checks=[check(task=4)]),
            dict(evidence_checks=[check(task=2, ref=COMMIT)]),
            dict(evidence_checks=[check(ref="https://example.invalid/fixture")]),
            dict(evidence_checks=[check(revision="short")]),
            dict(evidence_checks=[check(checked_at=FUTURE)]),
            dict(evidence_checks=[check(status="accepted")]),
            dict(evidence_checks=[check(extra_field="fixture")]),
        ]
        for n, args in enumerate(bad):
            with self.subTest(n=n), self.assertRaises(ValueError):
                audit(**args)

    def test_invalid_journal_rejected_instead_of_truncated(self):
        for edit in ("skip_task", "bad_ref", "extra_field"):
            j = journal()
            if edit == "skip_task":
                j["tasks"][1]["number"] = 4
            elif edit == "bad_ref":
                j["tasks"][0]["evidence"].append("https://example.invalid/not-in-repo")
            else:
                j["tasks"][2]["unexpected"] = True
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                audit(j)

    def test_recovery_holds_dominate_staleness_and_never_grant_replay(self):
        cases = [
            (recovery(relay_state="unknown"), "hold_unknown", False),
            (recovery(relay_state="claimed", watchdog_state="pending"), "hold_unknown", False),
            (recovery(watchdog_state="unknown", revision=OLD), "hold_unknown", True),
            (recovery(relay_state="unknown", checked_at=EXPIRED), "hold_unknown", True),
            (recovery(relay_state=None, watchdog_state="blocked"), "hold_blocked", False),
            (recovery(revision=OLD), "hold_stale", True),
            (recovery(), "review_only", False),
            (recovery(relay_state="definitive_non_execution", watchdog_state=None),
             "review_only", False),
        ]
        for item, recommendation, stale in cases:
            with self.subTest(item=item):
                result = audit(recoveries=[item])
                self.assertEqual(len(result["recoveries"]), 1)
                row = result["recoveries"][0]
                for k, v in item.items():
                    self.assertEqual(row[k], v)
                self.assertIs(row["stale"], stale)
                self.assertEqual(row["recommendation"], recommendation)
                self.assertIs(row["retry_allowed"], False)
                self.assert_no_authority(result)

    def test_missing_or_transport_only_recovery_is_unresolved(self):
        for relay in (None, "delivered"):
            for watchdog in (None, "pending", "authorized", "reported"):
                for revision in (REV, OLD):
                    with self.subTest(relay=relay, watchdog=watchdog, revision=revision):
                        item = recovery(relay_state=relay, watchdog_state=watchdog,
                                        revision=revision)
                        result = audit(recoveries=[item])
                        row = result["recoveries"][0]
                        self.assertEqual(row["relay_state"], relay)
                        self.assertEqual(row["watchdog_state"], watchdog)
                        self.assertEqual(row["recommendation"], "hold_unknown")
                        self.assertEqual(row["stale"], revision != REV)
                        self.assertIs(row["retry_allowed"], False)
                        self.assert_no_authority(result)

    def test_exact_terminal_observation_only_allows_review_not_replay(self):
        cases = [
            recovery(relay_state="observed", watchdog_state=None),
            recovery(relay_state=None, watchdog_state="observed"),
            recovery(relay_state="delivered", watchdog_state="observed"),
            recovery(relay_state="definitive_non_execution", watchdog_state="pending"),
        ]
        for item in cases:
            with self.subTest(item=item):
                result = audit(recoveries=[item])
                self.assertEqual(result["recoveries"][0]["recommendation"], "review_only")
                self.assertIs(result["recoveries"][0]["retry_allowed"], False)
                self.assert_no_authority(result)

    def test_conflicting_terminal_recovery_evidence_remains_visible_and_held(self):
        item = recovery(relay_state="definitive_non_execution", watchdog_state="observed")
        result = audit(recoveries=[item])
        row = result["recoveries"][0]
        self.assertEqual(row["relay_state"], "definitive_non_execution")
        self.assertEqual(row["watchdog_state"], "observed")
        self.assertIs(row["conflict"], True)
        self.assertEqual(row["recommendation"], "hold_unknown")
        self.assertEqual(result["summary"]["recovery_conflicts"], 1)
        self.assert_no_authority(result)

    def test_invalid_or_duplicate_recoveries_fail_closed(self):
        cases = [
            [recovery(), recovery(task=1)], [recovery(task=0)],
            [recovery(operation_id="")], [recovery(checked_at=FUTURE)],
            [recovery(revision="invalid")], [recovery(relay_state="retry")],
            [recovery(watchdog_state="dispatch")], [recovery(unexpected=True)],
        ]
        for n, rows in enumerate(cases):
            with self.subTest(n=n), self.assertRaises(ValueError):
                audit(recoveries=rows)


if __name__ == "__main__":
    unittest.main()
