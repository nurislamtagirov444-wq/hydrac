"""Synthetic contract tests for GitHub receipt-chain validation."""

import copy
import unittest

from ssfx.github_receipt_chain import validate_chain, validate_preflight


class StringSubclass(str):
    pass


class IntegerSubclass(int):
    pass


class ListSubclass(list):
    pass


class TupleSubclass(tuple):
    pass


class DictSubclass(dict):
    pass


class CoercionTrap:
    """Malformed values must be rejected without invoking their hooks."""

    def unexpected(self, *args):
        raise AssertionError("Unexpected operation on untrusted input")

    __bool__ = unexpected
    __eq__ = unexpected
    __ne__ = unexpected
    __hash__ = unexpected
    __iter__ = unexpected
    __len__ = unexpected
    __int__ = unexpected
    __str__ = unexpected
    __lt__ = unexpected
    __le__ = unexpected
    __gt__ = unexpected
    __ge__ = unexpected


def make_case(auth_changes=None, journal_changes=None):
    auth = {
        "repo": "example-org/receipt-demo",
        "mailbox_pr": 7,
        "reply_pr": 1,
        "intent": "intent-001",
        "actor": "worker-02",
        "source": "a" * 40,
        "manifest_commit": "b" * 40,
        "manifest_blob": "c" * 40,
        "scope_sha256": "d" * 64,
        "assignment_event": "event-assign",
        "assignment_challenge": "challenge-assign",
        "early_event": "event-ready",
        "early_challenge": "challenge-ready",
        "result_event": "event-result",
        "result_challenge": "challenge-result",
        "expires_at": 41,
    }
    if auth_changes is not None:
        auth.update(auth_changes)

    journal = {
        "journal_commit": "1" * 40,
        "journal_blob": "2" * 40,
        "active_record_blob": "3" * 40,
    }
    if journal_changes is not None:
        journal.update(journal_changes)

    plan = {"auth": auth, **journal}

    def observation(timestamp):
        return {
            "repo": auth["repo"],
            "ref": "ssfx-current",
            "head_before": journal["journal_commit"],
            "head_after": journal["journal_commit"],
            **journal,
            "auth": copy.deepcopy(auth),
            "observed_at": timestamp,
            "stopped": False,
            "revoked": False,
        }

    def comment(phase, slot, pr, comment_id, created, body, early_id=None):
        return {
            "repo": auth["repo"],
            "pr": pr,
            "id": comment_id,
            "created_at": created,
            "updated_at": created,
            "phase": phase,
            "intent": auth["intent"],
            "actor": auth["actor"],
            "source": auth["source"],
            "manifest_commit": auth["manifest_commit"],
            "manifest_blob": auth["manifest_blob"],
            "scope_sha256": auth["scope_sha256"],
            **journal,
            "event": auth[slot + "_event"],
            "challenge": auth[slot + "_challenge"],
            "early_id": early_id,
            "body_sha256": body * 64,
        }

    return {
        "plan": plan,
        "original": comment("ASSIGN", "assignment", auth["mailbox_pr"], 2, 10, "4"),
        "early": comment("READY", "early", auth["reply_pr"], 1, 20, "5"),
        "result": comment(
            "RESULT", "result", auth["reply_pr"], 3, 30, "6", early_id=1
        ),
        "preflights": {
            "assignment": observation(9),
            "ready": observation(19),
            "start": observation(24),
        },
        "started_at": 25,
        "as_of": 40,
        "high_water": 39,
        "prior_outcome": "pending",
        "occupied": {
            "intents": ["other-intent"],
            "events": ("other-event",),
            "challenges": [],
            "comment_ids": (100, 101),
        },
    }


def run_preflight(case):
    return validate_preflight(
        case["plan"],
        case["preflights"]["assignment"],
        as_of=case["as_of"],
        high_water=case["high_water"],
    )


