"""Pure Studio UI-observation evidence; no I/O, dispatch, or attestation.

A trusted operator reports selectors and the response nonce from the visible UI.
Callers must reserve the real request and bind both digests before any submission.
This module cannot verify the operator's assertions, provider response metadata,
billing, artifact authenticity, request uniqueness, or durable lease state.
The payload digest is externally supplied; validating its format is not proof
that it binds the observed response to the actual submission. Persist/finalize externally;
a repeated call here is not a new authorization or a replay mechanism.
"""
from dataclasses import dataclass, field
import hashlib
import hmac
import re

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z", re.ASCII)
_SHA256 = re.compile(r"[a-f0-9]{64}\Z", re.ASCII)
_NONCE = re.compile(r"[a-f0-9]{32}\Z", re.ASCII)
_MODEL = "gemini-4-neon"
_OBSERVED_LABELS = {"High": "high", "Extra High": "xhigh"}


def _need(condition, reason):
    if not condition:
        raise ValueError(reason)


@dataclass(frozen=True)
class UIConfigObservation:
    request_id: str
    source: str
    requested_model: str
    requested_effort: str
    observed_model: str
    observed_effort_label: str
    no_api_key_selected: bool
    expected_nonce_sha256: str
    payload_sha256: str
    policy: str
    ui_observation_authorized: bool

    def __post_init__(self):
        _need(type(self.request_id) is str and _ID.fullmatch(self.request_id),
              "invalid_request_id")
        _need(type(self.policy) is str and self.policy == "ui_observed"
              and self.ui_observation_authorized is True,
              "explicit_ui_observation_authorization_required")
        _need(type(self.source) is str and self.source == "studio_ui",
              "unsupported_ui_source")
        _need(type(self.requested_model) is str and self.requested_model == _MODEL
              and type(self.observed_model) is str
              and self.observed_model == self.requested_model,
              "model_selection_mismatch")
        _need(type(self.requested_effort) is str
              and self.requested_effort in ("high", "xhigh")
              and type(self.observed_effort_label) is str
              and _OBSERVED_LABELS.get(self.observed_effort_label) == self.requested_effort,
              "effort_selection_mismatch")
        _need(self.no_api_key_selected is True, "no_key_selection_not_observed")
        _need(type(self.expected_nonce_sha256) is str
              and _SHA256.fullmatch(self.expected_nonce_sha256), "invalid_nonce_digest")
        _need(type(self.payload_sha256) is str
              and _SHA256.fullmatch(self.payload_sha256), "invalid_payload_digest")

    @property
    def observed_effort(self):
        return _OBSERVED_LABELS[self.observed_effort_label]


def validate_ui_preflight(*, request_id, source, requested_model, requested_effort,
                          observed_model, observed_effort_label, no_api_key_selected,
                          expected_nonce_sha256, payload_sha256, policy="strict_attested",
                          ui_observation_authorized=False):
    """Validate all UI selection facts, without granting dispatch permission.

    The expected nonce is an opaque 128-bit hexadecimal value chosen for one
    request outside this module; store only its SHA-256 digest. The payload
    digest must come from the exact submitted text including that unique nonce.
    The host must enforce uniqueness and reserve the digest before submitting.
    """
    return UIConfigObservation(
        request_id, source, requested_model, requested_effort, observed_model,
        observed_effort_label, no_api_key_selected, expected_nonce_sha256,
        payload_sha256, policy, ui_observation_authorized,
    )


@dataclass(frozen=True)
class UIObservationReceipt:
    config: UIConfigObservation
    state: str
    reason: str
    response_present: bool | None
    nonce_match: bool | None
    evidence_kind: str = field(default="ui_observed", init=False)
    runtime_model: str | None = field(default=None, init=False)
    runtime_effort: str | None = field(default=None, init=False)
    model_identity_attested: bool = field(default=False, init=False)
    applied_effort_verified: bool = field(default=False, init=False)
    additional_cost_verified: bool = field(default=False, init=False)
    payload_binding_verified: bool = field(default=False, init=False)
    verified_live: bool = field(default=False, init=False)
    retry_allowed: bool = field(default=False, init=False)

    def __post_init__(self):
        _need(type(self.config) is UIConfigObservation, "validated_ui_config_required")
        _need(type(self.state) is str and type(self.reason) is str, "invalid_receipt_state")
        allowed = {
            "ui_response_observed": ("received_ui_observed", True, True),
            "submission_outcome_unknown": ("unknown", None, None),
            "invalid_outcome": ("unknown", None, None),
            "invalid_response_observation": ("unknown", None, None),
            "response_missing": ("unknown", False, None),
            "nonce_mismatch": ("unknown", True, False),
        }
        expected = allowed.get(self.reason)
        _need(expected is not None and self.state == expected[0]
              and self.response_present is expected[1]
              and self.nonce_match is expected[2], "inconsistent_receipt_state")


def inspect_ui_observation(config, *, outcome, response_present, observed_nonce=None):
    """Classify a literal operator observation; never infer provider facts.

    observed_nonce must be copied from the response, not echoed from the
    request by the caller. Neither nonce nor response contents are persisted.
    An absent/mismatched nonce or uncertain outcome remains unknown, even if
    the provider may have processed the request. No automatic replay.
    """
    _need(type(config) is UIConfigObservation, "validated_ui_config_required")

    def unknown(reason, present=None, matched=None):
        return UIObservationReceipt(config, "unknown", reason, present, matched)

    if type(outcome) is not str or outcome not in ("received", "unknown"):
        return unknown("invalid_outcome")
    if outcome == "unknown":
        return unknown("submission_outcome_unknown")
    if type(response_present) is not bool:
        return unknown("invalid_response_observation")
    if not response_present:
        return unknown("response_missing", False)
    matched = (
        type(observed_nonce) is str
        and bool(_NONCE.fullmatch(observed_nonce))
        and hmac.compare_digest(
            hashlib.sha256(observed_nonce.encode("ascii")).hexdigest(),
            config.expected_nonce_sha256,
        )
    )
    if not matched:
        return unknown("nonce_mismatch", True, False)
    return UIObservationReceipt(config, "received_ui_observed",
                                "ui_response_observed", True, True)


def validate_bound_ui(config, intent, *, observed_binding, observed_context):
    """Match the independently host-observed route and context to one intent.

    Labels and digests correlate supplied observations, not live identity or
    provider execution. The caller must obtain observations independently and
    enforce current user consent. No external action or credential access.
    """
    from .delivery_contract import DeliveryIntent
    _need(type(config) is UIConfigObservation and type(intent) is DeliveryIntent,
          "validated_ui_intent_required")
    _need(intent.transport == "ui_observed" and intent.provider == "studio_ui"
          and intent.operation_id == config.request_id
          and intent.model == config.requested_model
          and intent.effort == config.requested_effort
          and hmac.compare_digest(intent.payload_sha256, config.payload_sha256)
          and hmac.compare_digest(intent.nonce_sha256, config.expected_nonce_sha256),
          "ui_intent_mismatch")
    for observed, expected, code in (
        (observed_binding, intent.binding, "ui_route_binding_mismatch"),
        (observed_context, intent.context_binding, "ui_context_binding_mismatch"),
    ):
        _need(type(observed) is dict and observed.keys() == expected.keys()
              and all(type(observed[k]) is type(v) and observed[k] == v
                      for k, v in expected.items()), code)
    return True
