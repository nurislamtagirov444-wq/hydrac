"""Build only documented local CLI arguments; never starts programs.

The caller supplies a trusted, current, account-specific model catalog and has
already verified each native binary and official login. This module validates
shape and exact selections, not provenance, authentication or applied effort.
The runner must independently guard billing, configuration, working directory,
environment, executable identity and permissions. Never execute via a shell.

Docs:
  https://antigravity.google/docs/cli/reference/
  https://antigravity.google/docs/cli/headless/
  https://antigravity.google/docs/cli/modes/
  https://antigravity.google/docs/cli/commands/effort/
  https://antigravity.google/docs/settings/?tab=cli
  https://developers.openai.com/codex/cli/reference/
  https://developers.openai.com/codex/config-reference/
  https://code.claude.com/docs/en/cli-reference
"""
from __future__ import annotations

import json
import re

_NAMES = {"agy": "agy.exe", "codex": "codex.exe", "claude": "claude.exe"}
_MODES = {
    "agy": frozenset({"plan"}),
    "claude": frozenset({"plan"}),
    "codex": frozenset({"read-only", "workspace-write"}),
}
_EFFORTS = {
    "agy": frozenset({"low", "medium", "high", "xhigh", "max"}),
    "codex": frozenset({"low", "medium", "high", "xhigh", "max", "ultra"}),
    # ultracode also enables orchestration, not just effort. Not a supported route.
    "claude": frozenset({"low", "medium", "high", "xhigh", "max"}),
}
_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_ABS_WINDOWS = re.compile(r"[A-Za-z]:[\\/].+\Z")
_BAD_SEGMENT = frozenset('<>:"|?*')
_RESERVED = frozenset({"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
                      *(f"COM{i}" for i in range(1,10)), *(f"LPT{i}" for i in range(1,10)),
                      "COM¹", "COM²", "COM³", "LPT¹", "LPT²", "LPT³"})
_AGY_SETTINGS = {
    # "strict" requires review of all tools, even an allow-rule match.
    # In unattended headless sessions no approval host is supplied.
    "toolPermission": "strict",
    "useG1Credits": False,
    "modelProvider": "",
    "allowNonWorkspaceAccess": False,
    "artifactReviewPolicy": "asks-for-review",
}


def _local_segments(path: str) -> list[str]:
    """Accept an exact absolute local Windows path, not UNC/device/traversal."""
    if type(path) is not str or len(path) > 2048 or not _ABS_WINDOWS.fullmatch(path):
        raise ValueError("use an absolute local Windows executable path")
    if any(ord(c) < 32 or ord(c) == 127 for c in path):
        raise ValueError("invalid executable path")
    parts = re.split(r"[\\/]", path[3:])
    for part in parts:
        if (not part or part in {".", ".."} or part.endswith((" ", "."))
                or any(c in _BAD_SEGMENT for c in part)
                or part.split(".", 1)[0].upper() in _RESERVED):
            raise ValueError("invalid executable path component")
    return parts


def _check_prompt(prompt: str) -> None:
    if type(prompt) is not str or not prompt.strip() or prompt.lstrip().startswith("/"):
        raise ValueError("nonempty text prompt required; slash commands not supported")
    if any((ord(c) < 32 and c not in "\r\n\t") or ord(c) == 127 for c in prompt):
        raise ValueError("prompt contains invalid control characters")
    try:
        size = len(prompt.encode("utf-8", errors="strict"))
    except UnicodeError as exc:
        raise ValueError("invalid prompt encoding") from exc
    if size > 65536:
        raise ValueError("prompt exceeds 65536 UTF-8 bytes")


def _check_catalog(provider: str, model: str, effort: str, catalog: dict | None) -> None:
    if type(model) is not str or not _MODEL_ID.fullmatch(model):
        raise ValueError("exact machine model ID required")
    if type(effort) is not str or effort not in _EFFORTS[provider]:
        raise ValueError("effort not supported by this route")
    if type(catalog) is not dict:
        raise ValueError("a confirmed account model catalog is required")
    models = catalog.get(provider)
    if type(models) is not dict or not 1 <= len(models) <= 256:
        raise ValueError("confirmed provider catalog missing or invalid")
    offers = models.get(model)
    if (type(offers) is not list or not 1 <= len(offers) <= len(_EFFORTS[provider])
            or any(type(x) is not str or x not in _EFFORTS[provider] for x in offers)
            or len(set(offers)) != len(offers)):
        raise ValueError("selected model is absent or has invalid effort evidence")
    if effort not in offers:
        raise ValueError("selected effort is not confirmed for this exact model")


def build(provider: str, executable: str, model: str, effort: str, mode: str,
          prompt: str, catalog: dict | None = None, *,
          codex_script: str | None = None) -> tuple[list[str], str | None]:
    """Return argv and stdin data for one invocation. Raises ValueError on refusal.

    Windows native executables only. codex_script is reserved for compatibility,
    but always refused: the verified native binary is available, so Node shims
    are unnecessary. No shell wrappers, account switching or automatic fallback.

    AGY and Claude plan modes are provider-level planning, not OS isolation.
    AGY uses one documented stream-JSON user message and EOF. It explicitly
    disables credit fallback and requires review of every tool action.
    Codex requests its documented sandbox, OpenAI provider and no escalation.
    Actual model/effort acceptance and any provider billing remain unverified
    until checked by the runner; this is only an argument builder.
    """
    if type(provider) is not str or provider not in _NAMES:
        raise ValueError("unknown official CLI route")
    if type(mode) is not str or mode not in _MODES[provider]:
        raise ValueError("unsupported permission mode for this provider")
    if codex_script is not None:
        raise ValueError("native CLI required; Node or script routes are disabled")
    parts = _local_segments(executable)
    if parts[-1].lower() != _NAMES[provider]:
        raise ValueError("official native executable basename required")
    _check_catalog(provider, model, effort, catalog)
    _check_prompt(prompt)

    if provider == "codex":
        argv = [executable, "exec", "--ignore-user-config", "--sandbox", mode, "--model", model,
                "-c", f'model_reasoning_effort="{effort}"',
                "-c", 'model_provider="openai"',
                "-c", 'forced_login_method="chatgpt"',
                "-c", 'chatgpt_base_url="https://chatgpt.com/backend-api/"',
                "-c", 'openai_base_url="https://api.openai.com/v1"',
                "-c", 'analytics.enabled=false',
                "-c", 'approval_policy="never"', "--json", "-"]
        return argv, prompt
    if provider == "agy":
        argv = [executable, "--input-format", "stream-json",
                "--output-format", "stream-json", "--mode", "plan",
                "--model", model, "--effort", effort,
                "--settings", json.dumps(_AGY_SETTINGS, separators=(",", ":"))]
        data = json.dumps({"event": "user", "message": {"content": prompt}},
                          ensure_ascii=False, separators=(",", ":")) + "\n"
        return argv, data
    # Official local Claude Code, stdin prompt, not cloud session or API shim.
    argv = [executable, "-p", "--output-format", "json", "--model", model,
            "--effort", effort, "--permission-mode", "plan",
            "--disable-slash-commands", "--tools", "Read,Glob,Grep",
            "--disallowedTools", "mcp__*"]
    return argv, prompt
