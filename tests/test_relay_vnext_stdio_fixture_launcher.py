"""Actual local launcher subprocess tests; no real client/accounts or network."""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from ssfx.relay_vnext.mcp import MAX_FRAME, PROTOCOL_VERSION
from ssfx.relay_vnext.service import FixtureService
from ssfx.relay_vnext.stdio_fixture_launcher import (
    DB_NAME, ERROR, MARKER_NAME, PROFILE, SCOPE, TASK, TABLES,
)

ROOT = Path(__file__).resolve().parents[1]
TIMEOUT = 15
META = {"io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION,
        "io.modelcontextprotocol/clientCapabilities": {}}


def frame(method, params=None, *, rid=1, notification=False):
    request = {"jsonrpc": "2.0", "method": method,
               "params": {"_meta": META, **(params or {})}}
    if not notification:
        request["id"] = rid
    return json.dumps(request, separators=(",", ":"), allow_nan=False).encode("ascii") + b"\n"


def tool(name, args, **kw):
    return frame("tools/call", {"name": name, "arguments": args}, **kw)


def launch(*args, input=b""):
    # Run only the fixed local fixture module. No shell, inherited account
    # credentials, external executable discovery, or network.
    env = {k: os.environ[k] for k in ("SystemRoot", "SYSTEMROOT", "WINDIR",
                                       "TEMP", "TMP", "TMPDIR") if k in os.environ}
    return subprocess.run([sys.executable, "-E", "-s", "-B", "-u", "-m",
                           "ssfx.relay_vnext.stdio_fixture_launcher", *map(str, args)],
                          cwd=ROOT, env=env, input=input, capture_output=True,
                          timeout=TIMEOUT, check=False)


def snapshot(root):
    path = root / DB_NAME
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return {name: sorted(db.execute("SELECT * FROM " + name).fetchall(), key=repr)
                for name in sorted(TABLES)}


def decode(stdout):
    if stdout and not stdout.endswith(b"\n"):
        raise AssertionError("unterminated stdout response")
    replies = []
    for line in stdout.splitlines(keepends=True):
        if (len(line) > MAX_FRAME + 1 or not line.endswith(b"\n")
                or b"\n" in line[:-1] or b"\r" in line):
            raise AssertionError("bad fixture STDIO frame")
        value = json.loads(line.decode("utf-8"))
        if value.get("jsonrpc") != "2.0" or ("result" in value) == ("error" in value):
            raise AssertionError("non-RPC stdout")
        replies.append(value)
    return replies


class LocalFixtureLauncherTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.parent = Path(td.name).resolve()
        self.root = self.parent / "relay-fixture-demo"

    def initialize(self):
        p = launch("init", PROFILE, self.root)
        self.assertEqual(p.returncode, 0)
        self.assertEqual((p.stdout, p.stderr), (b"", b""))
        self.assertTrue((self.root / DB_NAME).is_file())
        self.assertTrue((self.root / MARKER_NAME).is_file())

    def denied(self, *args, input=b""):
        p = launch(*args, input=input)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(p.stdout, b"")
        self.assertEqual(p.stderr, ERROR.encode("ascii"))

    def serve(self, member, payload):
        p = launch("serve", PROFILE, self.root, member, input=payload)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(p.stderr, b"")
        return decode(p.stdout)

    def test_explicit_init_and_two_members_have_read_only_stdio(self):
        self.initialize()
        before = snapshot(self.root)
        request = (frame("server/discover", rid=1) + frame("tools/list", rid=2) +
                   tool("relay_whoami", SCOPE, rid=3) +
                   tool("relay_status", dict(SCOPE, task=TASK), rid=4) +
                   tool("relay_status", dict(SCOPE, task=TASK), notification=True) +
                   tool("relay_claim", {}, rid=5))
        for member in ("worker-a", "worker-b"):
            with self.subTest(member=member):
                replies = self.serve(member, request)
                self.assertEqual([x["id"] for x in replies], [1, 2, 3, 4, 5])
                self.assertEqual(replies[0]["result"]["supportedVersions"], [PROTOCOL_VERSION])
                tools = replies[1]["result"]["tools"]
                self.assertEqual({t["name"] for t in tools}, {"relay_whoami", "relay_status"})
                self.assertEqual(len(tools), 2)
                self.assertTrue(all(t["annotations"]["readOnlyHint"] for t in tools))
                identity = replies[2]["result"]["structuredContent"]
                self.assertEqual(identity["subject"], member)
                self.assertEqual(identity["role"], "worker")
                self.assertIs(identity["fixture_only"], True)
                self.assertIs(identity["external_execution_verified"], False)
                status = replies[3]["result"]
                if member == "worker-a":
                    self.assertIs(status["isError"], False)
                    data = status["structuredContent"]
                    self.assertEqual(data["state"], "QUEUED")
                    self.assertEqual(data["revision"], 1)
                    self.assertIs(data["held"], False)
                    self.assertIs(data["spent"], False)
                    self.assertNotIn("approval_id", data)
                    self.assertNotIn("digest", data)
                else:
                    self.assertIs(status["isError"], True)
                    self.assertNotIn("structuredContent", status)
                self.assertEqual(replies[4]["error"]["code"], -32602)
                self.assertEqual(snapshot(self.root), before)
        self.assertEqual(self.serve("worker-a", b""), [])  # actual EOF, clean exit
        self.assertEqual(snapshot(self.root), before)
        marker = (self.root / MARKER_NAME).read_bytes()
        self.denied("init", PROFILE, self.root)
        self.assertEqual((self.root / MARKER_NAME).read_bytes(), marker)
        self.assertEqual(snapshot(self.root), before)

    def test_bad_args_and_absent_root_or_db_do_not_create(self):
        self.denied("serve", PROFILE, self.root, "worker-a",
                    input=frame("server/discover"))
        self.assertFalse(self.root.exists())
        self.denied("init", "wrong-profile", self.root)
        self.assertFalse(self.root.exists())
        self.denied("init", PROFILE, "relay-fixture-relative")
        self.initialize()
        before = snapshot(self.root)
        self.denied("serve", PROFILE, self.root, "coord")
        self.denied("serve", PROFILE, self.root, "worker-a", "extra-arg")
        self.assertEqual(snapshot(self.root), before)
        (self.root / DB_NAME).unlink()
        self.denied("serve", PROFILE, self.root, "worker-a")
        self.assertFalse((self.root / DB_NAME).exists())

    def test_foreign_db_and_unmarked_fixture_are_not_adopted(self):
        self.root.mkdir(mode=0o700)
        path = self.root / DB_NAME
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE unrelated (v TEXT)")
            db.execute("INSERT INTO unrelated VALUES('synthetic unrelated data')")
        before = path.read_bytes()
        self.denied("serve", PROFILE, self.root, "worker-a")
        self.denied("init", PROFILE, self.root)
        self.assertEqual(path.read_bytes(), before)
        path.unlink()
        FixtureService(path)  # correct Store header is NOT a launcher marker
        before = path.read_bytes()
        self.denied("serve", PROFILE, self.root, "worker-a")
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse((self.root / MARKER_NAME).exists())

    def test_copy_tampered_marker_wrong_db_and_sidecar_fail_closed(self):
        self.initialize()
        marker_path = self.root / MARKER_NAME
        before = snapshot(self.root)
        original = marker_path.read_bytes()
        other = self.parent / "relay-fixture-copy"
        shutil.copytree(self.root, other)
        copy_before = (other / DB_NAME).read_bytes()
        self.denied("serve", PROFILE, other, "worker-a")
        self.assertEqual((other / DB_NAME).read_bytes(), copy_before)
        marker_path.write_bytes(b'{"profile":"x","profile":"y"}')
        self.denied("serve", PROFILE, self.root, "worker-a")
        marker_path.write_bytes(original)
        marker = json.loads(original)
        marker["instance"] = "0" * 32 if marker["instance"] != "0" * 32 else "1" * 32
        marker_path.write_text(json.dumps(marker), encoding="utf-8")
        self.denied("serve", PROFILE, self.root, "worker-a")
        marker_path.write_bytes(original)
        # Replacing a file with another database must be detected even when
        # the sidecar remains. No touch to the foreign DB or hot journal.
        path = self.root / DB_NAME
        journal = self.root / (DB_NAME + "-journal")
        journal.write_bytes(b"synthetic incomplete journal")
        self.denied("serve", PROFILE, self.root, "worker-a")
        self.assertEqual(journal.read_bytes(), b"synthetic incomplete journal")
        journal.unlink()
        self.assertEqual(snapshot(self.root), before)
        path.rename(self.root / "held-original.sqlite")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE unrelated (v TEXT)")
        foreign = path.read_bytes()
        self.denied("serve", PROFILE, self.root, "worker-a")
        self.assertEqual(path.read_bytes(), foreign)

    @unittest.skipUnless(os.name == "posix", "POSIX symlink/mode checks")
    def test_root_symlink_and_non_private_permissions_rejected(self):
        self.initialize()
        before = snapshot(self.root)
        alias = self.parent / "relay-fixture-alias"
        alias.symlink_to(self.root, target_is_directory=True)
        self.denied("serve", PROFILE, alias, "worker-a")
        self.root.chmod(0o755)
        try:
            self.denied("serve", PROFILE, self.root, "worker-a")
        finally:
            self.root.chmod(0o700)
        self.assertEqual(snapshot(self.root), before)

    def test_bad_frames_and_eof_never_change_business_rows(self):
        self.initialize()
        before = snapshot(self.root)
        valid = tool("relay_whoami", SCOPE, rid=9)
        replies = self.serve("worker-a", b"\xff\n" + valid)
        self.assertEqual([r["id"] for r in replies], [None, 9])
        self.assertEqual(replies[0]["error"]["code"], -32700)
        self.assertEqual(replies[1]["result"]["structuredContent"]["subject"], "worker-a")
        for payload in (b" " * (MAX_FRAME + 1) + b"\n" + valid, valid[:-1]):
            replies = self.serve("worker-a", payload)
            self.assertEqual(len(replies), 1)
            self.assertEqual(replies[0]["error"]["code"], -32600)
        self.assertEqual(snapshot(self.root), before)


if __name__ == "__main__":
    unittest.main()
