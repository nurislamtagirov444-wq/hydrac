import hashlib
import unittest
from unittest.mock import patch

from broker import Broker, DEFAULT_GRANTS, RECEIPT_LIMIT, REQUEST_LIMIT, encode, request


class BrokerTests(unittest.TestCase):
    def setUp(self):
        self.b = Broker(DEFAULT_GRANTS, timeout_ms=10000)
        self.catalog = request("op-1", "read", {"item": "manual"})
        self.build = request("op-2", "inspect", {"target": "release"})

    def call(self, raw, *, profile="fixture-a", server="catalog", rev=1, broker=None):
        out = (self.b if broker is None else broker).call(profile, server, raw, policy_revision=rev)
        self.assertLessEqual(len(encode(out)), RECEIPT_LIMIT)
        return out

    def test_two_independent_namespaces_and_bound_outputs(self):
        for raw, server, rid, expected in [(self.catalog, "catalog", "op-1", "catalog:manual"),
                                            (self.build, "build", "op-2", "build:release")]:
            with self.subTest(server=server):
                reply = {"jsonrpc": "2.0", "id": rid, "result": {"isError": False,
                         "content": [{"type": "text", "text": expected}]}}
                got = self.call(raw, server=server)
                self.assertEqual(got, {"stage": "completed", "reason": "fixture-result",
                                       "policy_revision": 1, "request_id": rid,
                                       "fixture_reply_sha256": hashlib.sha256(encode(reply)).hexdigest()})

    def test_a_b_a_no_identity_or_route_substitution(self):
        for profile, stage in [("fixture-a", "completed"), ("fixture-b", "denied"),
                               ("fixture-a", "completed")]:
            got = self.call(self.build, profile=profile, server="build")
            self.assertEqual(got["stage"], stage)

    def test_empty_policy_is_default(self):
        self.assertEqual(self.call(self.catalog, broker=Broker())["reason"], "not-granted")

    def test_denials_never_start_worker(self):
        with patch.object(self.b._ctx, "Process") as start:
            for profile, server, raw in [
                ("fixture-a", "catalog", request("w", "write", {"item": "manual"})),
                ("fixture-b", "build", self.build),
                ("fixture-a", "catalog", self.build),
                ("fixture-a", "Catalog", self.catalog),
                ("Fixture-a", "catalog", self.catalog),
                ("fixture-a", "remote", self.catalog),
            ]:
                self.assertEqual(self.call(raw, profile=profile, server=server)["stage"], "denied")
            start.assert_not_called()

    def test_revoke_denies_new_calls_and_old_policy(self):
        self.assertEqual(self.b.revoke("fixture-a", "catalog", "read"), 2)
        self.assertEqual(self.b.revoke("fixture-a", "catalog", "read"), 2)
        self.assertEqual(self.call(self.catalog)["reason"], "stale-policy")
        self.assertEqual(self.call(self.catalog, rev=2)["reason"], "not-granted")
        self.assertEqual(self.call(self.catalog, profile="fixture-b", rev=2)["stage"], "completed")
        self.assertEqual(self.call(self.catalog, rev=True)["reason"], "stale-policy")

    def test_arguments_and_size_fail_closed_without_echo(self):
        for raw in [b"{}", b"[]", b"\xff", b"x" * (REQUEST_LIMIT + 1), self.catalog.decode(),
                    b'{"a":1,"a":2}', self.catalog.replace(b'"item"', b'"item":"manual","item"'),
                    self.catalog.replace(b'"params":', b'"profile":"fixture-a","params":'),
                    request("bad id", "read", {"item": "manual"}),
                    request("op", "read", {}), request("op", "read", {"item": True}),
                    request("op", "read", {"item": {"x": "y"}}),
                    request("op", "read", {"item": "fake-secret"}),
                    request("op", "read", {"item": "manual", "scenario": "timeout"})]:
            with self.subTest(raw=str(raw)[:10]):
                got = self.call(raw)
                self.assertEqual((got["stage"], got["request_id"]), ("denied", ""))
                self.assertNotIn(b"fake-secret", encode(got))

    def test_busy_denial_does_not_queue(self):
        with self.b._slot, patch.object(self.b._ctx, "Process") as start:
            self.assertEqual(self.call(self.catalog)["reason"], "busy")
            start.assert_not_called()

    def test_timeout_unknown_with_single_target_and_no_fallback(self):
        b = Broker(DEFAULT_GRANTS, timeout_ms=40, scenario="timeout")
        with patch.object(b._ctx, "Process", wraps=b._ctx.Process) as spawn:
            got = self.call(self.catalog, broker=b)
            self.assertEqual((got["stage"], got["reason"]), ("unknown", "timeout"))
            self.assertEqual(spawn.call_count, 1)
            self.assertEqual(spawn.call_args.kwargs["args"][1], "catalog")

    def test_missing_oversize_and_mismatched_receipts_are_unknown(self):
        for scenario in ("close", "oversize", "wrong-id"):
            with self.subTest(scenario=scenario):
                b = Broker(DEFAULT_GRANTS, timeout_ms=10000, scenario=scenario)
                out = self.call(self.catalog, broker=b)
                self.assertEqual((out["stage"], out["fixture_reply_sha256"]), ("unknown", ""))

    def test_bad_configuration_is_not_permission(self):
        for grants in [[("fixture-a", "*", "read")], [("fixture-a", "build", "write")],
                       [("fixture-a", "catalog", "read", "all")]]:
            with self.assertRaises(ValueError):
                Broker(grants)
        for n in (False, 0, 10001, "1000"):
            with self.assertRaises(ValueError):
                Broker(timeout_ms=n)


if __name__ == "__main__":
    unittest.main()
