"""OS-pipe acceptance for the read-only Relay fixture (no actual clients/accounts).

Parent alone creates one temporary synthetic SQLite database and assigns two
fixed fictional members. The child is only the real ReadOnlyStdio adapter
wired to binary stdin/stdout; no network, external command input, or provider.
Same OS user is not independent account identity. Assertions compare business
rows after trusted setup, not SQLite file bytes or startup DDL.
"""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import unittest

from ssfx.relay_vnext.mcp import MAX_FRAME, PROTOCOL_VERSION
from ssfx.relay_vnext.results import ResultLedger
from ssfx.relay_vnext.security import Assignment, Grant, HostIdentity
from ssfx.relay_vnext.service import FixtureService


ROOT = Path(__file__).resolve().parents[1]
TIMEOUT = 10
SCOPE = {"project": "pipe-fixture", "queue": "q"}
TASK = dict(SCOPE, task="pipe-task")
META = {"io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION,
        "io.modelcontextprotocol/clientCapabilities": {}}
BUSINESS = ("control", "approvals", "tasks", "outbox", "facts",
            "service_assignments", "service_claims", "service_replies",
            "service_cursors", "fixture_results", "fixture_result_verdicts")
CHILD = """
import sys
from pathlib import Path

# Fixed trusted harness arguments, never read from JSON-RPC.
root, db, principal = sys.argv[1:]
if principal not in ("worker-a", "worker-b"):
    raise SystemExit(2)
path = Path(db)
if path.name != "fixture.sqlite" or not path.is_file():
    raise SystemExit(2)
sys.path.insert(0, root)
from ssfx.relay_vnext.mcp import FixtureMCP
from ssfx.relay_vnext.results import ResultLedger
from ssfx.relay_vnext.security import HostIdentity
from ssfx.relay_vnext.service import FixtureService
from ssfx.relay_vnext.stdio_fixture import ReadOnlyStdio

service = FixtureService(path)
handler = FixtureMCP(service, results=ResultLedger(service._store), extended=True)
ReadOnlyStdio(handler, identity=HostIdentity(principal, 1)).serve(
    sys.stdin.buffer, sys.stdout.buffer)
"""


def frame(method, params=None, *, rid=1, notification=False, meta=None):
    value = {"jsonrpc": "2.0", "method": method,
             "params": {"_meta": META if meta is None else meta, **(params or {})}}
    if not notification:
        value["id"] = rid
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"


def tool(name, args, **kw):
    return frame("tools/call", {"name": name, "arguments": args}, **kw)


def command(path, principal):
    # Isolated Python, no shell, absolute existing executable and fixed child
    # source. No inherited Python path or secrets; only harmless OS temp/loader
    # environment is retained (SystemRoot on Windows).
    if principal not in ("worker-a", "worker-b"):
        raise ValueError("unrecognized synthetic principal")
    return [sys.executable, "-I", "-B", "-u", "-c", CHILD,
            str(ROOT), str(path), principal]


def child_env():
    return {k: os.environ[k] for k in ("SystemRoot", "SYSTEMROOT", "WINDIR",
                                       "TEMP", "TMP", "TMPDIR") if k in os.environ}


def decode(line):
    if (not isinstance(line, bytes) or not line.endswith(b"\n")
            or len(line) > MAX_FRAME + 1 or b"\n" in line[:-1] or b"\r" in line):
        raise AssertionError("invalid bounded STDIO reply")
    value = json.loads(line.decode("utf-8"))
    if not isinstance(value, dict) or value.get("jsonrpc") != "2.0":
        raise AssertionError("non-JSON-RPC stdout")
    if ("error" in value) == ("result" in value):
        raise AssertionError("expected exactly one response kind")
    return value


class PipePeer:
    """Interactive child: bounded queue/read/wait and kill only our own child."""
    def __init__(self, path, principal):
        self.err = tempfile.TemporaryFile()
        try:
            self.proc = subprocess.Popen(command(path, principal),
                cwd=path.parent, env=child_env(), stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=self.err)
        except BaseException:
            self.err.close()
            raise
        self.lines = queue.Queue(maxsize=32)
        self.overflow = threading.Event()
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self):
        try:
            while True:
                line = self.proc.stdout.readline(MAX_FRAME + 2)
                self.lines.put_nowait(line if line else None)
                if not line or len(line) > MAX_FRAME + 1:
                    return
        except (OSError, ValueError, queue.Full):
            self.overflow.set()

    def write(self, data):
        # Interactive writes are small, with a response barrier after each
        # batch; oversized input uses communicate(timeout) in a separate test.
        if self.proc.poll() is not None:
            raise AssertionError("child exited before request")
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def _next(self):
        try:
            value = self.lines.get(timeout=TIMEOUT)
        except queue.Empty:
            raise AssertionError("timed out waiting for fixture stdout") from None
        if self.overflow.is_set():
            raise AssertionError("fixture stdout reader failed or overflowed")
        return value

    def recv(self, rid):
        line = self._next()
        if line is None:
            raise AssertionError("unexpected child EOF")
        result = decode(line)
        if type(result.get("id")) is not type(rid) or result["id"] != rid:
            raise AssertionError("unexpected response ID or notification output")
        return result

    def request(self, data, rid):
        self.write(data)
        return self.recv(rid)

    def finish(self):
        self.proc.stdin.close()
        if self._next() is not None:
            raise AssertionError("unsolicited output after closing input")
        if self.proc.wait(timeout=TIMEOUT) != 0:
            raise AssertionError("fixture child nonzero exit")
        self.thread.join(TIMEOUT)
        if self.thread.is_alive() or not self.lines.empty() or self.overflow.is_set():
            raise AssertionError("unexpected trailing stdout")
        self.err.seek(0)
        if self.err.read(1):
            raise AssertionError("fixture child emitted unexpected stderr")

    def close(self):
        # Cleanup also runs after any assertion or timeout.
        try:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=TIMEOUT)
        finally:
            for stream in (self.proc.stdin, self.proc.stdout):
                if stream is not None:
                    stream.close()
            self.thread.join(TIMEOUT)
            self.err.close()
            if self.thread.is_alive():
                raise AssertionError("fixture stdout reader did not terminate")


