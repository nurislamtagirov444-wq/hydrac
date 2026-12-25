"""Offline acceptance tests for the advisory watcher; no scheduler or live events."""
from copy import deepcopy
from importlib.util import find_spec
import unittest


def decide(s):
    if find_spec("ssfx.lean.watch") is None:
        raise AssertionError("event/deadline decision entry point is not implemented")
    from ssfx.lean.watch import decide as implementation
    return implementation(s)


def snapshot(**changes):
    return dict(dict(now=10000, last_health=9999, active_count=0, event_id=None,
                     seen_event_ids=[], deadline=None, stop=False, unknown=False), **changes)


class WatchTests(unittest.TestCase):
    def action(self, expected, **changes):
        data = snapshot(**changes)
        before = deepcopy(data)
        out = decide(data)
        self.assertEqual(set(out), {"action", "reason", "dispatch", "retry"})
        self.assertEqual(out["action"], expected)
        self.assertIs(out["dispatch"], False)
        self.assertIs(out["retry"], False)
        self.assertIs(type(out["reason"]), str)
        self.assertTrue(out["reason"].strip())
        self.assertEqual(data, before)
        return out

    def test_idle_first_health(self):
        self.action("health_check", last_health=None)

    def test_idle_boundary(self):
        self.action("wait", last_health=2801)
        self.action("health_check", last_health=2800)
        self.action("health_check", last_health=2799)

    def test_active_never_runs_idle_health(self):
        self.action("wait", active_count=1, deadline=10001, last_health=None)

    def test_active_deadline(self):
        self.action("check_deadline", active_count=2, deadline=10000)
        self.action("check_deadline", active_count=2, deadline=9999)

    def test_missing_active_deadline_holds_even_for_new_event(self):
        self.action("hold", active_count=1, event_id="e")

    def test_due_deadline_not_hidden_by_duplicate_or_fresh_event(self):
        for seen in [[], ["x"]]:
            self.action("check_deadline", active_count=1, deadline=10000,
                        event_id="x", seen_event_ids=seen)

    def test_one_inspection_given_receipt(self):
        a = dict(event_id="new-event", seen_event_ids=[])
        self.action("inspect_event", **a)
        a["seen_event_ids"].append("new-event")
        self.action("wait", **a)

    def test_fresh_event_on_active_task_before_deadline(self):
        self.action("inspect_event", active_count=1, deadline=10001, event_id="evt.1")

    def test_duplicate_does_not_hide_idle_health(self):
        self.action("health_check", event_id="evt", seen_event_ids=["evt"], last_health=None)

    def test_stop_and_unknown_preempt_due_and_events(self):
        for stop, unknown in [(True, False), (False, True), (True, True)]:
            self.action("hold", active_count=1, deadline=10000, event_id="new",
                        stop=stop, unknown=unknown)

    def test_rollback_holds_with_no_action(self):
        self.action("hold", active_count=1, deadline=9990, last_health=10001, event_id="new")

    def test_zero_epoch_not_missing_and_idle_ignores_stale_deadline(self):
        self.action("check_deadline", now=0, deadline=0, last_health=0, active_count=1)
        self.action("wait", deadline=0)

    def test_no_mutation_or_untrusted_echo(self):
        data = snapshot(event_id="private-event", seen_event_ids=["private-prior"])
        before = deepcopy(data)
        first = decide(data)
        self.assertEqual(decide(data), first)
        self.assertEqual(data, before)
        self.assertNotIn("private", first["reason"])

    def test_exact_input_shape(self):
        baseline = snapshot()
        for key in baseline:
            incomplete = dict(baseline)
            del incomplete[key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                decide(incomplete)
        for obj in [None, [], dict(baseline, unexpected=1)]:
            with self.assertRaises(ValueError):
                decide(obj)

    def test_invalid_finite_or_wrong_type(self):
        for key in ("now", "last_health", "deadline", "active_count"):
            for val in [-1, True, 1.0, float("inf"), float("nan"), 10 ** 50]:
                with self.subTest(key=key, val=val), self.assertRaises(ValueError):
                    decide(snapshot(**{key: val}))
        for key in ("stop", "unknown"):
            for val in [1, 0, None, "false"]:
                with self.subTest(key=key), self.assertRaises(ValueError):
                    decide(snapshot(**{key: val}))

    def test_bounded_event_input(self):
        for row in [dict(seen_event_ids=None), dict(seen_event_ids="one"),
                    dict(seen_event_ids=[None]), dict(seen_event_ids=["x"] * 10000),
                    dict(event_id=""), dict(event_id=3), dict(event_id="x" * 10000),
                    dict(event_id="a\nb")]:
            with self.subTest(key=list(row)[0]), self.assertRaises(ValueError):
                decide(snapshot(**row))


if __name__ == "__main__":
    unittest.main()
