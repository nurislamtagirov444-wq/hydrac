"""Offline durable operator UI queue contract; synthetic data, no I/O beyond SQLite."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
from pathlib import Path
import sqlite3
import tempfile
import unittest

from ssfx.google_queue import GoogleQueue, QueueError
from ssfx.google_ui_receipt import validate_ui_preflight


def digest(s):
    return hashlib.sha256(s.encode("ascii")).hexdigest()


class GoogleUIQueueTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "queue.sqlite3"
        self.q = GoogleQueue(self.path)
        self.route = dict(provider="studio_ui", account="synthetic-ui",
                          model="gemini-4-neon", effort="xhigh")
        self.cap = {**self.route, "catalog_revision": "v1"}
        self.nonce = "a" * 32
        self.limits = dict(requests_per_minute=30, max_inflight=1,
                           max_calls=2, max_units=10)
        self.q.configure(self.route["account"], **self.limits)

    def plan(self, rid="ui-1", nonce=None):
        nonce = self.nonce if nonce is None else nonce
        return validate_ui_preflight(
            request_id=rid, source="studio_ui", requested_model="gemini-4-neon",
            requested_effort="xhigh", observed_model="gemini-4-neon",
            observed_effort_label="Extra High", no_api_key_selected=True,
            expected_nonce_sha256=digest(nonce), payload_sha256=digest("fixture:" + nonce),
            policy="ui_observed", ui_observation_authorized=True,
        )

    def allow(self):
        self.q.authorize_ui(self.route["account"], owner_authorized=True)

    def enqueue(self, plan=None, route=None, units=5):
        return self.q.enqueue_ui(plan or self.plan(), route or self.route,
                                 reserve_units=units, catalog_revision="v1")

    def claim(self, plan=None, cap=None, payload=None):
        plan = plan or self.plan()
        return self.q.claim_ui(plan.request_id, cap or self.cap, plan,
                               confirmed_payload_sha256=payload or plan.payload_sha256)

    def rejected(self, code, fn, *args, **kwargs):
        with self.assertRaises(QueueError) as cx:
            fn(*args, **kwargs)
        self.assertEqual(cx.exception.code, code)

    def test_ui_opt_in_is_separate_and_generic_lane_cannot_bypass(self):
        self.rejected("ui_observation_not_authorized", self.enqueue)
        self.rejected("operator_confirmation_required", self.q.authorize_ui,
                      self.route["account"], owner_authorized=1)
        self.allow()
        for mode in ("fixture", "request_config_verified", "strict_attested"):
            self.rejected("ui_mode_required", self.q.enqueue, "generic", self.route,
                          self.plan().payload_sha256, reserve_units=5,
                          catalog_revision="v1", mode=mode)
        self.rejected("invalid_mode", self.q.enqueue, "generic", self.route,
                      self.plan().payload_sha256, reserve_units=5,
                      catalog_revision="v1", mode="ui_observed")
        self.enqueue()
        self.rejected("ui_mode_required", self.q.claim, "ui-1", self.cap)
        ticket = self.claim()
        self.assertEqual(ticket["state"], "dispatching")
        self.assertTrue(ticket["operator_ui_only"])
        self.rejected("ui_mode_required", self.q.finish, "ui-1", ticket["lease"],
                      outcome="received")
        strict = {**self.route, "provider": "google_fixture"}
        self.q.enqueue("strict", strict, "a"*64, reserve_units=5, catalog_revision="v1")
        self.rejected("independent_attestation_unavailable", self.q.claim, "strict",
                      {**strict, "catalog_revision": "v1"})

    def test_known_ui_aliases_cannot_enter_config_only_lane(self):
        self.q.configure("synthetic-config", allow_config_only=True, **self.limits)
        legacy = {**self.route, "account": "synthetic-config"}
        for alias in ("studio_ui", "aistudio", "AI-Studio", "ai_studio_ui", "aninexus_ui",
                      "gemini_ui", "gemini_apps", "Gemini-Web", "google-ai-studio",
                      "Google.AI.Studio", "GOOGLE_AI_STUDIO"):
            with self.subTest(alias=alias):
                self.rejected("ui_mode_required", self.q.enqueue, "generic",
                              {**legacy, "provider": alias}, "e"*64, reserve_units=5,
                              catalog_revision="v1", mode="request_config_verified")
        # A previous version may already have reserved a UI alias using a generic route.
        api = {**legacy, "provider": "google"}
        self.q.enqueue("legacy-a", api, "e"*64, reserve_units=5,
                       catalog_revision="v1", mode="request_config_verified")
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE gq_job SET provider='google-ai-studio' WHERE id='legacy-a'")
        self.rejected("ui_mode_required", self.q.claim, "legacy-a",
                      {**api, "provider": "google-ai-studio", "catalog_revision": "v1"})
        # The canonical D2 provider is not blocked.
        self.q.enqueue("legacy-b", api, "f"*64, reserve_units=5,
                       catalog_revision="v1", mode="request_config_verified")
        ticket = self.q.claim("legacy-b", {**api, "catalog_revision": "v1"})
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE gq_job SET provider='Google.AI.Studio' WHERE id='legacy-b'")
        self.rejected("ui_mode_required", self.q.finish, "legacy-b", ticket["lease"],
                      outcome="received")

    def test_revocation_blocks_future_claim_but_preserves_inflight_finalization(self):
        self.allow()
        self.enqueue()
        self.q.revoke_ui(self.route["account"])
        self.assertEqual(self.q.get("ui-1")["state"], "queued")
        self.rejected("ui_observation_not_authorized", self.claim)
        self.rejected("ui_observation_not_authorized", self.enqueue)
        self.allow()
        lease = self.claim()["lease"]
        self.q.revoke_ui(self.route["account"])
        self.assertEqual(self.q.finish_ui("ui-1", lease, outcome="received",
                         response_present=True, observed_nonce=self.nonce)["state"],
                         "received_ui_observed")
        self.rejected("ui_observation_not_authorized", self.enqueue,
                      self.plan("ui-other", "b"*32))

    def test_host_recheck_binds_account_and_rejects_revoked_ui_reservation(self):
        self.allow()
        plan = self.plan()
        self.enqueue(plan)
        lease = self.claim(plan)["lease"]

        def recheck(**changes):
            args = dict(capabilities=self.cap, config=plan,
                        observed_account=self.route["account"],
                        confirmed_payload_sha256=plan.payload_sha256)
            args.update(changes)
            return self.q.recheck_ui_reservation("ui-1", lease, **args)

        out = recheck()
        self.assertIs(out["local_recheck_passed"], True)
        self.assertIs(out["dispatch_authorized"], False)
        self.assertNotIn("lease", out)
        self.rejected("ui_account_mismatch", recheck, observed_account="other-account")
        self.rejected("capability_mismatch", recheck,
                      capabilities={**self.cap, "catalog_revision": "v2"})
        self.rejected("payload_digest_mismatch", recheck,
                      confirmed_payload_sha256="f"*64)
        self.q.revoke_ui(self.route["account"])
        self.rejected("ui_observation_not_authorized", recheck)
        self.assertEqual(self.q.get("ui-1")["state"], "dispatching")
        # Receipt finalization can record an already-attempted operation even after revocation.
        result = self.q.finish_ui("ui-1", lease, outcome="unknown", response_present=False)
        self.assertEqual(result["state"], "unknown")
        self.assertIsNone(result["runtime_model"])
        self.assertIsNone(result["runtime_effort"])

    def test_plan_and_nonce_are_immutable_unique_across_ids(self):
        self.allow()
        first = self.enqueue()
        self.assertEqual(self.enqueue(), first)
        other = self.plan(nonce="b"*32)
        self.rejected("idempotency_conflict", self.enqueue, other)
        self.rejected("nonce_reused", self.enqueue, self.plan("ui-other"))
        self.rejected("ui_plan_mismatch", self.enqueue,
                      self.plan("different", "c"*32), {**self.route, "effort": "high"})
        self.rejected("ui_plan_mismatch", self.claim, other)
        self.rejected("payload_digest_mismatch", self.claim, payload="f"*64)
        self.rejected("capability_mismatch", self.claim,
                      cap={**self.cap, "catalog_revision": "v2"})
        self.assertEqual(self.q.get("ui-1")["state"], "queued")
        self.assertIsNone(self.q.get("ui-1")["claimed_at"])

    def test_exact_ui_response_never_becomes_attestation(self):
        self.allow()
        self.enqueue()
        lease = self.claim()["lease"]
        self.rejected("invalid_lease", self.q.finish_ui, "ui-1", "f"*64,
                      outcome="received", response_present=True, observed_nonce=self.nonce)
        out = self.q.finish_ui("ui-1", lease, outcome="received",
                               response_present=True, observed_nonce=self.nonce)
        self.assertEqual(out["state"], "received_ui_observed")
        self.assertEqual(out["evidence_kind"], "ui_observed")
        self.assertEqual(out["receipt_reason"], "ui_response_observed")
        self.assertIs(out["response_present"], True)
        self.assertIs(out["nonce_match"], True)
        self.assertIsNone(out["reported_model"])
        self.assertIsNone(out["reported_effort"])
        self.assertIsNone(out["runtime_model"])
        self.assertIsNone(out["runtime_effort"])
        for flag in ("model_identity_attested", "applied_effort_verified",
                     "additional_cost_verified", "payload_binding_verified",
                     "verified_live", "retry_allowed"):
            self.assertIs(out[flag], False)
        self.assertEqual(out, GoogleQueue(self.path).get("ui-1"))
        self.assertNotIn("lease", out)
        self.assertNotIn(self.nonce, repr(out))
        with sqlite3.connect(self.path) as db:
            dump = "\n".join(db.iterdump())
        self.assertNotIn(self.nonce, dump)
        self.assertNotIn(lease, dump)
        self.assertNotIn("fixture:" + self.nonce, dump)
        self.rejected("not_queued", self.claim)
        self.rejected("nonce_reused", self.enqueue, self.plan("ui-after"))
        self.rejected("not_dispatching", self.q.finish_ui, "ui-1", lease,
                      outcome="received", response_present=True, observed_nonce=self.nonce)

    def test_parallel_claim_is_single_use_and_shared_budget_is_unchanged(self):
        self.allow()
        self.enqueue()
        def attempt(_):
            try:
                return self.claim()
            except QueueError as exc:
                return exc.code
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(attempt, range(16)))
        tickets = [v for v in outcomes if isinstance(v, dict)]
        self.assertEqual(len(tickets), 1)
        self.assertEqual(outcomes.count("not_queued"), 15)
        self.q.configure("synthetic-fixture", **self.limits)
        fixture = {**self.route, "provider": "google_fixture", "account": "synthetic-fixture"}
        self.q.enqueue("fixture", fixture, "e"*64, reserve_units=5,
                       catalog_revision="v1", mode="fixture")
        fcap = {**fixture, "catalog_revision": "v1"}
        self.rejected("inflight_cap", self.q.claim, "fixture", fcap)
        out = self.q.finish_ui("ui-1", tickets[0]["lease"], outcome="received",
                               response_present=True, observed_nonce="b"*32)
        self.assertEqual(out["state"], "unknown")
        self.assertEqual(out["receipt_reason"], "nonce_mismatch")
        self.rejected("inflight_cap", self.q.claim, "fixture", fcap)
        self.q.settle_unknown("ui-1", provider_settled=True)
        self.assertEqual(self.q.claim("fixture", fcap)["state"], "dispatching")

    def test_lost_lease_recovers_unknown_never_requeues(self):
        self.allow()
        self.enqueue()
        lease = self.claim()["lease"]
        q = GoogleQueue(self.path)
        self.rejected("operator_confirmation_required", q.recover, "ui-1")
        out = q.recover("ui-1", worker_stopped=True)
        self.assertEqual(out["state"], "unknown")
        self.assertEqual(out["receipt_reason"], "submission_outcome_unknown")
        self.assertFalse(out["retry_allowed"])
        self.rejected("not_dispatching", q.finish_ui, "ui-1", lease,
                      outcome="received", response_present=True, observed_nonce=self.nonce)
        other = self.plan("ui-2", "b"*32)
        self.enqueue(other)
        self.rejected("inflight_cap", self.claim, other)
        q.settle_unknown("ui-1", provider_settled=True)
        self.rejected("not_queued", self.claim)
        ticket = self.claim(other)
        self.assertEqual(q.finish_ui("ui-2", ticket["lease"], outcome="unknown",
                                     response_present=True, observed_nonce="b"*32)["state"],
                         "unknown")
        self.assertFalse(q.get("ui-2")["retry_allowed"])

    def test_additive_schema_migration_preserves_existing_jobs(self):
        fixture = {**self.route, "provider": "google_fixture"}
        self.q.enqueue("legacy", fixture, "e"*64, reserve_units=5,
                       catalog_revision="v1", mode="fixture")
        with sqlite3.connect(self.path) as db:
            db.execute("DROP TABLE gq_ui_plan")
            db.execute("DROP TABLE gq_ui_auth")
        self.q = GoogleQueue(self.path)
        self.assertEqual(self.q.get("legacy")["state"], "queued")
        self.rejected("ui_observation_not_authorized", self.enqueue)
        self.allow()
        self.enqueue()
        self.assertEqual(self.claim()["state"], "dispatching")


if __name__ == "__main__":
    unittest.main()
