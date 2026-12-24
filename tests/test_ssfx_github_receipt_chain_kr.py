"""Synthetic, read-only contract tests for GitHub receipt correlation."""

import unittest
from copy import deepcopy

from ssfx.github_receipt_chain import validate_chain, validate_preflight


REPO = "nurislamtagirov444-wq/hydrac"  # public namespace, synthetic receipts only
AUTH = {
    "repo": REPO,
    "mailbox_pr": 9,
    "reply_pr": 4,
    "intent": "fixture-intent-d4",
    "actor": "D4",
    "source": "1" * 40,
    "manifest_commit": "2" * 40,
    "manifest_blob": "a" * 40,
    "scope_sha256": "b" * 64,
    "assignment_event": "assignment-event-d4",
    "assignment_challenge": "assignment-challenge-d4",
    "early_event": "early-event-d4",
    "early_challenge": "early-challenge-d4",
    "result_event": "result-event-d4",
    "result_challenge": "result-challenge-d4",
    "expires_at": 120,
}
PINS = {
    "journal_commit": "c" * 40,
    "journal_blob": "d" * 40,
    "active_record_blob": "e" * 40,
}
FLAGS = ("authority_granted", "dispatch", "independent_identity", "retry_allowed")
MISSING = object()


def make_chain():
    def observation(at):
        return {
            "repo": REPO, "ref": "ssfx-current",
            "head_before": PINS["journal_commit"],
            "head_after": PINS["journal_commit"],
            **PINS, "auth": AUTH.copy(), "observed_at": at,
            "stopped": False, "revoked": False,
        }

    def comment(phase, prefix, pr, receipt_id, at, digest, early_id=None):
        common = ("repo", "intent", "actor", "source", "manifest_commit",
                  "manifest_blob", "scope_sha256")
        return {
            **{key: AUTH[key] for key in common}, **PINS,
            "pr": pr, "id": receipt_id, "phase": phase,
            "created_at": at, "updated_at": at,
            "event": AUTH[prefix + "_event"],
            "challenge": AUTH[prefix + "_challenge"],
            "early_id": early_id, "body_sha256": digest * 64,
        }

    return {
        "plan": {"auth": AUTH.copy(), **PINS},
        "original": comment("ASSIGN", "assignment", 9, 201, 101, "1"),
        "early": comment("READY", "early", 4, 202, 103, "2"),
        "result": comment("RESULT", "result", 4, 203, 106, "3", 202),
        "preflights": {
            "assignment": observation(100),
            "ready": observation(102),
            "start": observation(104),
        },
        "started_at": 105, "as_of": 107, "high_water": 90,
        "prior_outcome": "pending",
        "occupied": {
            "intents": [], "events": [], "challenges": [], "comment_ids": [],
        },
    }


def make_guard():
    chain = make_chain()
    return {
        "plan": chain["plan"],
        "observed": chain["preflights"]["assignment"],
        "as_of": 101, "high_water": 90,
    }


