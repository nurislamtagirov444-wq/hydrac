"""Offline contract tests for the COORD-01 manifest and transport receipts."""

import copy
import json
import unittest

from ssfx.coordination_round import RoundError, parse_document, validate_ack, validate_manifest


# Independent fixture transcribed from the published work-base manifest.
SOURCE = "f1af3cd587b5f124a3b012029c7eca3a2ed49e14"
WORK = "744da1fc19370901cefb7403883159bba12ab926"
PROJECT = "nurislamtagirov444-wq/hydrac"
EVENT = "a-D2-COORD01-20261223-2029"
ROUTES = (
    ("D1", "dot", 4, "coordinator, integration and CI",
     20, "local", "event"),
    ("D2", "dot", 3, "business, receipt validation and test gates",
     40, "historical_roundtrip", "reported_event"),
    ("D3", "dot", 2, "HQ read-only status projection",
     20, "historical_roundtrip", "reported_event"),
    ("D4", "dot", 9, "independent KR and evidence/monitor audit",
     20, "historical_roundtrip", "reported_event"),
    ("G1", "gemini_agent", 10, "owner-authorized visual QA only",
     None, "awaiting_ack", "unknown"),
    ("G2", "gemini_agent", 11, "public CI QA",
     None, "awaiting_ack", "unknown"),
    ("G3", "gemini_agent", 14, "public evidence QA",
     None, "awaiting_ack", "unknown"),
    ("G4", "gemini_agent", 13, "public architecture KR",
     None, "correlated_ack", "reported_created"),
    ("G5", "gemini_agent", 12, "public official docs QA",
     None, "correlated_ack", "reported_available"),
)


def manifest():
    keys = ("id", "kind", "mailbox", "role", "weight", "transport", "schedule")
    return {
        "schema": 1, "round": "COORD-01", "project": PROJECT, "base": SOURCE,
        "policy": {
            "purpose": "transport-only evidence; no executable authority",
            "coordinator": "D1", "ss": "Dots, native subagents and G1–G5",
            "sk": "AI Studio only; separate authorization and quotas",
            "gemini_ordinary": "excluded", "g6": "reserved_not_active",
            "ack_is_identity": False, "unknown": "hold_no_retry", "dispatch": False,
        },
        "participants": [dict(zip(keys, row)) for row in ROUTES],
        "assignments": [
            {"id": "D2-COORD01", "assignee": "D2", "event": EVENT,
             "owned_paths": ["ssfx/coordination_round.py", "tests/test_ssfx_coordination_round.py"]},
            {"id": "D3-COORD01", "assignee": "D3", "event": "a-D3-COORD01-20261223-2029",
             "owned_paths": ["ssfx/coordination_view.py", "tests/test_ssfx_coordination_view.py"]},
            {"id": "D4-COORD01", "assignee": "D4", "event": "a-D4-COORD01-20261223-2029",
             "owned_paths": ["research/COORD_01_ACCEPTANCE.md"]},
        ],
        "gate": ("all 8 external logical channels correlated or explicitly blocked; observed wake "
                 "or manual-only reported; no overlapping paths; exact event/base evidence; "
                 "no claim unavailable participants active"),
    }


