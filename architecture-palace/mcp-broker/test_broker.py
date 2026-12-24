import hashlib
import unittest
from unittest.mock import Mock, patch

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

    def _stub_exchange(self, *, poll=True, raw=None):
        rx, tx, worker = Mock(), Mock(), Mock()
        reply = {"id": "op-1", "jsonrpc": "2.0", "result": {
            "isError": False, "content": [{"type": "text", "text": "catalog:manual"}]}}
        rx.poll.return_value = poll
        rx.recv_bytes.return_value = encode(reply) if raw is None else raw
        worker.pid = 42
        worker.is_alive.side_effect = [True, False]
        return rx, tx, worker

    def _assert_cleanup_poison(self, rx, tx, worker):
        b = Broker(DEFAULT_GRANTS)
        with patch.object(b._ctx, "Pipe", return_value=(rx, tx)) as pipe, \
                patch.object(b._ctx, "Process", return_value=worker) as spawn:
            # Even a valid reply must not publish completion after an
            # unverified cleanup. Error details are deliberately private.
            got = self.call(self.catalog, broker=b)
            self.assertEqual((got["stage"], got["reason"], got["fixture_reply_sha256"]),
                             ("unknown", "cleanup-unverified", ""))
            self.assertEqual(got["request_id"], "op-1")
            self.assertNotIn(b"private-cleanup-detail", encode(got))
            # A different request or policy revision must not clear the latch.
            again = request("next-op", "read", {"item": "status"})
            self.assertEqual(self.call(again, broker=b)["reason"], "broker-poisoned")
            rev = b.revoke("fixture-b", "catalog", "read")
            self.assertEqual(self.call(again, broker=b, rev=rev)["reason"], "broker-poisoned")
            pipe.assert_called_once()
            spawn.assert_called_once()
        return got

    def test_kill_failure_is_unknown_and_latches_poison(self):
        rx, tx, worker = self._stub_exchange()
        worker.kill.side_effect = PermissionError("private-cleanup-detail")
        self._assert_cleanup_poison(rx, tx, worker)
        worker.join.assert_called_once_with(timeout=1)
        worker.close.assert_called_once()

    def test_join_failure_is_unknown_and_latches_poison(self):
        rx, tx, worker = self._stub_exchange()
        worker.join.side_effect = OSError("private-cleanup-detail")
        self._assert_cleanup_poison(rx, tx, worker)
        worker.kill.assert_called_once()
        worker.close.assert_called_once()

    def test_close_failures_do_not_prevent_other_cleanup(self):
        for target in ("rx", "tx", "handoff-close", "worker"):
            with self.subTest(target=target):
                rx, tx, worker = self._stub_exchange()
                err = OSError("private-cleanup-detail")
                if target == "rx":
                    rx.close.side_effect = err
                elif target == "tx":
                    # First close hands the pipe to the child; final close fails.
                    tx.close.side_effect = [None, err]
                elif target == "handoff-close":
                    # Even failure at the first (handoff) close is quarantined.
                    tx.close.side_effect = [err, None]
                else:
                    worker.close.side_effect = err
                self._assert_cleanup_poison(rx, tx, worker)
                rx.close.assert_called_once()
                self.assertEqual(tx.close.call_count, 2)
                worker.kill.assert_called_once()
                worker.join.assert_called_once_with(timeout=1)
                worker.close.assert_called_once()

    def test_timeout_and_child_still_alive_holds_broker(self):
        rx, tx, worker = self._stub_exchange(poll=False)
        worker.is_alive.side_effect = [True, True]
        self._assert_cleanup_poison(rx, tx, worker)
        worker.kill.assert_called_once()
        worker.join.assert_called_once_with(timeout=1)
        worker.close.assert_not_called()

    def test_malformed_reply_with_unknown_child_state_holds_broker(self):
        rx, tx, worker = self._stub_exchange(raw=b"bad-JSON")
        worker.is_alive.side_effect = [True, OSError("private-cleanup-detail")]
        self._assert_cleanup_poison(rx, tx, worker)
        worker.join.assert_called_once_with(timeout=1)
        worker.close.assert_not_called()

    def test_launch_failure_without_known_pid_holds_broker(self):
        rx, tx, worker = self._stub_exchange()
        worker.pid = None
        worker.start.side_effect = OSError("private-cleanup-detail")
        self._assert_cleanup_poison(rx, tx, worker)
        worker.start.assert_called_once()

    def test_healthy_cleanup_keeps_unknown_but_does_not_poison(self):
        b = Broker(DEFAULT_GRANTS)
        rx, tx, worker = self._stub_exchange(poll=False)
        with patch.object(b._ctx, "Pipe", return_value=(rx, tx)), \
                patch.object(b._ctx, "Process", return_value=worker):
            out = self.call(self.catalog, broker=b)
        self.assertEqual((out["stage"], out["reason"]), ("unknown", "timeout"))
        worker.kill.assert_called_once()
        worker.join.assert_called_once_with(timeout=1)
        worker.close.assert_called_once()
        # This is a separate, independent operation, not a retry.
        fresh = request("independent", "read", {"item": "status"})
        self.assertEqual(self.call(fresh, broker=b)["stage"], "completed")


if __name__ == "__main__":
    unittest.main()