class TestGitHubReceiptChain(unittest.TestCase):
    def _check(self, case, expected="hold"):
        validator = validate_preflight if "observed" in case else validate_chain
        before = deepcopy(case)
        try:
            result = validator(**case)
        except ValueError:
            if expected != "hold":
                raise
            return
        finally:
            self.assertEqual(case, before, "Validator mutated its inputs")
        self.assertIsInstance(result, dict)
        self.assertEqual(result["status"], expected)
        for flag in FLAGS:
            self.assertIs(result[flag], False, flag)

    def _reject(self, changes, factory=make_chain):
        for path, value in changes:
            with self.subTest(path=path, value=value):
                case = factory()
                target = case
                *parents, key = path.split(".")
                for parent in parents:
                    target = target[parent]
                if value is MISSING:
                    del target[key]
                else:
                    target[key] = value
                self._check(case)

    def test_valid_preflight_and_chain_are_passive_and_immutable(self):
        guard = make_guard()
        chain = make_chain()
        for _ in range(2):
            self._check(guard, "ready")
            self._check(chain, "correlated")

    def test_preflight_requires_current_exact_snapshot(self):
        self._reject([
            ("observed.repo", "synthetic-owner/another"),
            ("observed.ref", "main"),
            ("observed.head_before", "f" * 40),
            ("observed.head_after", "f" * 40),
            ("observed.journal_commit", "f" * 40),
            ("observed.journal_blob", "f" * 40),
            ("observed.active_record_blob", "f" * 40),
            ("observed.auth.intent", "other-intent"),
            ("observed.auth.source", "f" * 40),
            ("observed.auth.manifest_commit", "f" * 40),
            ("observed.auth.scope_sha256", "f" * 64),
            ("observed.auth.journal_commit", PINS["journal_commit"]),
            ("observed.auth", MISSING),
            ("observed.journal_blob", MISSING),
            ("plan.active_record_blob", MISSING),
            ("observed.stopped", True), ("observed.revoked", True),
            ("observed.stopped", 0), ("observed.revoked", 0),
            ("observed.observed_at", 102), ("observed.observed_at", True),
            ("as_of", 120), ("high_water", 102), ("high_water", False),
        ], make_guard)

    def test_matching_malformed_auth_is_still_invalid(self):
        for key, value in (
            ("mailbox_pr", True), ("reply_pr", 0), ("expires_at", True),
            ("intent", ""), ("actor", None), ("early_challenge", ""),
            ("source", "A" * 40), ("manifest_blob", "a" * 39),
            ("manifest_commit", "z" * 40), ("scope_sha256", "B" * 64),
        ):
            with self.subTest(key=key, value=value):
                case = make_guard()
                for obj in (case["plan"], case["observed"]):
                    obj["auth"][key] = value
                self._check(case)

    def test_each_preflight_is_required_and_rechecked(self):
        for phase, future in (("assignment", 102), ("ready", 104), ("start", 106)):
            prefix = "preflights." + phase
            self._reject([
                (prefix, MISSING), (prefix + ".observed_at", future),
                (prefix + ".head_after", "f" * 40),
                (prefix + ".journal_blob", "f" * 40),
                (prefix + ".auth.result_challenge", "other-challenge"),
                (prefix + ".stopped", True), (prefix + ".revoked", True),
            ])
        self._reject([
            ("preflights.extra", {}), ("preflights", []),
            ("preflights.start.observed_at", 99),
        ])

    def test_each_comment_is_bound_to_host_and_plan(self):
        for name in ("original", "early", "result"):
            wrong_pr = 4 if name == "original" else 9
            changes = [
                ("repo", "synthetic-owner/another"), ("pr", wrong_pr),
                ("id", True), ("id", 0), ("updated_at", 108),
                ("phase", "READY" if name != "early" else "RESULT"),
                ("intent", "other-intent"), ("actor", "D3"),
                ("event", "other-event"), ("challenge", "other-challenge"),
                ("scope_sha256", "f" * 64), ("body_sha256", "A" * 64),
                ("body_sha256", "a" * 63), ("body_sha256", MISSING),
                ("created_at", False), ("updated_at", None),
            ]
            for key in ("source", "manifest_commit", "manifest_blob", *PINS):
                changes.extend([(key, "f" * 40), (key, MISSING)])
            self._reject((name + "." + key, value) for key, value in changes)

    def test_early_reference_and_comment_ids(self):
        self._reject([
            ("original.early_id", 202), ("early.early_id", 202),
            ("result.early_id", None), ("result.early_id", 201),
            ("result.early_id", True), ("result.early_id", MISSING),
            ("early.id", 201), ("result.id", 201), ("result.id", 202),
        ])

    def test_repeated_phase_tokens_even_when_all_copies_match(self):
        for field in ("event", "challenge"):
            for old, new in (("assignment", "early"), ("early", "result"),
                             ("assignment", "result")):
                with self.subTest(field=field, old=old, new=new):
                    case = make_chain()
                    value = AUTH[old + "_" + field]
                    for obj in (case["plan"], *case["preflights"].values()):
                        obj["auth"][new + "_" + field] = value
                    case[new][field] = value
                    self._check(case)

    def test_exclusive_deadline_rollback_and_start_window(self):
        self._reject([
            ("as_of", 120), ("as_of", 121), ("as_of", 105),
            ("high_water", 108), ("high_water", -1), ("high_water", True),
            ("started_at", 102), ("started_at", 107), ("started_at", True),
            ("started_at", 105.0), ("as_of", "107"),
        ])
        for name, at in (("original", 103), ("early", 101), ("result", 103)):
            with self.subTest(name=name, at=at):
                case = make_chain()
                case[name].update(created_at=at, updated_at=at)
                self._check(case)

    def test_terminal_or_unknown_prior_never_reopens(self):
        self._reject(("prior_outcome", value) for value in (
            "HOLD", "UNKNOWN", "hold", "unknown", "expired", "revoked",
            "cancelled", "declined", "closed", "correlated", None, False, "",
        ))

    def test_occupied_collisions_and_malformed_history(self):
        collisions = {
            "intents": [AUTH["intent"]],
            "events": [AUTH[p + "_event"] for p in ("assignment", "early", "result")],
            "challenges": [AUTH[p + "_challenge"] for p in ("assignment", "early", "result")],
            "comment_ids": [201, 202, 203],
        }
        for category, values in collisions.items():
            path = "occupied." + category
            self._reject((path, [value]) for value in values)
            unused = 901 if category == "comment_ids" else "previous-token"
            self._reject([(path, [unused, unused]), (path, MISSING), (path, None)])
        self._reject([
            ("occupied.extra", []), ("occupied.comment_ids", [True]),
            ("occupied.comment_ids", [0]), ("occupied.events", [""]),
            ("occupied.intents", [None]), ("occupied.challenges", [False]),
        ])


    def test_equal_but_stale_heads_are_not_current(self):
        case = make_guard()
        case["observed"].update(head_before="f" * 40, head_after="f" * 40)
        self._check(case)

    def test_start_boundary_equality_and_noncolliding_history(self):
        # The contract allows start at early/result creation, but the
        # three comment timestamps themselves remain strictly increasing.
        for at in (103, 106):
            with self.subTest(started_at=at):
                case = make_chain()
                case["started_at"] = at
                case["preflights"]["start"]["observed_at"] = at
                case["occupied"] = {
                    "intents": ["prior-intent"], "events": ["prior-event"],
                    "challenges": ["prior-challenge"], "comment_ids": [900],
                }
                self._check(case, "correlated")

    def test_true_must_not_alias_positive_early_id(self):
        case = make_chain()
        case["early"]["id"] = 1
        case["result"]["early_id"] = 1
        self._check(case, "correlated")
        case["result"]["early_id"] = True
        self._check(case)

    def test_new_result_id_does_not_clear_an_occupied_intent(self):
        case = make_chain()
        case["result"]["id"] = 999
        self._check(case, "correlated")
        case["occupied"]["intents"] = [AUTH["intent"]]
        self._check(case)

    def test_guard_rejects_noncanonical_plan_and_observation_fields(self):
        self._reject([
            ("plan.extra", None), ("observed.extra", None),
            ("plan.journal_commit", "A" * 40),
            ("observed.observed_at", -1), ("observed.observed_at", 100.0),
            ("observed.head_after", None), ("observed.stopped", "false"),
        ], make_guard)


if __name__ == "__main__":
    unittest.main()