class ManifestTests(unittest.TestCase):
    def assert_rejected(self, data, expected=SOURCE):
        with self.assertRaises(RoundError) as caught:
            validate_manifest(data, expected_base=expected)
        self.assertTrue(caught.exception.code)

    def test_exact_published_manifest_is_transport_only_and_input_is_unchanged(self):
        data = manifest()
        before = copy.deepcopy(data)
        result = validate_manifest(data, expected_base=SOURCE)
        self.assertEqual((result["round"], result["base"]), ("COORD-01", SOURCE))
        self.assertEqual((result["participant_count"], result["assignment_count"]), (9, 3))
        self.assertEqual(result["weights"], {"D1": 20, "D2": 40, "D3": 20, "D4": 20})
        self.assertIs(result["dispatch"], False)
        self.assertIs(result["identity_attested"], False)
        self.assertEqual(data, before)

    def test_schema_project_source_base_and_distinct_work_base(self):
        for key, bad in (("schema", True), ("schema", 2), ("round", "COORD-00"),
                         ("project", "unrelated/repo"), ("base", WORK), ("base", SOURCE[:8])):
            with self.subTest(key=key, bad=bad):
                data = manifest()
                data[key] = bad
                self.assert_rejected(data)
        self.assert_rejected(manifest(), expected=WORK)

    def test_exact_roster_mailbox_and_dot_weights_not_just_totals(self):
        cases = [
            (0, "id", "D2"), (8, "id", "G6"), (4, "kind", "dot"), (1, "weight", 20),
            (4, "weight", 0), (1, "mailbox", 4), (2, "mailbox", True),
        ]
        for row, key, bad in cases:
            with self.subTest(row=row, key=key, bad=bad):
                data = manifest()
                data["participants"][row][key] = bad
                self.assert_rejected(data)
        for key, a, b in (("mailbox", 4, 5), ("weight", 0, 1)):
            with self.subTest(swap=key):
                data = manifest()
                x, y = data["participants"][a], data["participants"][b]
                x[key], y[key] = y[key], x[key]
                self.assert_rejected(data)
        data = manifest()
        data["participants"].pop()
        self.assert_rejected(data)
        data = manifest()
        data["participants"].append(dict(data["participants"][-1], id="G6", mailbox=15))
        self.assert_rejected(data)

    def test_policy_does_not_grant_provider_or_dispatch_authority(self):
        changes = (("sk", "ordinary Gemini or AI Studio"), ("gemini_ordinary", "allowed"),
                   ("purpose", "executable authority"), ("dispatch", True),
                   ("ack_is_identity", True), ("g6", "active"), ("unknown", "retry"))
        for key, value in changes:
            with self.subTest(key=key):
                data = manifest()
                data["policy"][key] = value
                self.assert_rejected(data)
        data = manifest()
        data["policy"]["provider_call"] = True
        self.assert_rejected(data)

    def test_unknown_evidence_state_is_not_implied_activity(self):
        for idx, key, bad in ((4, "schedule", "running"), (5, "transport", "dispatched")):
            with self.subTest(key=key):
                data = manifest()
                data["participants"][idx][key] = bad
                self.assert_rejected(data)

    def test_unique_assignment_assignee_event_and_nonempty_disjoint_paths(self):
        for key in ("id", "assignee", "event"):
            with self.subTest(alias=key):
                data = manifest()
                data["assignments"][1][key] = data["assignments"][0][key]
                self.assert_rejected(data)
        for bad in ([], ["ssfx/coordination_round.py"], ["ssfx/COORDINATION_ROUND.PY"],
                    ["ssfx/../ssfx/coordination_round.py"], ["ssfx"],
                    ["tests/x.py", "tests/x.py"]):
            with self.subTest(paths=bad):
                data = manifest()
                data["assignments"][1]["owned_paths"] = bad
                self.assert_rejected(data)


class JsonTests(unittest.TestCase):
    def test_strict_json_rejects_nonfinite_literals_and_numeric_overflow(self):
        for raw in ('1e309', '-1e309', '{"value": 1e309}',
                    '[NaN]', '{"value": Infinity}', '-Infinity'):
            with self.subTest(raw=raw):
                with self.assertRaises(RoundError):
                    parse_document(raw)
        self.assertEqual(parse_document('{"value": 1e308}'), {"value": 1e308})


def receipt():
    return {
        "id": "receipt-01", "event": EVENT, "challenge": "challenge-01",
        "base": SOURCE, "work_base": WORK,
        "participant": "D2", "mailbox": 3, "reply_pr": 4, "outcome": "ack",
    }


def expectation():
    # Trusted observations and bindings originate outside the untrusted receipt.
    return {
        "expected_base": SOURCE, "expected_work_base": WORK, "expected_event": EVENT,
        "expected_challenge": "challenge-01", "participant": "D2",
        "observed_project": PROJECT, "observed_pr": 4, "deadline": 101, "now": 100,
        "seen": {}, "prior_outcome": "pending",
    }


