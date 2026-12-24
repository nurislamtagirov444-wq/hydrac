"""Fixture-only reference model, NOT conformance tests for a real Relay.

Enumerates sequential histories with an atomic recipient and a single authority.
No production imports, DB, network, accounts, provider, or dispatch. send() only
creates an in-memory tuple. Crash cuts model a committed boundary, not a disk
or consensus failure. The restore flag is an OUTSIDE entry point/assumption:
a process booting a silently rewound disk cannot discover that from this model.
"""
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, fields, replace
from itertools import permutations, product
import unittest


@dataclass(frozen=True)
class Intent:
    # approval_id is owner assigned; not derived from a request, task or channel.
    project: str = "fixture-project"
    owner_action: str = "fixture-action"
    recipient: str = "worker-A"
    route: str = "fixture-atomic-recipient"
    scope: str = "fixture-queue"
    spec: str = "v1"
    criteria: str = "criteria-A"
    payload_digest: str = "fixture-digest-A"
    budget: int = 3


def release_reason(c, e, n, l, x):
    if x:
        return None
    if c and e and not n:
        return "completed"
    if n and l and not c:
        return "never-started"
    return None


class World:
    """One already approved owner action; not an API or an authorization system."""

    def __init__(self):
        self.approval = "approval-A"
        self.intent = Intent()
        self.task = None
        self.generation = 1
        self.lease_seq = 0
        self.lease = None
        self.paused = False
        self.restore_only = False
        self.frozen = False
        self.armed = False
        self.held = False
        self.spent = 0
        self.winner_ticket = None  # volatile: never reconstructed after a crash
        self.sent = 0
        self.starts = 0
        self.releases = 0
        self.facts = set()

    def submit(self, approval, intent, request_id):
        # A fresh request ID can find the canonical task but cannot mint a grant.
        if approval != self.approval or intent != self.intent:
            return None
        if self.task is None:
            if not self.open:
                return None
            self.task = "canonical:" + request_id
        return self.task

    @property
    def open(self):
        return not (self.paused or self.restore_only or self.frozen)

    def claim(self, worker):
        if not (self.task and self.open) or self.lease or self.armed:
            return None
        self.lease_seq += 1
        self.lease = (worker, self.lease_seq, self.generation)
        self.held = True
        return self.lease

    def current(self, lease):
        return bool(self.open and lease and lease == self.lease
                    and lease[-1] == self.generation and self.held)

    def expire(self):
        self.lease = None
        if not self.armed:
            self.held = False

    def arm(self, lease, *, commit=True):
        if not self.current(lease) or self.armed or not commit:
            return False
        # One indivisible model step. DB tests must establish actual atomicity.
        self.spent += self.intent.budget
        self.armed = True
        self.winner_ticket = (self.approval, lease)
        return True

    def send(self):
        packet, self.winner_ticket = self.winner_ticket, None
        if packet is not None and self.current(packet[1]):
            self.sent += 1
            return packet
        return None

    def receive(self, packet):
        # A single indivisible *fixture recipient* transition, not just
        # a sender-side dedupe row followed by an unguarded provider call.
        if (packet and packet[0] == self.approval and self.armed
                and self.current(packet[1]) and not self.starts):
            self.starts += 1
            return True
        return False

    def crash(self):
        self.winner_ticket = None  # on-disk fields unchanged

    def pause(self):
        self.paused = True
        self.generation += 1

    def resume_normal(self):
        if self.restore_only or self.frozen:
            return False
        self.paused = False
        return True

    def restore(self):
        # Called by the protected restore entry point, not copied from the DB.
        self.restore_only = True
        self.pause()
        self.crash()

    def receipt_batch(self, letters):
        # Input is an already validated, independently bound set of facts.
        # Authentication and evidence finality cannot be proved by this oracle.
        if not self.armed:
            return
        self.facts.update(letters)
        if "X" in self.facts or {"C", "N"} <= self.facts:
            self.frozen = True  # includes contradictory facts after prior close
        reason = release_reason(*[letter in self.facts for letter in "CENLX"])
        if reason and self.held and not self.frozen:
            self.held = False
            self.releases += 1


def fixture():
    w = World()
    w.submit(w.approval, w.intent, "request-1")
    return w


