"""Z7 planning: public Google catalog, budget estimate and explicit handoff.
Offline only. No account login, secrets, network calls or automatic fallback.
"""
import argparse
import json
from pathlib import Path

MODEL = "gemini-4-neon"
LEVELS = ("low", "medium", "high", "xhigh")
CONTEXT_LIMIT = 1048576
SYNC_LIMIT = 65536
CATALOG_AS_OF = "2026-12-23"
MODEL_URL = "https://aistudio.google.com/models/neon"
STUDIO_URL = "https://aistudio.google.com/prompts/new_chat?model=gemini-4-neon"
THINKING_URL = "https://aistudio.google.com/docs/thinking"
PRICE_URL = "https://aistudio.google.com/docs/pricing#gemini-4-neon"
AUTH_URL = "https://aistudio.google.com/docs/cli#authentication"
RETIRED_URL = "https://developers.google.com/gemini-code-assist/docs/deprecations/code-assist-individuals"

def estimate_micro_usd(service, input_tokens, max_output_tokens):
    """Illustrative text-only nominal tariff; output includes thinking tokens."""
    if type(input_tokens) is not int or type(max_output_tokens) is not int:
        raise ValueError("integer token bounds required")
    if not (1 <= input_tokens < CONTEXT_LIMIT and 1 <= max_output_tokens <= SYNC_LIMIT
            and input_tokens + max_output_tokens <= CONTEXT_LIMIT):
        raise ValueError("outside supported synchronous context bound")
    rates = {"standard": (6, 30), "batch": (3, 15)}
    if service not in rates:
        raise ValueError("unsupported service tier")
    a,b = rates[service]
    return (a*input_tokens + b*max_output_tokens + 1)//2

def plan(route, model, effort, *, policy="strict_attested", input_tokens=1000,
         max_output_tokens=4096, budget_micro_usd=0, paid_authorized=False):
    """Return a non-executable route plan. No user/account identity is inferred."""
    if model != MODEL or effort not in LEVELS:
        raise ValueError("exact official model ID and supported effort required; no alias substitution")
    if policy not in ("strict_attested", "request_config_verified"):
        raise ValueError("explicit verification policy required")
    if type(budget_micro_usd) is not int or budget_micro_usd < 0 or type(paid_authorized) is not bool:
        raise ValueError("invalid explicit budget")
    result = {"route": route, "model": model, "effort": effort, "catalog_as_of": CATALOG_AS_OF,
              "policy": policy, "account_verified": False, "runtime_model_verified": False,
              "applied_effort_verified": False, "network_calls": 0, "dispatch": False,
              "source": [MODEL_URL, THINKING_URL, PRICE_URL], "blockers": []}
    # Validate context/token estimate even when planning a manual handoff.
    estimate_micro_usd("standard", input_tokens, max_output_tokens)
    if route == "studio_ui":
        result.update({"mode": "manual_handoff", "url": STUDIO_URL,
                       "consumer_entitlement": "Google AI Pro/Ultra in Studio; individual entitlement unverified",
                       "price_estimate_micro_usd": None})
        result["blockers"].append("select and verify exact model and effort in the authorized visible UI; no supported automated attestation")
    elif route == "aninexus_ui":
        result.update({"mode": "manual_handoff", "price_estimate_micro_usd": None})
        result["blockers"].append("AniNexus profile/alias is not a verified Google model or thinking setting")
    elif route in ("api_standard", "api_batch", "api_oauth"):
        tier = "batch" if route == "api_batch" else "standard"
        price = estimate_micro_usd(tier,input_tokens,max_output_tokens)
        result.update({"mode":"official_developer_project","service_tier":tier,
                       "price_estimate_micro_usd":price,
                       "free_tier_available":False,
                       "billing_separate_from_google_ai_pro":True,
                       "cost_estimate_only":True})
        if not paid_authorized or budget_micro_usd < price:
            result["blockers"].append("paid Neon API requires explicit authorization and adequate budget")
        result["blockers"].append("authorized project credential, account tier, provider modelVersion and config evidence must be verified")
        if route == "api_oauth":
            result["source"].append(AUTH_URL)
    elif route == "legacy_consumer_cli":
        result.update({"mode":"unavailable", "source":[RETIRED_URL]})
        result["blockers"].append("consumer Google login of legacy Gemini CLI ended June 18, 2026")
    else:
        raise ValueError("unsupported route")
    if policy == "strict_attested":
        result["blockers"].append("independent attestation of applied thinking effort unavailable")
    else:
        result["blockers"].append("config-only is weaker; no claim of actual internal effort or authorization to dispatch")
    return result

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--route",default="studio_ui",choices=("studio_ui","aninexus_ui","api_standard","api_batch","api_oauth","legacy_consumer_cli"))
    parser.add_argument("--model",default=MODEL)
    parser.add_argument("--effort",required=True)
    parser.add_argument("--policy",default="strict_attested",choices=("strict_attested","request_config_verified"))
    parser.add_argument("--input-tokens",type=int,default=1000)
    parser.add_argument("--max-output-tokens",type=int,default=4096)
    parser.add_argument("--budget-micro-usd",type=int,default=0)
    parser.add_argument("--paid-authorized",action="store_true",help="planning flag only; cannot initiate billing")
    a=parser.parse_args()
    try:
        result=plan(a.route,a.model,a.effort,policy=a.policy,input_tokens=a.input_tokens,
                    max_output_tokens=a.max_output_tokens,budget_micro_usd=a.budget_micro_usd,paid_authorized=a.paid_authorized)
    except ValueError as e:
        parser.error(str(e))
    print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=="__main__":
    main()
