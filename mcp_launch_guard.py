"""Offline owner-grant contract for a future trusted local MCP host.

This is NOT an owner-authentication method, an MCP tool, or a dispatcher.
A same-user STDIO client cannot prove that the human owner granted permission.
No public caller may invoke issuance; only a host-side independently verified
owner approval event may call issue_for_verified_owner with its trusted session
and freshly constructed Plan. No such approval source is implemented here.

Consumption only authorizes the exact approved plan once. It never authorizes
quota/identity changes, an arbitrary command, or a retry. The host must still
revalidate account/catalog/current scope and use the existing CLI JobStore
and execute gate. The host must use the exact same immutable Plan after the
grant is consumed; a new plan requires a different human-approved intent.
Lost grants are never restored after restart. No tokens or prompt data leave
this process through an MCP result. Not a defense against same-user code
injection or an owner process compromised by an arbitrary shell.
"""
from dataclasses import asdict
import hashlib
import hmac
import json
import math
import re
import secrets
from threading import Lock
from time import monotonic

from agent_cli import Plan, local_path

_SHA = re.compile(r"[0-9a-f]{64}")
_ALIAS = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
_TTL_SECONDS = 120
_MAX_JOBS = 128

def launch_capability():
    """Only factual read-only information, appropriate for existing MCP."""
    return {"tools_can_dispatch":False,"owner_approval_source_verified":False,
            "launch_state":"blocked","reason":"trusted_owner_approval_source_missing",
            "note":"Use owner-side CLI and existing native gates; no MCP launch."}

def _binding(plan, *, workspace_alias, enrolled_workspace, catalog_sha256,
             account_fingerprint, trusted_client_session):
    if type(plan) is not Plan or plan.provider!="codex" or plan.mode!="read-only" or plan.profile_label!="current":
        raise ValueError("only a current-account read-only Codex plan is eligible")
    if any(type(x) is not str or not _ALIAS.fullmatch(x) for x in
           (plan.job_id,workspace_alias,trusted_client_session)):
        raise ValueError("invalid scope or trusted session")
    if any(type(x) is not str or not _SHA.fullmatch(x) for x in
           (plan.prompt_sha256,plan.sha256,catalog_sha256,account_fingerprint)):
        raise ValueError("missing exact metadata binding")
    try:
        root=local_path(enrolled_workspace)
    except (ValueError,OSError) as exc:
        raise ValueError("enrolled workspace unavailable") from None
    if not root.is_dir() or str(root)!=plan.workspace:
        raise ValueError("exact enrolled workspace required")
    if type(plan.timeout_s) is not int or not 1<=plan.timeout_s<=3600:
        raise ValueError("invalid plan timeout")
    if (type(plan.argv) is not tuple or not plan.argv or len(plan.argv)>256
        or any(type(x) is not str or len(x)>8192 for x in plan.argv)):
        raise ValueError("invalid plan command")
    if type(plan.stdin_text) is not str or not plan.stdin_text.strip() or len(plan.stdin_text)>262144:
        raise ValueError("invalid plan input")
    for x in (plan.model,plan.effort,plan.version,plan.executable,plan.result_dir):
        if type(x) is not str or not x or len(x)>1024:
            raise ValueError("invalid plan field")
    # Hash the complete Plan, including internally generated argv and stdin.
    # Do not log, return or persist the preimage.
    data={"plan":asdict(plan),"scope_alias":workspace_alias,
          "account":account_fingerprint,"catalog":catalog_sha256,
          "session":trusted_client_session}
    return hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=True,
          separators=(",",":"),allow_nan=False).encode("ascii")).hexdigest()

class GrantRegistry:
    """Ephemeral host-side permit table; never a job ledger or authority source."""
    def __init__(self, *, clock=monotonic):
        self._clock=clock
        self._last=None
        self._closed=False
        self._lock=Lock()
        self._grants={}

    def _time(self):
        try:
            now=self._clock()
            ok=type(now) in (float,int) and math.isfinite(now) and (self._last is None or now>=self._last)
        except Exception:
            ok=False
        if not ok:
            self._closed=True
            return None
        self._last=now
        return now

    def issue_for_verified_owner(self, plan, **binding_context):
        """HOST ONLY after an independently verified human-owner approval.

        No client assertion, MCP call, same-user file or shell command is a
        verified owner event on its own. There is deliberately no caller-facing
        authentication or command registration here.
        """
        digest=_binding(plan,**binding_context)
        with self._lock:
            now=self._time()
            if self._closed or now is None or len(self._grants)>=_MAX_JOBS:
                raise ValueError("grant registry unavailable")
            if plan.job_id in self._grants:
                raise ValueError("job already approved; no repeat")
            token=secrets.token_urlsafe(32)
            self._grants[plan.job_id]=(token,digest,now+_TTL_SECONDS)
            return token

    def consume(self, token, plan, **binding_context):
        """Consume before dispatch; fail closed. No result or dispatch is produced."""
        if type(token) is not str or not _TOKEN.fullmatch(token):
            return False
        try:
            digest=_binding(plan,**binding_context)
        except (ValueError,OSError,TypeError,OverflowError):
            return False
        with self._lock:
            now=self._time()
            if self._closed or now is None:
                return False
            row=self._grants.get(plan.job_id)
            if row is None:
                return False
            expected,approved,expires=row
            if expected is None:
                return False
            if now>=expires:
                self._grants[plan.job_id]=(None,approved,expires)
                return False
            if not (hmac.compare_digest(expected,token) and hmac.compare_digest(approved,digest)):
                return False
            # Keep a process-lifetime tombstone so consumed IDs cannot be reissued.
            self._grants[plan.job_id]=(None,approved,expires)
            return True

    def revoke_all(self):
        """Close the current host session permanently; no future grant issuance."""
        with self._lock:
            self._closed=True
            self._grants={job_id:(None,approved,expires)
                          for job_id,(_,approved,expires) in self._grants.items()}
