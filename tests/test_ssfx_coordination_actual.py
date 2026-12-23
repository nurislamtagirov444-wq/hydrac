"""Read-only integration tests on the pinned COORD-01 manifest and public
post-result transport metadata (not original ACKs, identity, wake or live calls).

The receipt dictionaries below are normalized offline fixtures transcribed
from the actual public comments on PR4. Expectations/times/receipt IDs are
caller-supplied observations. No comment bodies are executed or fetched here.
"""
import copy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import unittest

from ssfx.coordination_round import (
    RoundError, parse_document, validate_ack, validate_manifest,
)
from ssfx.coordination_view import project_coordination


PROJECT = "nurislamtagirov444-wq/hydrac"
SOURCE = "f1af3cd587b5f124a3b012029c7eca3a2ed49e14"
WORK = "744da1fc19370901cefb7403883159bba12ab926"
MANIFEST_BLOB = "0c3ead1c92702fb26acc249365509a9f0a1fc8db"
MANIFEST_PATH = Path(__file__).resolve().parents[1] / "coordination/coordination-round.json"
DEADLINE = "2026-12-23T21:00:00Z"

# Pinned original event and newly issued post-result challenge. This is a
# separate expectation for transport confirmation, not original acceptance.
ISSUED = {
    "D2": ("a-D2-COORD01-20261223-2029", "D2-COORD-PIN-2034", 3),
    "D3": ("a-D3-COORD01-20261223-2029", "D3-COORD-PIN-2034", 2),
    "D4": ("a-D4-COORD01-20261223-2029", "D4-COORD-PIN-2034", 9),
}
# Actual public PR4 comment IDs and externally observed creation timestamps.
OBSERVED = {
    "D2": ("8007936181", "2026-12-23T20:36:15Z"),
    "D3": ("8007920205", "2026-12-23T20:35:43Z"),
    "D4": ("8007910669", "2026-12-23T20:35:25Z"),
}

# Normalized metadata from the observed public messages. "ack" denotes only
# the newly issued challenge's transport response; original delivery is NOT
# retroactively made strict. IDs remain protocol IDs, not account identities.
RECEIPTS = (
    {
        "id": "8007936181", "event": "a-D2-COORD01-20261223-2029",
        "challenge": "D2-COORD-PIN-2034", "base": SOURCE, "work_base": WORK,
        "participant": "D2", "mailbox": 3, "reply_pr": 4, "outcome": "ack",
    },
    {
        "id": "8007920205", "event": "a-D3-COORD01-20261223-2029",
        "challenge": "D3-COORD-PIN-2034", "base": SOURCE, "work_base": WORK,
        "participant": "D3", "mailbox": 2, "reply_pr": 4, "outcome": "ack",
    },
    {
        "id": "8007910669", "event": "a-D4-COORD01-20261223-2029",
        "challenge": "D4-COORD-PIN-2034", "base": SOURCE, "work_base": WORK,
        "participant": "D4", "mailbox": 9, "reply_pr": 4, "outcome": "ack",
    },
)


def unix_time(text):
    return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())


def expectation(seat, *, seen=None, prior="pending"):
    event, challenge, _ = ISSUED[seat]
    _, created = OBSERVED[seat]
    return {
        "expected_base": SOURCE, "expected_work_base": WORK,
        "expected_event": event, "expected_challenge": challenge,
        "participant": seat, "observed_project": PROJECT, "observed_pr": 4,
        "deadline": unix_time(DEADLINE), "now": unix_time(created),
        "seen": {} if seen is None else seen, "prior_outcome": prior,
    }


