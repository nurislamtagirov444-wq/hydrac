"""Offline contract tests. No network, OAuth, account tokens or monkey-patched providers."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from ssfx.google_queue import GoogleQueue, QueueError


class GoogleQueueTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "ledger.sqlite3"
        self.q = GoogleQueue(self.path)
        self.r = dict(provider="google_fixture", account="acctA", model="models/demo", effort="HIGH")
        self.digest = "a" * 64
        self.limits = dict(requests_per_minute=30, max_inflight=4, max_calls=20, max_units=500)
        self.cap = {**self.r, "catalog_revision": "v1"}

    def cfg(self, alias="acctA", **kwargs):
        self.q.configure(alias, **{**self.limits, **kwargs})

    def add(self, rid="r1", mode="fixture", route=None, digest=None, units=5, rev="v1"):
        return self.q.enqueue(rid, route if route is not None else self.r,
                              self.digest if digest is None else digest,
                              reserve_units=units, catalog_revision=rev, mode=mode)

    def rejected(self, code, fn, *args, **kwargs):
        with self.assertRaises(QueueError) as cx:
            fn(*args, **kwargs)
        self.assertEqual(cx.exception.code, code)

    def test_strict_is_default_even_if_config_allowed(self):
        self.cfg(allow_config_only=True, max_calls=1)
        result = self.q.enqueue("S", self.r, self.digest, reserve_units=5, catalog_revision="v1")
        self.assertEqual(result["mode"], "strict_attested")
        self.rejected("invalid_capability", self.q.claim, "S", {**self.cap, "verified": True})
        self.rejected("independent_attestation_unavailable", self.q.claim, "S", self.cap)
        self.assertIsNone(self.q.get("S")["claimed_at"])
        self.assertEqual(GoogleQueue(self.path).get("S")["state"], "queued")
        self.add()
        self.assertEqual(self.q.claim("r1", self.cap)["state"], "dispatching")

    def test_config_opt_in_and_receipt(self):
        self.cfg()
        self.rejected("config_only_not_authorized", self.add, mode="request_config_verified")
        self.cfg("acctB", allow_config_only=True)
        r = {**self.r, "account": "acctB"}
        cap = {**r, "catalog_revision": "v1"}
        self.add(route=r, mode="request_config_verified")
        for field, value in (("account","acctA"), ("model","models/other"), ("effort","high"),
                             ("provider","google_other"), ("catalog_revision","v2")):
            with self.subTest(field=field):
                self.rejected("capability_mismatch", self.q.claim, "r1", {**cap, field:value})
        lease = self.q.claim("r1", cap)["lease"]
        out = self.q.finish("r1", lease, outcome="received", reported_model=r["model"], reported_effort=r["effort"])
        self.assertEqual((out["state"], out["reported_model"], out["reported_effort"]),
                         ("received_unattested", "models/demo", "HIGH"))
        self.assertFalse(out["fixture"])
        self.assertFalse(out["applied_effort_verified"])
        self.assertFalse(out["model_identity_attested"])
        self.add("no-report", route=r, mode="request_config_verified")
        lease = self.q.claim("no-report", cap)["lease"]
        out = self.q.finish("no-report", lease, outcome="received")
        self.assertIsNone(out["reported_model"])
        self.assertIsNone(out["reported_effort"])
        self.assertEqual(out["state"], "received_unattested")

    def test_non_received_outcome_cannot_claim_provider_report(self):
        self.cfg(allow_config_only=True)
        for i, outcome in enumerate(("known_failure", "unknown")):
            rid = "not-received-" + str(i)
            self.add(rid, mode="request_config_verified")
            lease = self.q.claim(rid, self.cap)["lease"]
            for metadata in ({"reported_model": self.r["model"]},
                             {"reported_effort": self.r["effort"]},
                             {"reported_model": self.r["model"],
                              "reported_effort": self.r["effort"]}):
                with self.subTest(outcome=outcome, metadata=metadata):
                    self.rejected("metadata_without_response", self.q.finish, rid, lease,
                                  outcome=outcome, **metadata)
                    prior = self.q.get(rid)
                    self.assertEqual(prior["state"], "dispatching")
                    self.assertIsNone(prior["reported_model"])
                    self.assertIsNone(prior["reported_effort"])
            result = self.q.finish(rid, lease, outcome=outcome)
            self.assertEqual(result["state"], outcome)
            self.assertIsNone(result["reported_model"])
            self.assertIsNone(result["reported_effort"])

    def test_legacy_nonreceived_provider_metadata_is_hidden_without_migration(self):
        self.cfg(allow_config_only=True)
        for i, state in enumerate(("known_failure", "unknown", "unknown_closed")):
            rid = "legacy-not-received-" + str(i)
            self.add(rid, mode="request_config_verified")
            lease = self.q.claim(rid, self.cap)["lease"]
            self.q.finish(rid, lease,
                          outcome="unknown" if state == "unknown_closed" else state)
            if state == "unknown_closed":
                self.q.settle_unknown(rid, provider_settled=True)
            # Simulate the historical bug in a synthetic local DB only.
            with sqlite3.connect(self.path) as db:
                db.execute("UPDATE gq_job SET reported_model=?,reported_effort=? WHERE id=?",
                           (self.r["model"], self.r["effort"], rid))
            reopened = GoogleQueue(self.path)
            out = reopened.get(rid)
            self.assertEqual(out["state"], state)
            self.assertIsNone(out["reported_model"])
            self.assertIsNone(out["reported_effort"])
            if state == "unknown":
                settled = reopened.settle_unknown(rid, provider_settled=True)
                self.assertEqual(settled["state"], "unknown_closed")
                self.assertIsNone(settled["reported_model"])
                self.assertIsNone(settled["reported_effort"])
            with sqlite3.connect(self.path) as db:
                retained = db.execute("SELECT reported_model,reported_effort FROM gq_job WHERE id=?",
                                      (rid,)).fetchone()
            self.assertEqual(retained, (self.r["model"], self.r["effort"]))

    def test_request_identity_is_durable_and_immutable(self):
        self.cfg(allow_config_only=True)
        self.cfg("acctB")
        old = self.add()
        self.assertEqual(self.add(), old)
        changes = (dict(route={**self.r, "account":"acctB"}), dict(route={**self.r, "effort":"LOW"}),
                   dict(route={**self.r, "model":"models/other"}), dict(route={**self.r, "provider":"other"}),
                   dict(digest="b"*64), dict(units=6), dict(rev="v2"), dict(mode="strict_attested"))
        for change in changes:
            with self.subTest(change=change):
                self.rejected("idempotency_conflict", self.add, **change)
        ticket = self.q.claim("r1", self.cap)
        out = self.q.finish("r1", ticket["lease"], outcome="received", reported_model="models/other")
        self.assertEqual(out["state"], "report_mismatch")
        self.assertEqual(out["route"], self.r)
        self.assertEqual(out["reported_model"], "models/other")
        self.assertEqual(self.add(), GoogleQueue(self.path).get("r1"))
        self.rejected("not_queued", self.q.claim, "r1", self.cap)

    def test_parallel_claim_is_single_use_across_connections(self):
        self.cfg()
        self.add()
        def attempt(_):
            try:
                return self.q.claim("r1", self.cap)
            except QueueError as exc:
                return exc.code
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(attempt, range(16)))
        tickets = [v for v in outcomes if isinstance(v, dict)]
        self.assertEqual(len(tickets), 1)
        self.assertEqual(outcomes.count("not_queued"), 15)
        self.assertNotIn("lease", self.q.get("r1"))
        self.assertNotIn("lease_digest", self.q.get("r1"))
        self.rejected("invalid_lease", self.q.finish, "r1", "f"*64, outcome="received")
        out = self.q.finish("r1", tickets[0]["lease"], outcome="received")
        self.assertEqual(out["state"], "fixture_received")
        self.assertTrue(out["fixture"])
        self.assertFalse(out["applied_effort_verified"])
        self.assertFalse(out["model_identity_attested"])
        self.rejected("not_dispatching", self.q.finish, "r1", tickets[0]["lease"], outcome="received")

    def test_shared_rate_across_aliases_and_clock_rollback(self):
        self.cfg(requests_per_minute=1)
        self.cfg("acctB", requests_per_minute=1)
        r = {**self.r, "account":"acctB"}
        self.add()
        self.add("r2", route=r)
        cap_b = {**r, "catalog_revision":"v1"}
        with patch("ssfx.google_queue.time.time", return_value=1000):
            lease = self.q.claim("r1", self.cap)["lease"]
            self.q.finish("r1", lease, outcome="known_failure")
        for stamp in (900,1059):
            with patch("ssfx.google_queue.time.time", return_value=stamp):
                self.rejected("rate_cap", self.q.claim, "r2", cap_b)
        with patch("ssfx.google_queue.time.time", return_value=1060):
            self.assertEqual(self.q.claim("r2", cap_b)["claimed_at"], 1060)
        self.rejected("account_policy_conflict", self.cfg, "acctB", quota_group="new")
        self.rejected("budget_policy_conflict", self.cfg, requests_per_minute=2)

    def test_unknown_recovery_requires_confirmation_and_holds_quota(self):
        self.cfg(max_inflight=1, max_units=10, max_calls=2)
        for rid in ("r1","r2","r3"):
            self.add(rid)
        ticket = self.q.claim("r1", self.cap)
        self.rejected("inflight_cap", self.q.claim, "r2", self.cap)
        reopened = GoogleQueue(self.path)
        self.rejected("operator_confirmation_required", reopened.recover, "r1")
        self.assertEqual(reopened.recover("r1", worker_stopped=True)["state"], "unknown")
        self.rejected("not_dispatching", reopened.finish, "r1", ticket["lease"], outcome="received")
        self.rejected("inflight_cap", self.q.claim, "r2", self.cap)
        self.rejected("operator_confirmation_required", reopened.settle_unknown, "r1")
        self.assertEqual(reopened.settle_unknown("r1", provider_settled=True)["state"], "unknown_closed")
        self.rejected("not_queued", self.q.claim, "r1", self.cap)
        lease = self.q.claim("r2", self.cap)["lease"]
        self.assertEqual(self.q.finish("r2", lease, outcome="unknown")["state"], "unknown")
        self.rejected("call_cap", self.q.claim, "r3", self.cap)

    def test_shared_unit_cap_not_refunded_after_failure(self):
        self.cfg(max_units=5)
        self.cfg("acctB", max_units=5)
        self.add()
        q2 = GoogleQueue(self.path)
        lease = q2.claim("r1", self.cap)["lease"]
        q2.finish("r1", lease, outcome="known_failure")
        r = {**self.r, "account":"acctB"}
        self.add("other", route=r, units=1)
        self.rejected("unit_cap", q2.claim, "other", {**r, "catalog_revision":"v1"})
        self.assertIsNone(q2.get("other")["claimed_at"])

    def test_invalid_inputs_are_not_persisted(self):
        self.rejected("unconfigured_account", self.add)
        self.rejected("invalid_limit", self.cfg, max_calls=True)
        self.rejected("invalid_opt_in", self.cfg, allow_config_only="yes")
        self.cfg()
        for code, values in (("invalid_payload_digest", dict(digest="raw prompt")),
                             ("invalid_limit", dict(units=False)), ("invalid_limit", dict(units=0)),
                             ("invalid_identifier", dict(route={**self.r,"account":"user@example.com"})),
                             ("invalid_model", dict(route={**self.r,"model":"models/../demo"})),
                             ("invalid_route", dict(route={**self.r,"password":"invalid extra field"})),
                             ("invalid_mode", dict(mode="auto"))):
            with self.subTest(code=code):
                self.rejected(code, self.add, **values)
        self.rejected("unknown_request", self.q.get, "r1")


if __name__ == "__main__":
    unittest.main()