class GitHubReceiptChainTests(unittest.TestCase):
    def assertStatus(self, decision, status):
        self.assertIs(type(decision), dict)
        self.assertEqual(
            decision,
            {
                "status": status,
                "authority_granted": False,
                "dispatch": False,
                "independent_identity": False,
                "retry_allowed": False,
            },
        )
        for field in (
            "authority_granted",
            "dispatch",
            "independent_identity",
            "retry_allowed",
        ):
            self.assertIs(decision[field], False)

    def reject(self, path, *values):
        parts = path.split(".")
        for index, value in enumerate(values):
            with self.subTest(path=path, case=index):
                case = make_case()
                target = case
                for part in parts[:-1]:
                    target = target[part]
                target[parts[-1]] = value
                with self.assertRaises(ValueError):
                    validate_chain(**case)

    def test_valid_preflight(self):
        self.assertStatus(run_preflight(make_case()), "ready")

    def test_valid_chain_with_historical_reads_below_global_high_water(self):
        case = make_case()
        self.assertGreater(case["high_water"], case["result"]["created_at"])
        self.assertStatus(validate_chain(**case), "correlated")

    def test_preflight_accepts_equal_observation_and_clock_boundaries(self):
        case = make_case()
        case["as_of"] = 9
        case["high_water"] = 9
        self.assertStatus(run_preflight(case), "ready")

    def test_preflight_rejects_future_read_expiry_and_clock_rollback(self):
        for as_of, high_water, error in (
            (8, 8, "observation_out_of_window"),
            (41, 40, "expired"),
            (40, 41, "clock_rollback"),
        ):
            with self.subTest(as_of=as_of, high_water=high_water):
                case = make_case()
                case.update(as_of=as_of, high_water=high_water)
                with self.assertRaisesRegex(ValueError, "^" + error + "$"):
                    run_preflight(case)

    def test_preflight_rejects_stop_revocation_and_changed_heads(self):
        for field, value in (
            ("stopped", True),
            ("revoked", True),
            ("head_before", "f" * 40),
            ("head_after", "f" * 40),
            ("ref", "other-ref"),
            ("repo", "other-org/receipt-demo"),
        ):
            with self.subTest(field=field):
                case = make_case()
                case["preflights"]["assignment"][field] = value
                with self.assertRaises(ValueError):
                    run_preflight(case)

    def test_all_historical_reads_require_current_exact_pins(self):
        for phase in ("assignment", "ready", "start"):
            for field in (
                "head_before",
                "head_after",
                "journal_commit",
                "journal_blob",
                "active_record_blob",
            ):
                self.reject("preflights." + phase + "." + field, "f" * 40)
            self.reject("preflights." + phase + ".ref", "SSFX-current")
            self.reject("preflights." + phase + ".repo", "other/repo")

    def test_active_auth_requires_every_exact_field(self):
        auth = make_case()["plan"]["auth"]
        for key, value in auth.items():
            replacement = value + 1 if type(value) is int else "different"
            for phase in ("assignment", "ready", "start"):
                self.reject(
                    "preflights." + phase + ".auth." + key,
                    replacement,
                )

    def test_active_record_cannot_embed_circular_journal_pins(self):
        for field in ("journal_commit", "journal_blob", "active_record_blob"):
            with self.subTest(field=field):
                case = make_case()
                case["preflights"]["ready"]["auth"][field] = case["plan"][field]
                with self.assertRaises(ValueError):
                    validate_chain(**case)

    def test_stop_and_revocation_require_literal_false_at_every_phase(self):
        for phase in ("assignment", "ready", "start"):
            for field in ("stopped", "revoked"):
                self.reject(
                    "preflights." + phase + "." + field,
                    True, 0, 1, None, "false", [], CoercionTrap(),
                )

    def test_deadline_and_global_clock_are_enforced(self):
        self.reject("as_of", 41, 42)
        self.reject("high_water", 41)
        case = make_case()
        case["as_of"] = 40
        case["high_water"] = 40
        self.assertStatus(validate_chain(**case), "correlated")

    def test_preflight_windows_are_phase_specific(self):
        self.reject("preflights.assignment.observed_at", 11)
        self.reject("preflights.ready.observed_at", 9, 21)
        self.reject("preflights.start.observed_at", 19, 26)

    def test_preflight_windows_include_both_boundaries(self):
        for assignment, ready, start in ((0, 10, 20), (10, 20, 25)):
            with self.subTest(times=(assignment, ready, start)):
                case = make_case()
                case["preflights"]["assignment"]["observed_at"] = assignment
                case["preflights"]["ready"]["observed_at"] = ready
                case["preflights"]["start"]["observed_at"] = start
                self.assertStatus(validate_chain(**case), "correlated")

    def test_strict_server_comment_order(self):
        for phase, timestamp in (
            ("original", 20),
            ("original", 21),
            ("early", 10),
            ("early", 30),
            ("result", 20),
            ("result", 19),
        ):
            with self.subTest(phase=phase, timestamp=timestamp):
                case = make_case()
                case[phase].update(created_at=timestamp, updated_at=timestamp)
                with self.assertRaisesRegex(ValueError, "^invalid_comment_order$"):
                    validate_chain(**case)

    def test_execution_window_boundaries(self):
        self.reject("started_at", 19, 31)
        for start in (20, 30):
            with self.subTest(start=start):
                case = make_case()
                case["started_at"] = start
                case["preflights"]["start"]["observed_at"] = start
                case["as_of"] = 30
                case["high_water"] = 30
                self.assertStatus(validate_chain(**case), "correlated")

    def test_result_after_evaluation_time_is_rejected(self):
        case = make_case()
        case.update(as_of=29, high_water=29)
        with self.assertRaisesRegex(ValueError, "^invalid_execution_window$"):
            validate_chain(**case)

    def test_only_pending_outcome_can_correlate(self):
        self.reject(
            "prior_outcome",
            "HOLD", "UNKNOWN", "hold", "unknown", "expired",
            "revoked", "cancelled", "declined", "closed", "settled",
            "ready", "PENDING", "pending ", None, False, 0,
            StringSubclass("pending"), CoercionTrap(),
        )

    def test_wrong_phase_and_early_hold_never_correlate(self):
        self.reject("original.phase", "READY", "RESULT", "assign")
        self.reject("early.phase", "HOLD", "UNKNOWN", "RESULT", "STATUS_ONLY")
        self.reject("result.phase", "READY", "HOLD", "result")

    def test_phase_specific_events_and_challenges(self):
        for phase in ("original", "early", "result"):
            self.reject(phase + ".event", "event-other")
            self.reject(phase + ".challenge", "challenge-other")
        self.reject("early.event", "event-result")
        self.reject("result.challenge", "challenge-ready")

    def test_all_comment_bindings_are_exact(self):
        for phase in ("original", "early", "result"):
            for field in (
                "source",
                "manifest_commit",
                "manifest_blob",
                "journal_commit",
                "journal_blob",
                "active_record_blob",
            ):
                self.reject(phase + "." + field, "f" * 40)
            self.reject(phase + ".scope_sha256", "e" * 64)
            self.reject(phase + ".repo", "example-org/other")
            self.reject(phase + ".intent", "intent-other")
            self.reject(phase + ".actor", "worker-other")
        self.reject("original.pr", 1)
        self.reject("early.pr", 7)
        self.reject("result.pr", 7)

    def test_all_comments_must_be_unedited(self):
        for phase in ("original", "early", "result"):
            created = make_case()[phase]["created_at"]
            self.reject(phase + ".updated_at", created - 1, created + 1)

    def test_all_comment_ids_and_backlinks(self):
        for phase in ("original", "early", "result"):
            self.reject(
                phase + ".id",
                0, -1, True, False, "1", 1.0, IntegerSubclass(1), 1 << 63,
            )
        self.reject("original.early_id", 1, 0, False)
        self.reject("early.early_id", 1, 2, False)
        self.reject(
            "result.early_id",
            None, 0, -1, 2, 3, True, "1", 1.0, IntegerSubclass(1),
        )

    def test_duplicate_comment_ids_are_rejected(self):
        for first, second in (
            ("original", "early"),
            ("original", "result"),
            ("early", "result"),
        ):
            with self.subTest(first=first, second=second):
                case = make_case()
                case[second]["id"] = case[first]["id"]
                case["result"]["early_id"] = case["early"]["id"]
                with self.assertRaisesRegex(ValueError, "^duplicate_comment_id$"):
                    validate_chain(**case)

    def test_duplicate_declared_events_and_challenges(self):
        auth = make_case()["plan"]["auth"]
        for suffix in ("event", "challenge"):
            for first, second in (
                ("assignment", "early"),
                ("assignment", "result"),
                ("early", "result"),
            ):
                with self.subTest(suffix=suffix, first=first, second=second):
                    field = second + "_" + suffix
                    value = auth[first + "_" + suffix]
                    case = make_case(auth_changes={field: value})
                    with self.assertRaisesRegex(ValueError, "^duplicate_" + suffix + "$"):
                        validate_chain(**case)

    def test_every_candidate_is_checked_against_occupied(self):
        case = make_case()
        auth = case["plan"]["auth"]
        collisions = {
            "intents": [auth["intent"]],
            "events": [
                auth["assignment_event"], auth["early_event"], auth["result_event"],
            ],
            "challenges": [
                auth["assignment_challenge"],
                auth["early_challenge"],
                auth["result_challenge"],
            ],
            "comment_ids": [case[key]["id"] for key in ("original", "early", "result")],
        }
        for category, entries in collisions.items():
            for entry in entries:
                with self.subTest(category=category, entry=entry):
                    candidate = make_case()
                    candidate["occupied"][category] = [entry]
                    with self.assertRaisesRegex(ValueError, "^occupied_" + category + "$"):
                        validate_chain(**candidate)

    def test_duplicate_occupied_entries_are_rejected(self):
        for category in ("intents", "events", "challenges", "comment_ids"):
            entry = 99 if category == "comment_ids" else "unrelated"
            self.reject("occupied." + category, [entry, entry], (entry, entry))

    def test_occupied_container_types_and_bounds(self):
        for category in ("intents", "events", "challenges", "comment_ids"):
            self.reject(
                "occupied." + category,
                None, False, "text", {}, set(), iter([]),
                ListSubclass(), TupleSubclass(), CoercionTrap(),
            )
        self.reject("occupied.comment_ids", list(range(100, 4197)))
        case = make_case()
        case["occupied"]["comment_ids"] = tuple(range(100, 4196))
        self.assertStatus(validate_chain(**case), "correlated")

    def test_occupied_entries_require_exact_types(self):
        for category in ("intents", "events", "challenges"):
            for value in (
                "", "bad token", "é", "x" * 129, True, 7, None,
                [], {}, StringSubclass("other"), CoercionTrap(),
            ):
                self.reject("occupied." + category, [value])
        for value in (0, -1, True, "4", 4.0, [], IntegerSubclass(4), CoercionTrap()):
            self.reject("occupied.comment_ids", [value])

    def test_invalid_git_pins_even_when_all_records_agree(self):
        for field in (
            "source", "manifest_commit", "manifest_blob",
            "journal_commit", "journal_blob", "active_record_blob",
        ):
            for value in ("a" * 39, "a" * 41, "A" * 40, "g" * 40, None):
                with self.subTest(field=field, value=value):
                    if field in ("source", "manifest_commit", "manifest_blob"):
                        case = make_case(auth_changes={field: value})
                    else:
                        case = make_case(journal_changes={field: value})
                    with self.assertRaises(ValueError):
                        validate_chain(**case)

    def test_digest_formats(self):
        for value in ("a" * 63, "a" * 65, "F" * 64, "g" * 64, True, None):
            with self.subTest(value=value):
                case = make_case(auth_changes={"scope_sha256": value})
                with self.assertRaises(ValueError):
                    validate_chain(**case)
                for phase in ("original", "early", "result"):
                    self.reject(phase + ".body_sha256", value)

    def test_repo_and_token_grammar(self):
        for value in (
            "", "owner", "/repo", "owner/", "a/b/c", "bad owner/repo",
            "owner/..", "owner/.", "é/repo", "a" * 40 + "/repo",
            "owner/" + "a" * 101,
        ):
            with self.subTest(repo=value):
                with self.assertRaises(ValueError):
                    run_preflight(make_case(auth_changes={"repo": value}))

        for field in (
            "intent", "actor", "assignment_event", "early_event", "result_event",
            "assignment_challenge", "early_challenge", "result_challenge",
        ):
            for value in ("", "bad token", "é", "a\n", "a" * 129, False, 1):
                with self.subTest(field=field, value=value):
                    with self.assertRaises(ValueError):
                        run_preflight(make_case(auth_changes={field: value}))

    def test_plan_pr_and_time_types_even_when_records_agree(self):
        for field in ("mailbox_pr", "reply_pr"):
            for value in (0, -1, True, "1", 1.0, IntegerSubclass(1), 1 << 63):
                with self.subTest(field=field, value=value):
                    with self.assertRaises(ValueError):
                        run_preflight(make_case(auth_changes={field: value}))

        for value in (False, -1, 41.0, "41", IntegerSubclass(41), 1 << 63):
            with self.subTest(expires_at=value):
                with self.assertRaises(ValueError):
                    run_preflight(make_case(auth_changes={"expires_at": value}))

    def test_exact_builtin_scalar_types_across_nested_records(self):
        self.reject("early.pr", True, 1.0, IntegerSubclass(1))
        self.reject("preflights.start.auth.reply_pr", True, 1.0, IntegerSubclass(1))
        self.reject("preflights.ready.auth.actor", StringSubclass("worker-02"))
        self.reject("result.phase", StringSubclass("RESULT"))
        self.reject("original.intent", StringSubclass("intent-001"))
        self.reject("early.updated_at", 20.0, IntegerSubclass(20))
        self.reject("result.body_sha256", StringSubclass("6" * 64))

    def test_all_clock_inputs_require_nonnegative_exact_integers(self):
        for path in (
            "as_of",
            "high_water",
            "started_at",
            "original.created_at",
            "early.created_at",
            "result.created_at",
            "preflights.assignment.observed_at",
            "preflights.ready.observed_at",
            "preflights.start.observed_at",
        ):
            self.reject(
                path, -1, False, True, 1.0, "1", None,
                IntegerSubclass(1), 1 << 63, CoercionTrap(),
            )

    def test_shapes_reject_missing_extra_and_subclass_keys(self):
        for path in (
            "plan",
            "plan.auth",
            "original",
            "early",
            "result",
            "preflights",
            "preflights.assignment",
            "preflights.ready.auth",
            "preflights.start",
            "occupied",
        ):
            for change in ("missing", "extra", "subclass_key"):
                with self.subTest(path=path, change=change):
                    case = make_case()
                    target = case
                    for part in path.split("."):
                        target = target[part]
                    key = next(iter(target))
                    if change == "missing":
                        del target[key]
                    elif change == "extra":
                        target["unexpected"] = None
                    else:
                        value = target.pop(key)
                        target[StringSubclass(key)] = value
                    with self.assertRaises(ValueError):
                        validate_chain(**case)

    def test_exact_mapping_types_and_no_coercion(self):
        for path in (
            "plan", "plan.auth", "original", "early", "result", "preflights",
            "preflights.ready", "preflights.start.auth", "occupied",
        ):
            target = make_case()
            for part in path.split("."):
                target = target[part]
            self.reject(path, None, [], DictSubclass(target), CoercionTrap())

        for path in (
            "plan.auth.actor",
            "plan.auth.repo",
            "plan.journal_commit",
            "preflights.ready.head_after",
            "preflights.start.auth.intent",
            "original.event",
            "early.phase",
            "result.early_id",
            "result.body_sha256",
        ):
            self.reject(path, CoercionTrap())

    def test_cyclic_inputs_raise_value_error_without_recursion(self):
        for location in ("plan", "observed_auth", "comment", "occupied"):
            with self.subTest(location=location):
                case = make_case()
                if location == "plan":
                    case["plan"]["auth"] = case["plan"]
                elif location == "observed_auth":
                    auth = case["preflights"]["start"]["auth"]
                    auth["actor"] = auth
                elif location == "comment":
                    case["result"]["early_id"] = case["result"]
                else:
                    sequence = []
                    sequence.append(sequence)
                    case["occupied"]["events"] = sequence
                with self.assertRaises(ValueError):
                    validate_chain(**case)

    def test_success_does_not_mutate_inputs_or_reuse_result_objects(self):
        case = make_case()
        before = copy.deepcopy(case)
        first = validate_chain(**case)
        second = validate_chain(**case)
        preflight = run_preflight(case)

        self.assertEqual(case, before)
        self.assertEqual(first, second)
        self.assertIsNot(first, second)
        first.clear()
        self.assertStatus(second, "correlated")
        self.assertStatus(preflight, "ready")
        self.assertEqual(case, before)

    def test_failure_does_not_mutate_inputs_or_claim_occupied_entries(self):
        case = make_case()
        case["occupied"]["comment_ids"] = [3]
        before = copy.deepcopy(case)
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "^occupied_comment_ids$"):
                validate_chain(**case)
            self.assertEqual(case, before)


if __name__ == "__main__":
    unittest.main()