class ReferenceModelOnly(unittest.TestCase):
    def test_one_approval_one_immutable_intent_not_idempotency_key(self):
        w = fixture()
        first = w.task
        for field in fields(w.intent):
            with self.subTest(field=field.name):
                alt = 4 if field.name == "budget" else "different"
                bad = replace(w.intent, **{field.name: alt})
                self.assertIsNone(w.submit(w.approval, bad, "other"))
                self.assertEqual(w.task, first)
        token = w.claim("A")
        self.assertTrue(w.arm(token))
        self.assertIsNone(w.submit("alias-grant", w.intent, "other"))
        self.assertEqual(w.submit(w.approval, w.intent, "other"), first)
        self.assertIsNone(w.claim("B"))
        self.assertFalse(w.arm(token))
        self.assertEqual(w.spent, 3)

    def test_sixty_orders_two_claims_two_delivery_copies_pause(self):
        outcomes = Counter()
        for seq in permutations(("A", "B", "arm", "copy1", "copy2", "pause")):
            if not (seq.index("A") < seq.index("arm")
                    < min(seq.index("copy1"), seq.index("copy2"))):
                continue
            w = fixture()
            leases, packet = {}, None
            for event in seq:
                if event in ("A", "B"):
                    leases[event] = w.claim(event)
                elif event == "arm":
                    if w.arm(leases.get("A")):
                        packet = w.send()
                elif event == "pause":
                    w.pause()
                else:
                    w.receive(packet)
                self.assertLessEqual(w.starts, w.sent, seq)
                self.assertLessEqual(w.sent, int(w.armed), seq)
                self.assertLessEqual(sum(map(bool, leases.values())), 1, seq)
            self.assertEqual(w.spent, 3 * int(w.armed), seq)
            outcomes[w.armed, w.starts] += 1
        self.assertEqual(outcomes, {(False, 0): 30, (True, 0): 10, (True, 1): 20})

    def test_all_32_evidence_snapshots_release_four_only(self):
        # Independently tabulated exact accepted rows (bit order C,E,N,L,X).
        expected = {"11000": "completed", "11010": "completed",
                    "00110": "never-started", "01110": "never-started"}
        for row in product((False, True), repeat=5):
            bits = "".join(str(int(v)) for v in row)
            with self.subTest(bits=bits):
                self.assertEqual(release_reason(*row), expected.get(bits))
                w = fixture()
                lease = w.claim("A")
                self.assertTrue(w.arm(lease))
                facts = [key for key, present in zip("CENLX", row) if present]
                for _ in range(2):
                    w.receipt_batch(facts)
                self.assertEqual(w.held, bits not in expected)
                self.assertEqual(w.releases, int(bits in expected))
                self.assertEqual(w.spent, 3)
                self.assertFalse(w.arm(lease))

    def test_unknown_transitions_never_replay_or_free_on_expiry(self):
        w = fixture()
        lease = w.claim("A")
        self.assertTrue(w.arm(lease))
        w.crash()
        w.expire()
        w.pause()
        self.assertTrue(w.resume_normal())
        for _ in range(3):
            self.assertIsNone(w.send())
            self.assertIsNone(w.claim("A"))
            self.assertFalse(w.arm(lease))
        w.receipt_batch("C")  # no proof that children stopped
        self.assertTrue(w.held)
        self.assertEqual((w.sent, w.starts, w.spent), (0, 0, 3))

    def test_old_lease_after_prearm_expiry_and_pause_resume(self):
        w = fixture()
        a = w.claim("A")
        w.expire()
        b = w.claim("B")
        self.assertNotEqual(a, b)
        self.assertFalse(w.arm(a))
        self.assertTrue(w.arm(b))
        packet = w.send()
        w.pause()
        self.assertTrue(w.resume_normal())
        self.assertFalse(w.receive(packet))
        self.assertTrue(w.held)
        self.assertEqual((w.starts, w.spent), (0, 3))

    def test_crash_cuts_separate_packet_in_flight_from_auto_replay(self):
        # For a packet already emitted, delivery or loss is possible, but the
        # recovered coordinator never constructs a second command.
        for cut in ("before_commit", "after_commit", "in_flight", "after_start"):
            for deliver_inflight in (False, True):
                with self.subTest(cut=cut, delivery=deliver_inflight):
                    w = fixture()
                    lease = w.claim("A")
                    packet = None
                    if cut == "before_commit":
                        self.assertFalse(w.arm(lease, commit=False))
                    else:
                        self.assertTrue(w.arm(lease))
                    if cut in ("in_flight", "after_start"):
                        packet = w.send()
                    if cut == "after_start":
                        self.assertTrue(w.receive(packet))
                    w.crash()
                    self.assertIsNone(w.send())
                    if deliver_inflight:
                        w.receive(packet)
                        w.receive(packet)
                    expected = cut == "after_start" or (cut == "in_flight" and deliver_inflight)
                    self.assertEqual(w.starts, int(expected))
                    self.assertEqual(w.spent, 3 * (cut != "before_commit"))
                    self.assertEqual(w.sent, int(cut in ("in_flight", "after_start")))
                    if w.armed:
                        self.assertFalse(w.arm(lease))
                        self.assertTrue(w.held)

    def test_stale_backup_alone_never_reopens_admission(self):
        live = fixture()
        old = live.claim("A")
        backup = deepcopy(live)  # all mutable local data predates arm
        self.assertTrue(live.arm(old))
        delayed = live.send()
        backup.restore()
        self.assertFalse(backup.resume_normal())
        backup.expire()
        self.assertIsNone(backup.claim("B"))
        self.assertFalse(backup.arm(old))
        self.assertFalse(backup.receive(delayed))
        self.assertEqual(backup.starts, 0)
        # This is not a replay of a distributed log or proof that an old leader
        # has stopped. No mechanism to clear restore_only is modeled here.

    def test_proven_nonexecution_fences_unsent_and_delayed_packet(self):
        for emit_before_receipt in (False, True):
            with self.subTest(emit=emit_before_receipt):
                w = fixture()
                self.assertTrue(w.arm(w.claim("A")))
                packet = w.send() if emit_before_receipt else None
                w.receipt_batch("NL")
                self.assertFalse(w.held)
                self.assertIsNone(w.send())
                self.assertFalse(w.receive(packet))
                self.assertEqual((w.starts, w.releases, w.spent), (0, 1, 3))

    def test_contradiction_after_release_freezes_next_admission(self):
        w = fixture()
        self.assertTrue(w.arm(w.claim("A")))
        w.receipt_batch("CE")
        self.assertEqual(w.releases, 1)
        w.receipt_batch("N")
        self.assertTrue(w.frozen)
        self.assertFalse(w.open)
        self.assertFalse(w.resume_normal())
        self.assertEqual((w.releases, w.spent), (1, 3))


if __name__ == "__main__":
    unittest.main()
