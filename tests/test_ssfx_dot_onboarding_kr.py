"""Independent offline contract tests for RELAY12. No GitHub or clock I/O; one inert checked-in documentation example."""

import copy
import json
import unittest

from ssfx.dot_onboarding import (
    correlate_enrollment,
    onboarding_prompt,
    validate_invitation,
)

PROJECT = "nurislamtagirov444-wq/hydrac"
BASE = "b" * 40
T0 = "2024-02-29T12:00:00Z"
T1 = "2024-02-29T12:00:01Z"
T2 = "2024-02-29T12:00:02Z"
END = "2024-03-01T12:00:00Z"
FLAGS = (
    "independent_identity", "live_telemetry", "dispatch",
    "authority_granted", "retry_allowed",
)
BAD = (ValueError, TypeError)


def fixture(n=0):
    # Synthetic PR numbers and IDs, not references to observed deliveries.
    inv = dict(schema="ssfx.dot_join.v1", candidate=f"D{5+n}", mailbox_pr=101+n,
               reply_pr=4, event=f"join.kr.{n}", challenge=f"{16+n:064x}",
               source="a"*40, issued_at=T0, expires_at=END)
    ack = {k: inv[k] for k in ("candidate", "mailbox_pr", "reply_pr", "event",
                                "challenge", "source")}
    ack.update(schema="ssfx.dot_join_ack.v1", work_base=BASE,
               kind="STATUS_ONLY", outcome="ACK")

    def comment(pr, cid, stamp):
        return dict(project=PROJECT, pr=pr, id=str(cid),
                    created_at=stamp, updated_at=stamp)

    return dict(invitation=inv, ack=ack, expected_work_base=BASE,
                observed_input=comment(101+n, 900001+2*n, T0),
                observed_reply=comment(4, 900002+2*n, T1),
                as_of=T2, high_water=T0, history=[], prior_outcome="pending")


def correlate(case):
    opts = case.copy()
    inv, ack = opts.pop("invitation"), opts.pop("ack")
    return correlate_enrollment(inv, ack, **opts)


def record(case):
    inv = case["invitation"]
    row = {k: inv[k] for k in ("candidate", "mailbox_pr", "event",
                               "challenge", "source")}
    row.update(work_base=case["expected_work_base"],
               input_id=case["observed_input"]["id"],
               reply_id=case["observed_reply"]["id"], outcome="correlated")
    return row


