"""Z7 Google evidence contract. Synthetic fixtures only; no network or credentials.

The transport is an injected in-memory callable. Evidence in its return
value is fixture data, never proof of a real Google invocation.
"""
import json
from dataclasses import dataclass, field

MODEL = "gemini-4-neon"
LEVELS = frozenset({"low", "medium", "high", "xhigh"})
PROVIDER = "google"
MAX_PROMPT_BYTES = 32768
MAX_RESPONSE_BYTES = 131072

_UNREPORTED_REASONS = frozenset({
    "unverified", "malformed_envelope", "unexpected_transport", "malformed_status",
    "quota_limited", "transport_refused", "malformed_response",
    "model_version_missing_or_invalid", "effective_effort_unattestable",
    "transport_timeout", "transport_error",
})
_MATCHED_RESPONSE_REASONS = frozenset({
    "blocked_prompt", "missing_candidate", "incomplete_or_filtered",
    "malformed_candidate", "missing_final_text", "effective_effort_unattested",
})


@dataclass(frozen=True)
class GoogleEvidence:
    requested_model: str
    requested_effort: str
    reported_model_version: str | None = None
    reported_effort: str | None = field(default=None, init=False)
    response_id_present: bool = False
    model_match: bool | None = None
    effort_match: bool | None = field(default=None, init=False)
    status: str = field(default="blocked", init=False)
    reason: str = "unverified"
    verification: str = field(default="unverified", init=False)
    identity_attested: bool = field(default=False, init=False)
    verified_live: bool = field(default=False, init=False)
    evidence_kind: str = field(default="synthetic_fixture", init=False)

    def __post_init__(self):
        if (type(self.requested_model) is not str or self.requested_model != MODEL
                or type(self.requested_effort) is not str or self.requested_effort not in LEVELS):
            raise ValueError("unsupported exact fixture route")
        if type(self.reason) is not str:
            raise ValueError("invalid fixture reason")
        if self.reason in _UNREPORTED_REASONS:
            expected_model, expected_match, expected_id = None, None, False
        elif self.reason == "model_version_mismatch":
            expected_model, expected_match, expected_id = None, False, False
        elif self.reason == "response_id_missing":
            expected_model, expected_match, expected_id = MODEL, True, False
        elif self.reason in _MATCHED_RESPONSE_REASONS:
            expected_model, expected_match, expected_id = MODEL, True, True
        else:
            raise ValueError("invalid fixture reason")
        model_matches = (self.reported_model_version is None if expected_model is None
                         else type(self.reported_model_version) is str
                         and self.reported_model_version == expected_model)
        if (not model_matches or self.model_match is not expected_match
                or self.response_id_present is not expected_id):
            raise ValueError("inconsistent fixture metadata")


def build_fixture_request(model, effort, prompt, *, max_output_tokens=256):
    if type(model) is not str or model != MODEL:
        raise ValueError("unsupported exact model identifier")
    if type(effort) is not str or effort not in LEVELS:
        raise ValueError("unsupported explicit thinking level")
    if type(prompt) is not str or not prompt.strip() or len(prompt.encode("utf-8")) > MAX_PROMPT_BYTES:
        raise ValueError("invalid fixture prompt")
    if type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 4096:
        raise ValueError("invalid fixture output limit")
    return {
        "provider": PROVIDER, "model": model,
        "body": {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                 "generationConfig": {"thinkingConfig": {"thinkingLevel": effort.upper()},
                                      "maxOutputTokens": max_output_tokens}},
        "mode": "fixture",
    }


def inspect_fixture(model, effort, raw):
    if type(model) is not str or model != MODEL or type(effort) is not str or effort not in LEVELS:
        raise ValueError("unsupported exact fixture route")
    def evidence(reason, **kwargs):
        return GoogleEvidence(model, effort, reason=reason, **kwargs)
    if type(raw) is not dict or set(raw) != {"provider", "mode", "status_code", "body"}:
        return evidence("malformed_envelope")
    if raw["provider"] != PROVIDER or raw["mode"] != "fixture":
        return evidence("unexpected_transport")
    code = raw["status_code"]
    if type(code) is not int:
        return evidence("malformed_status")
    if code != 200:
        return evidence("quota_limited" if code == 429 else "transport_refused")
    body = raw["body"]
    try:
        if type(body) is not dict or len(json.dumps(body, allow_nan=False).encode("utf-8")) > MAX_RESPONSE_BYTES:
            return evidence("malformed_response")
    except (ValueError, TypeError, RecursionError, UnicodeError):
        return evidence("malformed_response")
    version = body.get("modelVersion")
    if type(version) is not str or not version or len(version) > 256 or not version.isascii() or not all(c.isalnum() or c in ".-_" for c in version):
        return evidence("model_version_missing_or_invalid")
    # Retain only the exact expected allowlisted version, not arbitrary strings.
    if version != model:
        return evidence("model_version_mismatch", model_match=False)
    info = {"reported_model_version": version, "model_match": True,
            "response_id_present": type(body.get("responseId")) is str and bool(body["responseId"].strip())}
    if not info["response_id_present"]:
        return evidence("response_id_missing", **info)
    feedback = body.get("promptFeedback", {})
    if type(feedback) is not dict or feedback.get("blockReason", "BLOCK_REASON_UNSPECIFIED") != "BLOCK_REASON_UNSPECIFIED":
        return evidence("blocked_prompt", **info)
    candidates = body.get("candidates")
    if type(candidates) is not list or len(candidates) != 1 or type(candidates[0]) is not dict:
        return evidence("missing_candidate", **info)
    cand = candidates[0]
    if cand.get("finishReason") != "STOP":
        return evidence("incomplete_or_filtered", **info)
    content = cand.get("content")
    parts = content.get("parts") if type(content) is dict and content.get("role") == "model" else None
    if type(parts) is not list or not parts or any(type(p) is not dict or set(p) - {"text", "thought", "thoughtSignature"} or type(p.get("text")) is not str or type(p.get("thought", False)) is not bool for p in parts):
        return evidence("malformed_candidate", **info)
    if not any(type(p.get("text")) is str and p["text"].strip() and not p.get("thought") for p in parts):
        return evidence("missing_final_text", **info)
    # No documented GenerateContent response field attests effective thinking level.
    # An injected field, thought-token count, or text claim does not change this.
    return evidence("effective_effort_unattested", **info)


def run_fixture(model, effort, prompt, transport, *, max_output_tokens=256, require_verified_pair=True):
    request = build_fixture_request(model, effort, prompt, max_output_tokens=max_output_tokens)
    if require_verified_pair is not False:
        return GoogleEvidence(model, effort, reason="effective_effort_unattestable")
    if not callable(transport):
        raise ValueError("fixture transport required")
    try:
        raw = transport(request)
    except TimeoutError:
        return GoogleEvidence(model, effort, reason="transport_timeout")
    except Exception:
        return GoogleEvidence(model, effort, reason="transport_error")
    return inspect_fixture(model, effort, raw)

def run_compiled_fixture(compiled, transport, *, require_verified_pair=True):
    """Reuse the pinned task protocol's canonical-route checks, without changing its receipts."""
    from .task_protocol import _unpack
    _unpack(compiled)
    route = compiled["route"]
    if route["provider"] != PROVIDER or route["tool_grants"]:
        raise ValueError("unsupported route for text-only fixture")
    return run_fixture(route["model"], route["effort"], compiled["prompt"], transport,
                       require_verified_pair=require_verified_pair)