class AckTests(unittest.TestCase):
    def assert_passive(self, result):
        self.assertIs(result["identity_attested"], False)
        self.assertIs(result["dispatch"], False)
        self.assertIs(result["retry_allowed"], False)

    def rejected(self, ack, args):
        with self.assertRaises(RoundError) as caught:
            validate_ack(manifest(), ack, **args)
        self.assertTrue(caught.exception.code)

    def test_exact_correlation_no_side_effects_and_stable_fingerprint(self):
        data, ack, args = manifest(), receipt(), expectation()
        before = copy.deepcopy((data, ack, args))
        first = validate_ack(data, ack, **args)
        second = validate_ack(data, dict(reversed(list(ack.items()))), **args)
        self.assertEqual((data, ack, args), before)
        self.assertEqual(first["status"], "correlated")
        self.assertEqual(first["base"], SOURCE)
        self.assertEqual(first["work_base"], WORK)
        self.assertEqual(first["receipt_id"], ack["id"])
        self.assertRegex(first["fingerprint"], r"^[0-9a-f]{64}$")
        self.assertEqual(first["fingerprint"], second["fingerprint"])
        self.assert_passive(first)

    def test_eight_external_channels_not_shared_account_identity(self):
        for pid, _, mailbox, *_ in ROUTES[1:]:
            with self.subTest(pid=pid):
                event = ("a-" + pid + "-COORD01-20261223-2029"
                         if pid.startswith("D") else "probe-" + pid)
                args = dict(expectation(), participant=pid, expected_event=event)
                ack = dict(receipt(), participant=pid, mailbox=mailbox, event=args["expected_event"])
                result = validate_ack(manifest(), ack, **args)
                self.assertEqual(result["status"], "correlated")
                self.assert_passive(result)
        # Echoing an assignment for another participant is not an independent probe.
        for pid, mailbox in (("D3", 2), ("G1", 10), ("D1", 4), ("G6", 15)):
            with self.subTest(wrong_binding=pid):
                self.rejected(dict(receipt(), participant=pid, mailbox=mailbox),
                              dict(expectation(), participant=pid))

    def test_reject_wrong_event_challenge_base_participant_inbox_reply_and_unknown_outcome(self):
        for key, bad in (("event", "older-event"), ("challenge", "older-challenge"),
                         ("base", WORK), ("work_base", SOURCE),
                         ("participant", "D3"), ("mailbox", 2),
                         ("reply_pr", 3), ("reply_pr", True), ("outcome", "dispatched")):
            with self.subTest(key=key, bad=bad):
                self.rejected(dict(receipt(), **{key: bad}), expectation())
        # Correct internal fields do not make a receipt on another observed PR valid.
        self.rejected(receipt(), dict(expectation(), observed_pr=3))
        self.rejected(receipt(), dict(expectation(), observed_project="unrelated/repo"))
        # Even if the untrusted claimed PR and actual PR agree, the reply lane is fixed.
        self.rejected(dict(receipt(), reply_pr=3), dict(expectation(), observed_pr=3))

    def test_principal_is_no_substitute_for_any_required_binding(self):
        for key in receipt():
            with self.subTest(missing=key):
                ack = receipt()
                del ack[key]
                self.rejected(ack, expectation())
        self.rejected(dict(receipt(), principal="synthetic-owner"), expectation())

    def test_duplicate_after_restart_conflict_and_reused_id_across_events(self):
        ack, args = receipt(), expectation()
        first = validate_ack(manifest(), ack, **args)
        record = {"id": first["receipt_id"], "fingerprint": first["fingerprint"]}
        # Simulate the caller persisting its ledger and reloading it in a new process.
        seen = json.loads(json.dumps({EVENT: record}))
        before = copy.deepcopy(seen)
        args["seen"] = seen
        self.rejected(ack, args)
        self.rejected(dict(ack, id="receipt-02"), args)
        self.rejected(dict(ack, challenge="challenge-02"),
                      dict(args, expected_challenge="challenge-02"))
        other = "a-D3-COORD01-20261223-2029"
        self.rejected(dict(ack, event=other, participant="D3", mailbox=2),
                      dict(args, expected_event=other, participant="D3"))
        self.assertEqual(seen, before)

    def test_deadline_is_exclusive_and_unknown_never_retries(self):
        cases = (
            (receipt(), dict(expectation(), now=101)),
            (receipt(), dict(expectation(), now=102)),
            (dict(receipt(), outcome="unknown"), expectation()),
            (receipt(), dict(expectation(), prior_outcome="unknown")),
            (receipt(), dict(expectation(), prior_outcome="blocked")),
            (receipt(), dict(expectation(), prior_outcome="expired")),
            (receipt(), dict(expectation(), prior_outcome="revoked")),
            (receipt(), dict(expectation(), prior_outcome="cancelled")),
        )
        for ack, args in cases:
            with self.subTest(now=args["now"], receipt=ack["outcome"], prior=args.get("prior_outcome")):
                result = validate_ack(manifest(), ack, **args)
                self.assertEqual(result["status"], "hold")
                self.assertTrue(result["reason"])
                self.assert_passive(result)

    def test_explicit_caller_lifecycle_state_is_required(self):
        args = expectation()
        del args["prior_outcome"]
        with self.assertRaises((RoundError, TypeError)):
            validate_ack(manifest(), receipt(), **args)
        self.rejected(receipt(), dict(expectation(), prior_outcome="correlated"))
        self.rejected(receipt(), dict(expectation(), prior_outcome=None))

    def test_strict_ack_requires_independent_source_and_work_base_bindings(self):
        # Source-only historical data remains valid manifest metadata, not a strict ACK.
        validate_manifest(manifest(), expected_base=SOURCE)
        ack = receipt()
        del ack["work_base"]
        self.rejected(ack, expectation())
        args = expectation()
        del args["expected_work_base"]
        with self.assertRaises((RoundError, TypeError)):
            validate_ack(manifest(), receipt(), **args)
        wrong = "0" * 40
        self.rejected(dict(receipt(), work_base=wrong), expectation())
        self.rejected(dict(receipt(), work_base=wrong),
                      dict(expectation(), expected_work_base=wrong))
        self.rejected(dict(receipt(), base=WORK, work_base=SOURCE),
                      dict(expectation(), expected_base=WORK, expected_work_base=SOURCE))

    def test_invalid_time_or_registry_never_correlates(self):
        for key, bad in (("now", True), ("now", float("nan")), ("deadline", float("inf")),
                         ("deadline", -1), ("seen", None)):
            with self.subTest(key=key):
                self.rejected(receipt(), dict(expectation(), **{key: bad}))


if __name__ == "__main__":
    unittest.main()