class OnboardingKR(unittest.TestCase):
    def assert_safe_flags(self, result):
        for key in FLAGS:
            self.assertIs(result[key], False, key)

    def phase(self, result):
        for key in ("outcome", "state", "status", "phase"):
            value = result.get(key)
            if isinstance(value, str) and value.lower() in {
                "pending", "hold", "unknown", "expired", "cancelled",
                "revoked", "rejected", "correlated", "blocked", "invalid",
            }:
                return value.lower()
        self.fail("Result does not distinguish correlation from hold")

    def assert_positive(self, case):
        before = copy.deepcopy(case)
        result = correlate(case)
        self.assertEqual(self.phase(result), "correlated")
        self.assert_safe_flags(result)
        self.assertEqual(case, before, "pure call mutated a supplied record")
        if "history" in result:
            # When the API returns the full appended list, original history
            # is immutable and the new record is appended exactly once.
            self.assertEqual(result["history"], before["history"]+[record(before)])
        return result

    def assert_closed(self, case):
        before = copy.deepcopy(case)
        try:
            result = correlate(case)
        except BAD:
            pass
        else:
            self.assertNotEqual(self.phase(result), "correlated")
            self.assert_safe_flags(result)
        self.assertEqual(case, before, "refusal mutated a supplied record")

    def test_valid_invite_prompt_and_transport_only(self):
        c = fixture()
        validate_invitation(c["invitation"], [])
        prompt = onboarding_prompt(c["invitation"], BASE, [])
        self.assertIsInstance(prompt, str)
        self.assertTrue(prompt.strip())
        for token in (PROJECT, c["invitation"]["candidate"], c["invitation"]["event"],
                      c["invitation"]["challenge"], c["invitation"]["source"], BASE,
                      "STATUS_ONLY"):
            self.assertIn(token, prompt)
        self.assert_positive(c)
        c["observed_reply"].update(created_at=T0, updated_at=T0)
        self.assert_positive(c)  # Distinct IDs may have the same server second.
        c["observed_reply"]["id"] = c["observed_input"]["id"]
        self.assert_closed(c)

    def test_reserved_and_noncanonical_invitation(self):
        inv = fixture()["invitation"]
        invalid = {
            "candidate": ("D1", "D4", "D05", "D33", "d5", "G1"),
            "mailbox_pr": (0, 1, 2, 4, 9, 15, True, "101", 2147483648),
            "reply_pr": (5,), "event": ("-evt", "a/b", "а", "a"*97),
            "challenge": ("a"*31, "A"*32, "a"*65),
            "source": ("A"*40, "a"*39),
            "issued_at": ("2023-02-29T12:00:00Z", "2024-02-29T12:00:00+00:00"),
            "expires_at": (T0, "2024-03-01T12:00:01Z"),
            "body": ("synthetic extra field",),
        }
        for key, values in invalid.items():
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(BAD):
                    validate_invitation(dict(inv, **{key: value}), [])
        for key in inv:
            bad = dict(inv)
            del bad[key]
            with self.subTest(missing=key), self.assertRaises(BAD):
                validate_invitation(bad, [])
        for candidate, mailbox, challenge in (("D5", 16, "a"*32),
                                               ("D32", 2147483647, "a"*64)):
            validate_invitation(dict(inv, candidate=candidate, mailbox_pr=mailbox,
                                     challenge=challenge), [])

    def test_binding_and_status_only(self):
        for obj, key, value in (
            ("ack", "candidate", "D6"), ("ack", "mailbox_pr", 102),
            ("ack", "reply_pr", 9), ("ack", "event", "join.kr.other"),
            ("ack", "challenge", "c"*64), ("ack", "source", "f"*40),
            ("ack", "work_base", "d"*40), ("ack", "kind", "WORK"),
            ("ack", "outcome", "DONE"), ("ack", "dispatch", True),
            ("ack", "authority_granted", True), ("ack", "independent_identity", True),
            ("observed_input", "project", "synthetic/other"),
            ("observed_reply", "project", "synthetic/other"),
            ("observed_input", "pr", 102), ("observed_reply", "pr", 101),
            ("observed_input", "id", "0007"), ("observed_reply", "id", 42),
            ("observed_reply", "id", "9"*19), ("observed_reply", "author", "D5"),
        ):
            with self.subTest(obj=obj, key=key, value=value):
                c = fixture()
                c[obj][key] = value
                self.assert_closed(c)
        c = fixture()
        c["expected_work_base"] = "e"*40  # Do not trust the ACK as its own pin.
        self.assert_closed(c)
        c = fixture()
        c["ack"]["outcome"] = "UNKNOWN"
        self.assert_closed(c)
        for key in fixture()["ack"]:
            c = fixture()
            del c["ack"][key]
            self.assert_closed(c)
        c = fixture()
        c["observed_input"]["id"] = "999999999999999998"
        c["observed_reply"]["id"] = "999999999999999999"
        self.assert_positive(c)

    def test_trusted_time_and_unedited_observations(self):
        before = "2024-02-29T11:59:59Z"
        for side, stamp, as_of, high_water, edited in (
            ("observed_input", before, T2, T0, False),
            ("observed_reply", before, T2, T0, False),
            ("observed_reply", T2, T1, T0, False),
            ("observed_input", T2, T1, T0, False),
            ("observed_reply", END, END, T0, False),
            ("observed_reply", T1, T1, T2, False),
            ("observed_input", T2, T2, T0, True),
            ("observed_reply", T2, T2, T0, True),
        ):
            with self.subTest(side=side, stamp=stamp, as_of=as_of, edited=edited):
                c = fixture()
                c.update(as_of=as_of, high_water=high_water)
                c[side]["updated_at"] = stamp
                if not edited:
                    c[side]["created_at"] = stamp
                self.assert_closed(c)
        c = fixture()
        just_before = "2024-03-01T11:59:59Z"
        c["observed_reply"].update(created_at=just_before, updated_at=just_before)
        c["as_of"] = just_before
        self.assert_positive(c)

    def test_history_collisions_only_one_field_at_a_time(self):
        old = record(fixture())
        baseline = fixture(1)
        baseline["history"] = [old]
        self.assert_positive(baseline)  # History itself must not explain refusal.
        for key in ("candidate", "mailbox_pr", "event", "challenge"):
            with self.subTest(key=key):
                c = copy.deepcopy(baseline)
                c["invitation"][key] = c["ack"][key] = old[key]
                if key == "mailbox_pr":
                    c["observed_input"]["pr"] = old[key]
                self.assert_closed(c)
        for side in ("observed_input", "observed_reply"):
            for used in ("input_id", "reply_id"):
                with self.subTest(side=side, used=used):
                    c = copy.deepcopy(baseline)
                    c[side]["id"] = old[used]
                    self.assert_closed(c)

    def test_invalid_prior_history_not_silently_adopted(self):
        records = [record(fixture(0)), record(fixture(1))]
        baseline = fixture(2)
        baseline["history"] = copy.deepcopy(records)
        self.assert_positive(baseline)
        for key in ("candidate", "mailbox_pr", "event", "challenge", "input_id", "reply_id"):
            with self.subTest(key=key):
                c = copy.deepcopy(baseline)
                c["history"][1][key] = c["history"][0][key]
                self.assert_closed(c)
        c = copy.deepcopy(baseline)
        c["history"][1]["input_id"] = c["history"][0]["reply_id"]
        self.assert_closed(c)
        c = copy.deepcopy(baseline)
        c["history"][0]["body"] = "fictional extra field"
        self.assert_closed(c)

    def test_terminal_non_replay(self):
        for prior in ("unknown", "expired", "cancelled", "revoked", "correlated"):
            with self.subTest(prior=prior):
                c = fixture()
                c["prior_outcome"] = prior
                self.assert_closed(c)  # No phase-only recovery, even before a history lookup.
                c["history"] = [dict(record(c), outcome=prior)]
                self.assert_closed(c)
                # Same request again must not grant fresh correlation/retry.
                self.assert_closed(c)

    def test_history_bound(self):
        # Only 28 candidate identities exist: no claim that 64 distinct,
        # completed enrollments are constructible simultaneously.
        c = fixture()
        c["history"] = [record(fixture(1)) for _ in range(65)]
        self.assert_closed(c)

    def test_raw_boundary_malformed_input_is_refused(self):
        inv = fixture()["invitation"]
        text = json.dumps(inv, separators=(",", ":"), ensure_ascii=True)
        head = text[1:]
        for encode in (str.encode, str):
            # If raw is a supported public input, verify valid raw semantics.
            # An object-only implementation must reject raw instead of using
            # a permissive parser or silently accepting malformed content.
            try:
                validate_invitation(encode(text), [])
            except BAD:
                pass
            for raw in ('{"candidate":"D5",' + head,
                        r'{"\u0063andidate":"D5",' + head,
                        text[:-1], text + " "*(16385-len(text)),
                        text.replace('"D5"', "NaN", 1),
                        text.replace('"D5"', "1e999", 1),
                        text.replace('"D5"', "["*80+"null"+"]"*80, 1)):
                with self.subTest(encoding=encode.__name__, size=len(raw)), self.assertRaises(BAD):
                    validate_invitation(encode(raw), [])
        with self.assertRaises(BAD):
            validate_invitation(text.encode().replace(b"D5", b"\xff5", 1), [])


    def test_published_inert_guide_example_matches_api(self):
        from pathlib import Path
        path = Path(__file__).resolve().parents[1] / "docs/relay/DOT_ONBOARDING.md"
        objects = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("{")]
        self.assertEqual(len(objects), 4)
        invitation, ack, input_comment, reply_comment = objects
        self.assertEqual(invitation["candidate"], "D5")
        self.assertEqual(validate_invitation(invitation, []), invitation)
        result = correlate_enrollment(invitation, ack, expected_work_base="b"*40,
            observed_input=input_comment, observed_reply=reply_comment,
            as_of="2000-01-01T10:02:00Z", high_water="2000-01-01T10:00:00Z",
            history=[], prior_outcome="pending")
        self.assertEqual(result["status"], "correlated")
        self.assertEqual(len(result["history"]), 1)
        self.assert_safe_flags(result)


if __name__ == "__main__":
    unittest.main()
