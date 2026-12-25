"""Classify native login metadata without inferring subscription entitlement.

Docs:
  https://antigravity.google/docs/cli/reference/
  https://antigravity.google/docs/install/?tab=cli
  https://code.claude.com/docs/en/cli-reference

Call only on output of the verified native binary's documented, read-only
authentication-status command. No function launches a process, reads settings,
returns identity fields, proves model access, grants payment or permits dispatch.
"""
import json
import re


_MAX_TEXT = 512 * 1024
_SGR = re.compile(r"\x1b\[[0-9;]*m")
_NEGATIVE = re.compile(
    r"\b(?:not logged in|not signed in|not authenticated|no active account|"
    r"login required|authentication required|unauthorized|permission denied)\b",
    re.IGNORECASE,
)
_POSITIVE = re.compile(r"\b(?:logged in|signed in|authenticated)\b", re.IGNORECASE)
_OTHER_AUTH = re.compile(r"\b(?:api[ -]key|service account|vertex ai)\b", re.IGNORECASE)
_OTHER_CLAUDE = ("oauth_token", "api_key", "api_key_helper", "third_party")


def _valid(code, data):
    return type(code) is int and code in (0, 1) and type(data) is str and len(data) <= _MAX_TEXT


def classify_agy_auth(code: int | None, data: str) -> str:
    """AGY login --status exit contract: 0 signed in, 1 not.

    A Google login may be linked to a personal plan OR separately billed
    Workspace/Cloud services. Never map this command to 'subscription'.
    Contradictory status text or other auth mechanisms stay unknown.
    """
    if not _valid(code, data):
        return "unknown"
    plain = _SGR.sub("", data)
    if any((ord(c) < 32 and c not in "\r\n\t") or 127 <= ord(c) <= 159 for c in plain):
        return "unknown"
    negative = bool(_NEGATIVE.search(plain))
    positive = bool(_POSITIVE.search(_NEGATIVE.sub("", plain)))
    if _OTHER_AUTH.search(plain) or (negative and positive):
        return "unknown"
    if code == 0:
        return "unknown" if negative else "native_login_confirmed"
    return "unknown" if positive else "no"


def _unique_pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def _invalid_constant(_):
    raise ValueError("nonfinite")


def classify_claude_auth(code: int | None, data: str) -> str:
    """Claude auth status: strict JSON and exact documented authMethod value.

    'claude.ai' indicates account login only. Alternative authentication
    methods are returned as fixed labels; none proves a paid entitlement.
    """
    if not _valid(code, data):
        return "unknown"
    try:
        row = json.loads(data.strip(), object_pairs_hook=_unique_pairs,
                         parse_constant=_invalid_constant)
    except (ValueError, RecursionError):
        return "unknown"
    if type(row) is not dict:
        return "unknown"
    logged = row.get("loggedIn")
    method = row.get("authMethod")
    if type(logged) is not bool or type(method) is not str:
        return "unknown"
    if code == 1:
        return "no" if logged is False and method == "none" else "unknown"
    if logged is not True:
        return "unknown"
    if method == "claude.ai":
        return "native_login_confirmed"
    return method if method in _OTHER_CLAUDE else "unknown"
