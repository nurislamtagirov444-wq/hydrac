"""Palace Slice/1: inspect one pinned synthetic Relay fixture, never execute.

The trusted operator stages the exact Palace source files and Relay checkout.
The host owns the filesystem, import paths (including Relay PYTHONPATH), and
Python runtime; it excludes concurrent file replacement, changes to input
files during inspection, stale restores and untrusted same-user processes.
Local source checks identify byte-for-byte Git blobs, not runtime attestation
or a sandbox. P03 uses a legacy launcher whose startup may execute existing
DDL; this is business-read-only inspection, not OS-level read-only isolation.
The manifest and a compatible plan are NOT authorization, a canonical
profile/task binding, a launch permit, or a claim that execution occurred.
Each inspection is one fresh observation, not an operation replay.
"""
from __future__ import annotations

import hashlib
import importlib
from importlib.machinery import PathFinder
from importlib.util import module_from_spec, spec_from_file_location
import json
import math
from pathlib import Path
import re
import stat
import sys


PALACE_SOURCE = "29219a236a0acc2db95086da7c5fc13bf2f9f09b"
RELAY_SOURCE = "9a1bf6aa1ee90c5205038c740fab435abc6b9288"
PALACE_ROOT = Path(__file__).resolve().parents[1]
PINS = {
    "p01": ("profile-cli/palace.py", "2cfae1de8ec33f21aa4db0a1a392479097de02a0"),
    "p02": ("mcp-broker/broker.py", "02d25c51329dab83d52610dcad349524c0fe05b2"),
    "p03": ("relay-adapter/palace_relay.py", "0423d4aef1ac5e44b2e63c67b29ef875f742f0c1"),
}
LAUNCHER_BLOB = "5af6f1cfbadecbbd2e182bd5a7c0090aeb595396"
MANIFEST_LIMIT = 8192
CONFIG_LIMIT = 262144
SOURCE_LIMIT = 262144
REQUEST_LIMIT = 1024
HEX32 = re.compile(r"[0-9a-f]{32}", re.ASCII)
HEX64 = re.compile(r"[0-9a-f]{64}", re.ASCII)
FIXED = {
    "schema": "palace-slice/1", "mode": "fixture-plan-only",
    "palace_source": PALACE_SOURCE, "relay_source": RELAY_SOURCE,
    "project": "relay-demo", "queue": "local", "task": "fixture-task",
    "reader": "worker-a", "profile": "fixture-a",
    "expected_relay_revision": 1, "expected_relay_epoch": 0,
}
VARIABLES = {
    "fixture_instance", "profile_config_sha256", "profile_sha256",
    "namespace", "server", "tool", "request_sha256",
}
STATUS_FIELDS = {
    "task_id", "state", "held", "spent", "epoch", "revision",
    "fixture_only", "external_execution_verified",
}
STATES = {
    "QUEUED": (False, False), "CLAIMED": (True, False),
    "UNKNOWN": (True, True), "RELEASED": (False, True),
    "CONFLICT": (True, True),
}


class Denied(ValueError):
    """Fixed diagnostic only."""


class Unavailable(ValueError):
    """No authoritative fixture status is available."""


def _require(ok):
    if not ok:
        raise Denied("inspection denied")


def _available(ok):
    if not ok:
        raise Unavailable("inspection unavailable")


def _read(path, limit):
    path = Path(path)
    # Reject pipes/devices before opening. The trusted owner excludes races.
    info = path.stat()
    _require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit)
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    _require(0 < len(raw) <= limit and len(raw) == info.st_size)
    return raw


def _unique(pairs):
    out = {}
    for key, value in pairs:
        _require(key not in out)
        out[key] = value
    return out


def _bad_constant(_):
    raise Denied("inspection denied")


def _finite(value):
    out = float(value)
    _require(math.isfinite(out))
    return out


def _object(raw):
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique,
                     parse_constant=_bad_constant, parse_float=_finite)
    _require(type(obj) is dict)
    return obj


def _hex(value, pattern):
    return type(value) is str and pattern.fullmatch(value) is not None


def _manifest(path):
    m = _object(_read(path, MANIFEST_LIMIT))
    _require(m.keys() == FIXED.keys() | VARIABLES)
    for key, expected in FIXED.items():
        _require(type(m[key]) is type(expected) and m[key] == expected)
    for field in ("fixture_instance", "namespace"):
        _require(_hex(m[field], HEX32))
    for field in ("profile_config_sha256", "profile_sha256", "request_sha256"):
        _require(_hex(m[field], HEX64))
    _require(type(m["server"]) is str and type(m["tool"]) is str
             and (m["server"], m["tool"]) in {
                 ("catalog", "read"), ("build", "inspect")})
    return m


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _pinned_bytes(path, expected_blob):
    raw = _read(path, SOURCE_LIMIT)
    # SHA-1 here is solely the pinned Git object identifier, not authentication.
    header = ("blob " + str(len(raw)) + "\0").encode("ascii")
    _require(hashlib.sha1(header + raw, usedforsecurity=False).hexdigest() == expected_blob)
    return raw


def _palace_module(key):
    relative, blob = PINS[key]
    path = PALACE_ROOT / relative
    raw = _pinned_bytes(path, blob)
    # Execute only the verified bytes, not a search-path plugin or cached pyc.
    name = "_palace_slice_" + key
    spec = spec_from_file_location(name, path)
    _require(spec is not None)
    module = module_from_spec(spec)
    exec(compile(raw, str(path), "exec", dont_inherit=True), module.__dict__)
    return module


