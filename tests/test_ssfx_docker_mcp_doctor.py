"""Synthetic-only contract tests for the Docker MCP doctor; never call Docker."""
import io
import json
import socket
import subprocess
import sys
import urllib.request
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from unittest.mock import patch

from ssfx import docker_mcp_doctor as doctor


def fixture(**updates):
    snapshot = {
        "schema": 1,
        "host_os": "linux",
        "cli": "present",
        "cli_version": "28.1.0",
        "engine": "present",
        "engine_version": "28.1.0",
        "engine_os": "linux",
        "plugin": "present",
        "plugin_version": "v0.12.2",
        "context": "local_owner_approved",
    }
    snapshot.update(updates)
    return snapshot


def wire(value):
    return json.dumps(value, separators=(",", ":")).encode("utf-8")


class DockerMcpDoctorTests(unittest.TestCase):
    def assert_gated(self, report):
        self.assertEqual(report["status_scope"], "local_prerequisites_only")
        self.assertIs(report["compatibility_verified"], False)
        self.assertEqual(report["gateway_status"], "blocked")
        self.assertIn("upstream_archived_no_supported_release_verified",
                      report["gateway_reasons"])
        self.assertIs(report["dispatch_allowed"], False)
        self.assertIs(report["live_verified"], False)

    def verify(self, report, status, *reasons):
        self.assertEqual(report["status"], status)
        self.assertTrue(set(reasons) <= set(report["reasons"]), report["reasons"])
        self.assert_gated(report)

    def cli(self, raw=b"", argv=(), stdin=None):
        output = io.StringIO()
        errors = io.StringIO()
        if stdin is None:
            stdin = io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8")
        with patch.object(sys, "stdin", stdin), redirect_stdout(output), redirect_stderr(errors):
            code = doctor.main(list(argv))
        for marker in ("SYNTHETIC_UNEXPECTED_VALUE_726", "SYNTHETIC_PRIVATE_DETAIL"):
            self.assertNotIn(marker, errors.getvalue())
            self.assertNotIn(marker, output.getvalue())
        report = json.loads(output.getvalue())
        self.assert_gated(report)
        return code, report

    def test_linux_engine_all_local_prerequisites_are_only_reported(self):
        submitted = fixture()
        frozen = wire(submitted)
        report = doctor.assess(submitted)
        self.verify(report, "reported_complete",
                    "local_linux_prerequisites_reported")
        self.assertEqual(report, doctor.parse_snapshot(frozen))
        self.assertEqual(wire(submitted), frozen, "assessment mutated caller evidence")

    def test_windows_server_no_cli_and_no_docker_desktop_fallback(self):
        # The Windows Server 2022 case maps to the explicit windows_server enum.
        sample = fixture(host_os="windows_server", cli="missing", cli_version=None,
                         engine="unknown", engine_version=None, engine_os="unknown",
                         plugin="unknown", plugin_version=None, context="unknown")
        self.verify(doctor.assess(sample), "blocked",
                    "windows_server_desktop_unsupported", "cli_missing")

    def test_other_hosts_never_report_linux_lane_complete(self):
        for host in ("windows_client", "macos", "unknown"):
            with self.subTest(host=host):
                self.verify(doctor.assess(fixture(host_os=host)), "unknown",
                            "host_linux_lane_unverified")

    def test_linux_engine_wrong_or_unknown_context(self):
        for context, status, reason in [
            ("other", "blocked", "context_not_approved_local"),
            ("unknown", "unknown", "context_unknown"),
        ]:
            with self.subTest(context=context):
                self.verify(doctor.assess(fixture(context=context)), status, reason)

    def test_wrong_and_unknown_engine_os_are_not_linux_evidence(self):
        for os_name, status, reason in [
            ("windows", "blocked", "linux_engine_required"),
            ("unknown", "unknown", "engine_os_unknown"),
        ]:
            with self.subTest(engine_os=os_name):
                self.verify(doctor.assess(fixture(engine_os=os_name)), status, reason)

    def test_missing_component_is_a_blocker(self):
        for component in ("cli", "engine", "plugin"):
            change = {component: "missing", component + "_version": None}
            if component == "engine":
                change["engine_os"] = "unknown"
            with self.subTest(component=component):
                self.verify(doctor.assess(fixture(**change)), "blocked", component + "_missing")

    def test_blocker_wins_and_reasons_are_order_independent(self):
        sample = fixture(plugin="missing", plugin_version=None, context="other",
                         engine="timeout", engine_version=None, engine_os="unknown")
        report = doctor.assess(sample)
        self.verify(report, "blocked", "plugin_missing", "context_not_approved_local")
        self.assertEqual(report, doctor.assess(dict(reversed(list(sample.items())))))

    def test_timeout_error_unknown_are_not_success_or_absence(self):
        for component, observation in [("engine", "timeout"), ("plugin", "error"),
                                       ("cli", "unknown")]:
            change = {component: observation, component + "_version": None}
            if component == "engine":
                change["engine_os"] = "unknown"
            with self.subTest(component=component, observation=observation):
                self.verify(doctor.assess(fixture(**change)), "unknown",
                            component + "_" + observation)

    def test_missing_version_is_uncertainty_not_support(self):
        for component in ("cli", "engine", "plugin"):
            with self.subTest(component=component):
                sample = fixture(**{component + "_version": None})
                self.verify(doctor.assess(sample), "unknown", component + "_version_unknown")

    def test_local_plugin_version_does_not_establish_gateway_maintenance(self):
        # An absent independent maintenance attestation must never become permission.
        for version in ("v0.12.2", "999.0.0"):
            with self.subTest(version=version):
                self.verify(doctor.assess(fixture(plugin_version=version)), "reported_complete",
                            "local_linux_prerequisites_reported")
        # No caller-supplied "maintained" override is supported by this closed schema.
        self.verify(doctor.assess(fixture(maintained=True)), "unknown", "invalid_snapshot")

    def test_invalid_snapshots_fail_closed_without_echo(self):
        marker = "SYNTHETIC_UNEXPECTED_VALUE_726"
        missing = fixture()
        del missing["context"]
        for value in (None, [], {}, missing, fixture(schema=True),
                      fixture(host_os=marker), fixture(cli_version=marker),
                      fixture(plugin="missing"), fixture(engine="error", engine_version=None),
                      fixture(unexpected=marker)):
            with self.subTest(value=value):
                report = doctor.parse_snapshot(wire(value))
                self.verify(report, "unknown", "invalid_snapshot")
                self.assertNotIn(marker, json.dumps(report))

    def test_malformed_wire_duplicate_keys_size_limit(self):
        good = wire(fixture())
        for raw in (b"", b"{", b'{"a":"\xff"}', good + b"{}",
                    b'{"schema":1,' + good[1:], b"[" * 1500 + b"]" * 1500):
            with self.subTest(raw=raw):
                self.verify(doctor.parse_snapshot(raw), "unknown", "invalid_snapshot")
        at_limit = good.ljust(4096, b" ")
        self.verify(doctor.parse_snapshot(at_limit), "reported_complete",
                    "local_linux_prerequisites_reported")
        self.verify(doctor.parse_snapshot(at_limit + b" "), "unknown", "snapshot_too_large")

    def test_cli_exit_codes_prevent_dispatch(self):
        for sample in (fixture(), fixture(context="other"), fixture(context="unknown")):
            with self.subTest(context=sample["context"]):
                code, report = self.cli(wire(sample))
                self.assertEqual(code, 1)
                self.assertEqual(report, doctor.assess(sample))
        for raw, args, reason in [(b"{", (), "invalid_snapshot"),
                                  (b"a" * 4097, (), "snapshot_too_large"),
                                  (wire(fixture(cli_version="SYNTHETIC_UNEXPECTED_VALUE_726")), (), "invalid_snapshot"),
                                  (wire(fixture()), ("--live",), "unexpected_arguments")]:
            with self.subTest(reason=reason):
                code, report = self.cli(raw, args)
                self.assertEqual(code, 2)
                self.verify(report, "unknown", reason)

    def test_cli_requires_finite_stdin_and_requests_only_bounded_bytes(self):
        class FiniteInput(io.BytesIO):
            def read(self, n=-1):
                # Byte limit, not a deadline: an external producer/supervisor
                # must supply finite input and enforce any required deadline.
                self.requested = n
                if n != 4097:
                    raise AssertionError("unbounded input request")
                return super().read(n)
        buffer = FiniteInput(wire(fixture()))
        stdin = type("Stdin", (), {"buffer": buffer, "isatty": lambda self: False})()
        code, report = self.cli(stdin=stdin)
        self.assertEqual(buffer.requested, 4097)
        self.assertEqual(code, 1)
        self.verify(report, "reported_complete", "local_linux_prerequisites_reported")

    def test_cli_interactive_stdin_is_refused_without_reading(self):
        class TtyInput:
            def isatty(self):
                return True

            @property
            def buffer(self):
                raise AssertionError("interactive stdin was accessed")

        code, report = self.cli(stdin=TtyInput())
        self.assertEqual(code, 2)
        self.verify(report, "unknown", "input_unavailable")

    def test_cli_unavailable_stdin(self):
        class Broken(io.BytesIO):
            def read(self, *args, **kwargs):
                raise OSError("SYNTHETIC_PRIVATE_DETAIL")
        stdin = type("Stdin", (), {"buffer": Broken(), "isatty": lambda self: False})()
        code, report = self.cli(stdin=stdin)
        self.assertEqual(code, 2)
        self.verify(report, "unknown", "input_unavailable")
        self.assertNotIn("SYNTHETIC_PRIVATE_DETAIL", json.dumps(report))

    def test_pure_and_cli_paths_do_not_probe_host_or_write(self):
        # Runtime tripwires for common I/O APIs. Only stdio is provided to main.
        targets = ("builtins.open", "io.open", "os.open", "os.system", "subprocess.Popen",
                   "socket.socket", "socket.getaddrinfo", "urllib.request.urlopen",
                   "os.remove", "os.mkdir", "os.replace", "os.unlink")
        sample = fixture()
        raw = wire(sample)
        with ExitStack() as stack:
            guards = [stack.enter_context(patch(name, side_effect=AssertionError(name)))
                      for name in targets]
            self.assert_gated(doctor.assess(sample))
            self.assert_gated(doctor.parse_snapshot(raw))
            self.assert_gated(self.cli(raw)[1])
            for guard in guards:
                guard.assert_not_called()


if __name__ == "__main__":
    unittest.main()