class ActualCoordinationMetadataTests(unittest.TestCase):
    def setUp(self):
        raw = MANIFEST_PATH.read_bytes()
        # Git blob object hash verifies the exact committed file bytes locally;
        # it is not an authentication, freshness or independent identity proof.
        object_hash = hashlib.sha1(
            ("blob %d\0" % len(raw)).encode("ascii") + raw, usedforsecurity=False,
        ).hexdigest()
        self.assertEqual(object_hash, MANIFEST_BLOB)
        self.manifest = parse_document(raw)

    def assert_passive(self, result):
        for flag in ("dispatch", "authority", "identity_attested",
                     "wake_verified", "retry_allowed"):
            self.assertIs(result[flag], False, flag)

    def assert_rejection(self, expected, receipt, args):
        with self.assertRaises(RoundError) as caught:
            validate_ack(self.manifest, receipt, **args)
        self.assertEqual(caught.exception.code, expected)

    def test_pinned_manifest_is_nine_logical_seats_not_worker_count(self):
        before = copy.deepcopy(self.manifest)
        result = validate_manifest(self.manifest, expected_base=SOURCE)
        self.assertEqual((result["participant_count"], result["assignment_count"]), (9, 3))
        self.assertEqual(set(result["participants"]),
                         {"D1", "D2", "D3", "D4", "G1", "G2", "G3", "G4", "G5"})
        self.assertEqual(result["weights"], {"D1": 20, "D2": 40, "D3": 20, "D4": 20})
        self.assertEqual([result["participants"][x]["mailbox"] for x in
                          ("D1", "D2", "D3", "D4", "G1", "G2", "G3", "G4", "G5")],
                         [4, 3, 2, 9, 10, 11, 14, 13, 12])
        self.assertEqual(self.manifest["policy"]["sk"], "AI Studio only; separate authorization and quotas")
        self.assertEqual(self.manifest["policy"]["g6"], "reserved_not_active")
        self.assertEqual(self.manifest["policy"]["gemini_ordinary"], "excluded")
        self.assert_passive(result)
        self.assertEqual(before, self.manifest)

    def test_actual_post_result_samples_match_transport_only(self):
        seen = {}
        original = copy.deepcopy(self.manifest)
        # Replay observations chronologically, supplying independent expectation.
        for receipt in reversed(RECEIPTS):
            seat = receipt["participant"]
            event, _, mailbox = ISSUED[seat]
            external_id, _ = OBSERVED[seat]
            self.assertEqual(receipt["id"], external_id)
            args = expectation(seat, seen=seen)
            self.assertLess(args["now"], args["deadline"])
            previous_ledger = copy.deepcopy(seen)
            with self.subTest(seat=seat):
                result = validate_ack(self.manifest, receipt, **args)
                self.assertEqual((result["status"], result["reason"]), ("correlated", "matched"))
                self.assertEqual(result["evidence_kind"], "transport_only")
                self.assertEqual(result["participant"], seat)
                self.assertEqual((result["event"], result["mailbox"], result["reply_pr"]),
                                 (event, mailbox, 4))
                self.assertEqual((result["base"], result["work_base"]), (SOURCE, WORK))
                self.assertEqual(result["receipt_id"], external_id)
                self.assertRegex(result["fingerprint"], r"^[0-9a-f]{64}$")
                self.assert_passive(result)
                self.assertEqual(seen, previous_ledger)
                self.assertNotIn("challenge", result)
                self.assertNotIn("author", result)
                # The caller owns persistence and uniqueness; this is only an
                # offline sequential model, not an atomic production transaction.
                seen[event] = {"id": external_id, "fingerprint": result["fingerprint"]}
        self.assertEqual(len(seen), 3)
        self.assertEqual(len({record["id"] for record in seen.values()}), 3)
        self.assertEqual(self.manifest, original)

    def test_persisted_replay_conflict_and_reused_id_rejected(self):
        first, second = RECEIPTS[:2]
        result = validate_ack(self.manifest, first, **expectation("D2"))
        ledger = json.loads(json.dumps({
            first["event"]: {"id": first["id"], "fingerprint": result["fingerprint"]},
        }))
        before = copy.deepcopy(ledger)
        self.assert_rejection("duplicate", first, expectation("D2", seen=ledger))
        self.assert_rejection("conflict", dict(first, id=second["id"]),
                              expectation("D2", seen=ledger))
        self.assert_rejection("conflict", dict(second, id=first["id"]),
                              expectation("D3", seen=ledger))
        self.assertEqual(ledger, before)

    def test_original_delivery_cannot_be_upgraded_using_missing_or_wrong_pin(self):
        for receipt in RECEIPTS:
            seat = receipt["participant"]
            with self.subTest(seat=seat):
                source_only = dict(receipt)
                del source_only["work_base"]
                self.assert_rejection("ack_schema", source_only, expectation(seat))
                self.assert_rejection("ack_work_base", dict(receipt, work_base=SOURCE),
                                      expectation(seat))
                self.assert_rejection("expected_work_base", receipt,
                                      dict(expectation(seat), expected_work_base=SOURCE))
                self.assert_rejection("ack_challenge",
                                      dict(receipt, challenge="original-without-issued-challenge"),
                                      expectation(seat))
                self.assert_rejection("observed_pr", receipt,
                                      dict(expectation(seat), observed_pr=receipt["mailbox"]))

    def test_unknown_and_late_receipts_do_not_create_retry_authority(self):
        for receipt in RECEIPTS:
            seat = receipt["participant"]
            variants = (
                ("unknown", receipt, expectation(seat, prior="unknown")),
                ("unknown", dict(receipt, outcome="unknown"), expectation(seat)),
                ("expired", receipt, dict(expectation(seat), now=unix_time(DEADLINE))),
            )
            for reason, sample, args in variants:
                with self.subTest(seat=seat, reason=reason):
                    result = validate_ack(self.manifest, sample, **args)
                    self.assertEqual((result["status"], result["reason"]), ("hold", reason))
                    self.assert_passive(result)

    def test_host_validates_actual_manifest_before_presentation(self):
        with self.assertRaises(ValueError):
            project_coordination(self.manifest, host_validated=False)
        validated = validate_manifest(self.manifest, expected_base=SOURCE)
        self.assert_passive(validated)
        view = project_coordination(
            self.manifest, host_validated=True,
            observed_at="2026-12-23T20:36:15Z", as_of="2026-12-23T20:36:16Z",
        )
        self.assertEqual(view["summary"]["participant_count"], 9)
        self.assertEqual(view["summary"]["historical_roundtrip_count"], 3)
        # G4/G5 have reported current ACK declarations only; post-result Dot
        # samples above do not mutate the pinned historical manifest.
        self.assertEqual(view["summary"]["reported_current_ack_count"], 2)
        self.assertIsNone(view["summary"]["observed_wake_count"])
        self.assertIsNone(view["summary"]["verified_worker_count"])
        self.assertIsNone(view["actual_spawned_workers"])
        for flag in ("dispatch", "authority_granted", "identity_verified", "retry_allowed"):
            self.assertIs(view[flag], False, flag)


if __name__ == "__main__":
    unittest.main()