def _launcher():
    # The caller stages Relay on the trusted import path. Locate that package
    # without importing it, then check the launcher bytes before importing.
    # CI verifies the entire checkout, including all transitive dependencies.
    package = PathFinder.find_spec("ssfx")
    _require(package is not None and package.origin is not None)
    package_root = Path(package.origin).resolve().parent
    expected = package_root / "relay_vnext" / "stdio_fixture_launcher.py"
    _pinned_bytes(expected, LAUNCHER_BLOB)
    module = importlib.import_module("ssfx.relay_vnext.stdio_fixture_launcher")
    _require(Path(module.__file__).resolve() == expected.resolve())
    return module


def _validate_profile(m, path, palace, broker):
    raw = _read(path, CONFIG_LIMIT)
    _require(_digest(raw) == m["profile_config_sha256"])
    _object(raw)  # Reject duplicates and nonfinite numbers even outside fixture-a.
    # P01 owns profile shape and grant validation. Recheck exact bytes afterwards.
    profiles = palace.load_profiles(Path(path))
    _require(_read(path, CONFIG_LIMIT) == raw)
    _require(m["profile"] in profiles)
    profile = profiles[m["profile"]]
    _require(profile["provider"] == "fixture" and profile["auth"] == "fixture"
             and profile["credential_ref"] == "none"
             and profile["model"] == "fixture" and profile["effort"] == "none")
    _require(_digest(broker.encode(profile)) == m["profile_sha256"]
             and palace.view(profile)["session_namespace"] == m["namespace"])
    _require(m["tool"] in profile["servers"].get(m["server"], [])
             and (m["profile"], m["server"], m["tool"]) in broker.DEFAULT_GRANTS)


def _validate_request(m, path, broker):
    raw = _read(path, REQUEST_LIMIT)
    _require(_digest(raw) == m["request_sha256"])
    _object(raw)  # P02's parser alone does not reject all nonfinite numbers.
    req = broker._object(raw, broker.REQUEST_LIMIT)
    _require(broker._validate(m["profile"], m["server"], req) == m["tool"])


def _validate_status(row, task):
    _available(type(row) is dict and row.keys() == STATUS_FIELDS)
    _available(type(row["task_id"]) is str and row["task_id"] == task
               and row["fixture_only"] is True
               and row["external_execution_verified"] is False
               and type(row["state"]) is str and row["state"] in STATES)
    held, spent = STATES[row["state"]]
    _available(row["held"] is held and row["spent"] is spent
               and type(row["revision"]) is int and 1 <= row["revision"] <= 2**53 - 1
               and type(row["epoch"]) is int
               and (0 if row["state"] == "QUEUED" else 1) <= row["epoch"] <= 2**53 - 1)


def _observe(m, fixture_root, launcher, p03):
    root = launcher._root(fixture_root)
    before = launcher._preflight(root)
    _available(before[1]["instance"] == m["fixture_instance"])
    try:
        # Exactly one read attempt through P03, with its fixed worker-a reader.
        row = p03.status(fixture_root, m["task"])
    finally:
        # Compare the complete marker, including its instance and file identity.
        # This is not a guard across future dispatch; inspection never dispatches.
        after = launcher._preflight(root)
        _available(after == before and after[1]["instance"] == m["fixture_instance"])
    _validate_status(row, m["task"])
    return row


def _output(inspection, relay=None, plan="not_evaluated", binding=None):
    out = {
        "inspection": inspection, "relay": relay, "plan": plan,
        "fixture_only": True, "external_execution_verified": False, "executes": False,
    }
    if binding is not None:
        out["binding_sha256"] = binding
    return out


def inspect(manifest_path, config_path, fixture_root, request_path):
    """Return a fixed-shape observation; no raw input or exception disclosure."""
    try:
        m = _manifest(manifest_path)  # Always validate manifest before other inputs.
        _require(type(fixture_root) is str and len(fixture_root) <= 4096
                 and Path(fixture_root).is_absolute())
        palace = _palace_module("p01")
        broker = _palace_module("p02")
        p03 = _palace_module("p03")
        _require(p03.UPSTREAM == RELAY_SOURCE)
        _validate_profile(m, config_path, palace, broker)
        _validate_request(m, request_path, broker)
        binding = _digest(broker.encode(m))
    except Exception:
        return _output("denied")

    try:
        launcher = _launcher()
    except Denied:
        return _output("denied")
    except Exception:
        return _output("unavailable")

    try:
        row = _observe(m, fixture_root, launcher, p03)
    except Exception:
        return _output("unavailable")
    compatible = (row["state"] == "QUEUED"
                  and row["epoch"] == m["expected_relay_epoch"]
                  and row["revision"] == m["expected_relay_revision"])
    return _output("ok", row, "compatible_fixture" if compatible else "blocked", binding)


def main(args=None):
    # The documented invocation also passes -B; do not generate dependency pycs.
    sys.dont_write_bytecode = True
    args = sys.argv[1:] if args is None else args
    result = inspect(*args) if len(args) == 4 else _output("denied")
    print(json.dumps(result, sort_keys=True, ensure_ascii=True,
                     separators=(",", ":"), allow_nan=False))
    return 0 if result["inspection"] == "ok" else 2


if __name__ == "__main__":
    raise SystemExit(main())
