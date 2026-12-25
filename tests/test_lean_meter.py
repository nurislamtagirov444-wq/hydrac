"""Acceptance checks for local Lean run observations (no provider calls)."""
import unittest
from copy import deepcopy


def event(i="e1", task="task1", dot="D1", kind="work", size=10, ok=False):
    return dict(id=i, task_id=task, dot=dot, kind=kind, bytes=size, result_accepted=ok)


def reading(**overrides):
    v = dict(dot="D1", account_ref="local-A", poll_window="w1",
             unit="tokens", reset_id="r1", clean=True, used=3)
    v.update(overrides)
    return v


class MeterTests(unittest.TestCase):
    def setUp(self):
        from ssfx.lean.meter import summarize, usage_delta
        self.summary, self.delta = summarize, usage_delta

    def assertUnknown(self, result):
        self.assertIs(result["known"], False)
        self.assertIsNone(result["unit"])
        self.assertIsNone(result["delta"])
        self.assertTrue(result["reason"])

    def test_all_coordination_and_retry_counted(self):
        kinds = ["work", "handoff", "read", "review", "watchdog", "retry"]
        rows = [event(str(i), kind=k, ok=i == 0, size=i,
                      dot="D1" if i < 3 else "D2") for i, k in enumerate(kinds)]
        saved = deepcopy(rows)
        r = self.summary(rows)
        self.assertEqual((r["events"], r["accepted"], r["known_bytes"], r["unknown_bytes"]), (6, 1, 15, 0))
        self.assertEqual(r["by_dot"]["D2"]["events"], 3)
        self.assertEqual(r["by_dot"]["D2"]["known_bytes"], 12)
        self.assertEqual(r["by_dot"]["D1"]["accepted"], 1)
        self.assertEqual(set(r["by_kind"]), set(kinds))
        self.assertIs(r["quota_known"], False)
        self.assertEqual(rows, saved)

    def test_unknown_bytes_are_counted_not_zero(self):
        r = self.summary([event("e1", size=0), event("e2", size=None, ok=True)])
        self.assertEqual(r["known_bytes"], 0)
        self.assertEqual(r["unknown_bytes"], 1)
        self.assertIsNone(r["total_bytes"])
        self.assertIsNone(r["by_dot"]["D1"]["total_bytes"])
        self.assertEqual(r["units"]["unknown_bytes"], "events")

    def test_separate_accepted_tasks(self):
        r = self.summary([event(ok=True), event("e2", task="t2", dot="D4", ok=True)])
        self.assertEqual((r["accepted"], r["total_bytes"]), (2, 20))

    def test_empty_observations(self):
        r = self.summary([])
        self.assertEqual((r["events"], r["accepted"], r["total_bytes"]), (0, 0, 0))
        self.assertIs(r["quota_known"], False)

    def test_duplicate_event_or_acceptance_rejected_including_cross_dot(self):
        for rows in ([event(), event(task="t2")],
                     [event(ok=True), event("e2", dot="D2", ok=True)]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.summary(rows)

    def test_nonwork_cannot_claim_acceptance(self):
        for kind in ("handoff", "read", "review", "watchdog", "retry"):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.summary([event(kind=kind, ok=True)])

    def test_record_schema_and_types(self):
        for rows in (None, {}, (event(),), [None], [dict(event(), extra=3)],
                     [{k:v for k,v in event().items() if k != "bytes"}],
                     [event(i="")], [event(task=" ")], [event(dot="D9")], [event(kind=[])],
                     [event(size=True)], [event(size=-1)], [event(size=1.5)],
                     [event(size=float("nan"))], [event(ok=1)]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.summary(rows)

    def test_token_delta_large_integer_no_precision_loss(self):
        n = 2 ** 80
        r = self.delta(reading(used=n), reading(used=n+1))
        self.assertIs(r["known"], True)
        self.assertEqual((r["delta"], r["unit"]), (1, "tokens"))
        self.assertEqual(self.delta(reading(), reading())["delta"], 0)

    def test_percent_delta_in_percentage_points(self):
        r = self.delta(reading(unit="percent", used=60.5), reading(unit="percent", used=64.0))
        self.assertIs(r["known"], True)
        self.assertEqual((r["delta"], r["unit"]), (3.5, "percent"))

    def test_no_account_window_unit_reset_or_dot_mixing(self):
        for change in (dict(dot="D2"), dict(account_ref="B"), dict(poll_window="w2"),
                       dict(reset_id="r2"), dict(unit="percent")):
            with self.subTest(change=change):
                self.assertUnknown(self.delta(reading(), reading(**change)))

    def test_rollback_dirty_missing_bad_metadata(self):
        for v in (None, (), {}, reading(extra=2), reading(dot="D0"), reading(used=2),
                  reading(clean=False), reading(clean=1), reading(account_ref=" "),
                  reading(poll_window=None), reading(reset_id=[]), reading(unit="points")):
            with self.subTest(v=v):
                self.assertUnknown(self.delta(reading(), v))
        self.assertUnknown(self.delta(reading(clean=False), reading()))

    def test_reading_bounds_and_finite_values(self):
        for unit, vals in (("percent", [-1, 101, float("nan"), float("inf"),
                                        -float("inf"), True, "4", 10 ** 400]),
                           ("tokens", [-1, 4.0, False, float("nan")])):
            for val in vals:
                with self.subTest(unit=unit, val=val):
                    self.assertUnknown(self.delta(reading(unit=unit, used=0), reading(unit=unit, used=val)))
                    self.assertUnknown(self.delta(reading(unit=unit, used=val), reading(unit=unit, used=5)))
