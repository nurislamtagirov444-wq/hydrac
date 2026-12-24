"""Pure cloud task profile selection, following tool_router/team_policy planning guards.

No dispatch, authority, runtime attestation, token count, billing or capacity claim.
"""

_MODEL = "gpt-6.3-astra"
_SELECTABLE = ("high", "xhigh")
_CATALOG_EFFORTS = ("none", "minimal", "low", "medium", "max", "ultra", "persistent") + _SELECTABLE


def _result(reason, effort=None):
    planned = effort is not None
    return {
        "status": "planned" if planned else "blocked",
        "reason": reason,
        "model": _MODEL if planned else None,
        "effort": effort,
        "dispatch": False,
        "authority_granted": False,
        "runtime_attested": False,
        "actual_tokens": None,
    }


def select_profile(
    task_complexity,
    *,
    requested_effort=None,
    catalog_model,
    catalog_efforts,
    owner_authorized,
    supports_send,
    prior_outcome,
    require_runtime_attestation=False,
) -> dict:
    """Select an exact supported profile without authorizing execution.

    Checks run in deterministic order, starting with prior outcome,
    authorization, send support and runtime attestation requirements.
    The host remains responsible for authorization, reservation and invocation.
    """
    if type(prior_outcome) is not str or prior_outcome not in ("none", "settled"):
        return _result("prior_outcome_hold")
    if owner_authorized is not True:
        return _result("owner_authorization_required")
    if supports_send is not True:
        return _result("send_unsupported")
    if type(require_runtime_attestation) is not bool:
        return _result("invalid_attestation_flag")
    if require_runtime_attestation:
        return _result("runtime_attestation_unavailable")

    if type(task_complexity) is not str or task_complexity not in (
        "routine", "complex"
    ):
        return _result("invalid_task_complexity")

    if requested_effort is None:
        effort = "high" if task_complexity == "routine" else "xhigh"
    elif type(requested_effort) is str and requested_effort in _SELECTABLE:
        effort = requested_effort
    else:
        return _result("invalid_requested_effort")

    if type(catalog_model) is not str or catalog_model != _MODEL:
        return _result("catalog_model_mismatch")

    if (
        type(catalog_efforts) is not list
        or len(catalog_efforts) > len(_CATALOG_EFFORTS)
    ):
        return _result("invalid_catalog_efforts")

    seen = set()
    for item in catalog_efforts:
        if type(item) is not str or item not in _CATALOG_EFFORTS or item in seen:
            return _result("invalid_catalog_efforts")
        seen.add(item)

    if effort not in seen:
        return _result("effort_unavailable")

    return _result("exact_supported_profile", effort)
