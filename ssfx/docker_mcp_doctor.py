"""Evaluate *reported*, sanitized Docker MCP prerequisites without probing a host.

Run: python -m ssfx.docker_mcp_doctor < snapshot.json
Only a fixed-schema JSON document is accepted. Component labels describe the
reported probes, not global installations or catalog membership. No Docker
commands, network, credential lookup, file arguments or provider imports. No
dispatch capability. The stdin read is byte-bounded, not time-bounded: callers
must supply finite input and close stdin under their own deadline.
"""

import json
import re
import sys


MAX_BYTES = 4096
_COMPONENTS = ("cli", "engine", "plugin")
_HOSTS = ("linux", "windows_server", "windows_client", "macos", "unknown")
_STATES = ("present", "missing", "unknown", "error", "timeout")
_CONTEXTS = ("local_owner_approved", "other", "unknown")
_ENGINE_OS = ("linux", "windows", "unknown")
_KEYS = frozenset(
    ("schema", "host_os", "engine_os", "context")
    + _COMPONENTS + tuple(c + "_version" for c in _COMPONENTS)
)
# Conservative *display evidence*, not a version compatibility check. Restrict
# length and alphabet; no arbitrary command output, locations or build strings.
_VERSION = re.compile(r"v?[0-9]{1,6}(?:\.[0-9]{1,6}){1,3}", re.ASCII)


def _result(status, reasons):
    return {
        "status": status,
        "status_scope": "local_prerequisites_only",
        "reasons": reasons,
        "gateway_status": "blocked",
        "gateway_reasons": ["upstream_archived_no_supported_release_verified"],
        "dispatch_allowed": False,
        "compatibility_verified": False,
        "live_verified": False,
    }


def _unknown(code):
    return _result("unknown", [code])


def _label(value, choices):
    return type(value) is str and value in choices


def _valid(s):
    if type(s) is not dict or len(s) != len(_KEYS) or s.keys() != _KEYS:
        return False
    if type(s["schema"]) is not int or s["schema"] != 1:
        return False
    if not (_label(s["host_os"], _HOSTS) and _label(s["context"], _CONTEXTS)
            and _label(s["engine_os"], _ENGINE_OS)):
        return False
    for component in _COMPONENTS:
        state, version = s[component], s[component + "_version"]
        if not _label(state, _STATES):
            return False
        if version is not None and (
            state != "present" or type(version) is not str
            or len(version) > 28 or not _VERSION.fullmatch(version)
        ):
            return False
    return s["engine"] == "present" or s["engine_os"] == "unknown"


def assess(snapshot):
    """Classify a snapshot, not the host or catalog.

    Complete observations do not verify compatibility, support policy or live
    readiness. Never authorize a gateway or workload.
    """
    if not _valid(snapshot):
        return _unknown("invalid_snapshot")
    blocked, uncertain = [], []
    if snapshot["host_os"] == "windows_server":
        # Desktop on Server is not a supported path. A separate Linux worker
        # would need its own evidence; a remote context cannot substitute for it.
        blocked.append("windows_server_desktop_unsupported")
    elif snapshot["host_os"] != "linux":
        uncertain.append("host_linux_lane_unverified")

    for component in _COMPONENTS:
        state = snapshot[component]
        if state == "missing":
            blocked.append(component + "_missing")
        elif state != "present":
            uncertain.append(component + "_" + state)
        elif snapshot[component + "_version"] is None:
            uncertain.append(component + "_version_unknown")

    if snapshot["engine_os"] == "windows":
        blocked.append("linux_engine_required")
    elif snapshot["engine"] == "present" and snapshot["engine_os"] == "unknown":
        uncertain.append("engine_os_unknown")
    if snapshot["context"] == "other":
        blocked.append("context_not_approved_local")
    elif snapshot["context"] == "unknown":
        uncertain.append("context_unknown")

    if blocked:
        return _result("blocked", blocked + uncertain)
    if uncertain:
        return _result("unknown", uncertain)
    return _result("reported_complete", ["local_linux_prerequisites_reported"])


def _unique_pairs(pairs):
    value = {}
    for key, entry in pairs:
        if key in value:
            raise ValueError("duplicate key")
        value[key] = entry
    return value


def _nonfinite(_):
    raise ValueError("nonfinite")


def parse_snapshot(raw):
    """Decode bounded UTF-8 bytes and return only the sanitized assessment."""
    if type(raw) is not bytes:
        return _unknown("invalid_snapshot")
    if len(raw) > MAX_BYTES:
        return _unknown("snapshot_too_large")
    try:
        snapshot = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs,
                              parse_constant=_nonfinite)
    except (ValueError, RecursionError):
        return _unknown("invalid_snapshot")
    return assess(snapshot)


def main(argv=None):
    """Read a byte-bounded snapshot; no internal wall-clock timeout.

    The caller must supply finite, closed stdin under an external deadline.
    Exit 1: gateway gated; 2: invalid input.
    """
    argv = sys.argv[1:] if argv is None else argv
    if argv:
        result = _unknown("unexpected_arguments")
    else:
        try:
            if sys.stdin.isatty():
                result = _unknown("input_unavailable")
            else:
                result = parse_snapshot(sys.stdin.buffer.read(MAX_BYTES + 1))
        except (OSError, ValueError, AttributeError):
            result = _unknown("input_unavailable")
    print(json.dumps(result, sort_keys=True))
    invalid = ("unexpected_arguments", "invalid_snapshot", "snapshot_too_large",
               "input_unavailable")
    return 2 if result["reasons"][0] in invalid else 1


if __name__ == "__main__":
    raise SystemExit(main())