class StdioProcessAcceptance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "fixture.sqlite"
        self.service = FixtureService(self.db)
        self.store = self.service._store
        ResultLedger(self.store)
        for subject, role in (("coord", "coordinator"), ("worker-a", "worker"),
                              ("worker-b", "worker"), ("observer", "observer"),
                              ("reviewer", "reviewer"), ("adapter", "adapter")):
            self.service.configure_grant(Grant(subject, SCOPE["project"],
                                               SCOPE["queue"], role, 1))
        self.service.seed_fixture(
            Assignment(SCOPE["project"], SCOPE["queue"], TASK["task"],
                       "worker-a", "observer", "reviewer", "adapter"),
            "fixture-approval", "a" * 64)
        # Trusted parent fixture setup ONLY, not an external effect or a call
        # through STDIO. Start with a spent, held UNKNOWN so revocation cannot
        # be mistaken for release or successful completion.
        self._setup_call("submit", "coord", 0, {
            "approval_id": "fixture-approval", "task_id": TASK["task"],
            "recipient": "worker-a", "digest": "a" * 64})
        claimed = self._setup_call("claim", "worker-a", 1, {})
        armed = self._setup_call("report.arm", "adapter", claimed["revision"],
                                 {"epoch": claimed["epoch"]}, channel="internal")
        self.assertEqual(armed["state"], "UNKNOWN")
        self.assertIs(armed["held"], True)
        self.assertIs(armed["spent"], True)
        self.start = self.store.snapshot(TASK["task"])
        self.before = self.rows(BUSINESS)
        self.grants = self.rows(("service_grants",))["service_grants"]

    def _setup_call(self, method, subject, version, payload, channel="member"):
        route = {"v": 1, "method": method, **SCOPE, "key": "setup-" + method,
                 "version": version}
        if method != "submit":
            route["task"] = TASK["task"]
        return self.service.handle(json.dumps(route).encode("ascii"),
                                   payload, HostIdentity(subject, 1, channel))

    def rows(self, tables):
        # Exact rows, not just COUNT; fixed allowlist of table names.
        self.assertTrue(set(tables) <= set(BUSINESS) | {"service_grants"})
        with self.store._tx(write=False) as db:
            return {t: sorted((tuple(row) for row in
                               db.execute("SELECT * FROM " + t)), key=repr)
                    for t in tables}

    def assert_business_unchanged(self):
        self.assertEqual(self.rows(BUSINESS), self.before)
        self.assertEqual(self.store.snapshot(TASK["task"]), self.start)

    def peer(self, principal):
        child = PipePeer(self.db, principal)
        self.addCleanup(child.close)
        return child

    def assert_who(self, reply, subject):
        result = reply["result"]
        self.assertIs(result["isError"], False)
        data = result["structuredContent"]
        self.assertEqual(data, {"fixture_only": True, "external_execution_verified": False,
                                "subject": subject, "role": "worker", "epoch": 1, **SCOPE})

    def assert_denied(self, reply):
        result = reply["result"]
        self.assertIs(result["isError"], True)
        self.assertNotIn("structuredContent", result)
        self.assertEqual(result["content"], [
            {"type": "text", "text": "Access denied or object unavailable."}])
        return result

    def test_two_live_pipes_fixed_members_revocation_and_no_business_mutation(self):
        a, b = self.peer("worker-a"), self.peer("worker-b")
        self.assertNotEqual(a.proc.pid, b.proc.pid)
        for peer, subject in ((a, "worker-a"), (b, "worker-b")):
            discover = peer.request(frame("server/discover", rid=1), 1)["result"]
            self.assertEqual(discover["supportedVersions"], [PROTOCOL_VERSION])
            self.assertEqual(discover["capabilities"], {"tools": {}})
            listed = peer.request(frame("tools/list", rid=2), 2)["result"]
            self.assertEqual({x["name"] for x in listed["tools"]},
                             {"relay_status", "relay_whoami"})
            self.assertEqual(len(listed["tools"]), 2)
            self.assertTrue(all(x["annotations"]["readOnlyHint"] is True
                                for x in listed["tools"]))
            self.assertEqual((listed["ttlMs"], listed["cacheScope"]), (0, "private"))
            self.assert_who(peer.request(tool("relay_whoami", SCOPE, rid=3), 3), subject)
        status = a.request(tool("relay_status", TASK, rid=4), 4)["result"]
        self.assertIs(status["isError"], False)
        self.assertEqual(status["structuredContent"],
            {"fixture_only": True, "external_execution_verified": False,
             "task_id": TASK["task"], "state": "UNKNOWN",
             "epoch": self.start["epoch"], "revision": self.start["revision"],
             "held": True, "spent": True})
        foreign = self.assert_denied(b.request(tool("relay_status", TASK, rid=4), 4))
        missing = self.assert_denied(b.request(tool("relay_status",
                            dict(SCOPE, task="absent"), rid=5), 5))
        self.assertEqual(foreign, missing)
        fake_meta = dict(META, identity={"subject": "worker-a", "epoch": 1})
        self.assert_who(b.request(tool("relay_whoami", SCOPE, rid=6,
                                       meta=fake_meta), 6), "worker-b")
        self.assert_denied(b.request(tool("relay_status", TASK, rid=7, meta=fake_meta), 7))
        self.assert_business_unchanged()
        self.assertEqual(self.rows(("service_grants",))["service_grants"], self.grants)

        # Both processes remain alive across the trusted parent revoke.
        self.assertIsNone(a.proc.poll())
        self.assertIsNone(b.proc.poll())
        self.service.revoke("worker-a", SCOPE["project"], SCOPE["queue"])
        self.assert_denied(a.request(tool("relay_status", TASK, rid=5), 5))
        self.assert_denied(a.request(tool("relay_whoami", SCOPE, rid=6), 6))
        self.assert_who(b.request(tool("relay_whoami", SCOPE, rid=8), 8), "worker-b")
        self.assert_business_unchanged()
        expected = sorted(((row[0], row[1], row[2], row[3], 2, 1)
                           if row[0] == "worker-a" else row for row in self.grants), key=repr)
        self.assertEqual(self.rows(("service_grants",))["service_grants"], expected)
        a.finish()
        b.finish()
        self.assert_business_unchanged()

    def test_real_pipe_split_lines_notifications_legacy_and_forbidden_tools(self):
        child = self.peer("worker-a")
        first = frame("server/discover", rid=10)
        child.write(first[:len(first)//2])
        child.write(first[len(first)//2:])
        self.assertEqual(child.recv(10)["result"]["supportedVersions"], [PROTOCOL_VERSION])
        child.write(tool("relay_status", TASK, notification=True) +
                    frame("tools/list", notification=True) +
                    b"\xff\n" + tool("relay_whoami", SCOPE, rid="next"))
        self.assertEqual(child.recv(None)["error"]["code"], -32700)
        self.assert_who(child.recv("next"), "worker-a")
        for i, name in enumerate(("relay_submit", "relay_claim", "relay_inbox",
                                   "relay_report_result", "relay_report_verify"), 20):
            self.assertEqual(child.request(tool(name, {}, rid=i), i)["error"]["code"], -32602)
        self.assertEqual(child.request(frame("initialize", rid=30), 30)["error"]["code"], -32601)
        old = dict(META, **{"io.modelcontextprotocol/protocolVersion": "2025-11-25"})
        error = child.request(frame("server/discover", rid=31, meta=old), 31)["error"]
        self.assertEqual(error["code"], -32022)
        self.assertEqual(error["data"], {"supported": [PROTOCOL_VERSION],
                                        "requested": "2025-11-25"})
        self.assert_who(child.request(tool("relay_whoami", SCOPE, rid=32), 32), "worker-a")
        child.finish()
        self.assert_business_unchanged()
        self.assertEqual(self.rows(("service_grants",))["service_grants"], self.grants)

    def test_overlong_and_truncated_os_pipe_fail_stop(self):
        valid = tool("relay_status", TASK, rid=42)
        # Each scenario gets a clean process; no retry of an uncertain action.
        for data in (b" " * (MAX_FRAME + 1) + b"\n" + valid, valid[:-1]):
            with self.subTest(length=len(data)):
                proc = subprocess.Popen(command(self.db, "worker-a"),
                    cwd=self.db.parent, env=child_env(), stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                try:
                    stdout, stderr = proc.communicate(input=data, timeout=TIMEOUT)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.communicate(timeout=TIMEOUT)
                    self.fail("overlong/truncated input did not terminate")
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.communicate(timeout=TIMEOUT)
                    for stream in (proc.stdin, proc.stdout, proc.stderr):
                        stream.close()
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(stderr, b"")
                lines = stdout.splitlines(keepends=True)
                self.assertEqual(len(lines), 1)
                response = decode(lines[0])
                self.assertIsNone(response["id"])
                self.assertEqual(response["error"]["code"], -32600)
                self.assert_business_unchanged()
        self.assertEqual(self.rows(("service_grants",))["service_grants"], self.grants)


if __name__ == "__main__":
    unittest.main()
