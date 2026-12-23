# Z7: Google routing and acceptance

**As of December 23, 2026.** The official public model ID is `gemini-4-neon`; `high` and `xhigh` are real configuration options. A label in AniNexus is not proof of provider selection. Sources: [model](https://aistudio.google.com/models/neon), [thinking](https://aistudio.google.com/docs/thinking), [Neon introduction](https://aistudio.google.com/docs/whats-new-gemini-4-neon), [pricing](https://aistudio.google.com/docs/pricing#gemini-4-neon), [GenerateContent](https://aistudio.google.com/api-reference/generate-content).

| Route | Authorization | Economy | Evidence |
|---|---|---|---|
| Google AI Studio visible UI | Existing eligible Google AI Pro/Ultra account | Subscription interface allowance; individual eligibility/quota unknown | Visible selected config only, manual handoff; not applied effort attestation |
| AniNexus UI | Existing authorized profile | Cannot infer plan from labels | No documented exact model/effort readback confirmed; no auto-send |
| Gemini API / official project OAuth | Separate authorized project credentials | Neon paid, not covered by consumer UI subscription | modelVersion can be provider-reported; effort request/config not independent applied-mode proof |
| Gemini API batch | Same project and billing | Lower published token tariff, not low latency | Same attestation limit |
| Legacy consumer Gemini CLI | Retired consumer auth on 18 June 2026 | Not available; no unofficial reuse | Blocked |
| Antigravity | Excluded by owner | Not used | Not implemented |

## Entry points
`python -m ssfx.google_plan --route studio_ui --model gemini-4-neon --effort high` returns the official handoff URL and evidence gaps. It never submits. `--effort xhigh` is explicit, never an automatic quality fallback. The API/batch options estimate nominal text token cost; **no** key is requested, network is called, billing enabled or account switched. Output+thinking token costs included; estimates are not maximum provider charges. Live account verification, provider quote, per-project budget/rate limits and runtime attestation remain distinct.

The default policy is `strict_attested` and fails closed before dispatch when applied effort cannot be independently established. `request_config_verified` is a weaker, explicitly opt-in planning option only: validate advertised configuration and provider model version, never claim proof of private reasoning. No automatic fallback across model, effort, aliases, accounts, provider, or pricing. Unknown outcome is not automatically repeated. Keep prompts, credentials, UI account labels and personal transcripts outside public GitHub.

Economical scheduling: D2 receives 40% of independent assignments under the existing 30/40/30 plan only when all teams are available; absent D3 remains pending, not automatically reassigned to bypass quota. Within Google, do not rotate accounts to evade plan or shared project limits. Prefer one bounded high request; xhigh only when explicitly selected; batch only when user accepts latency and paid cost. UI entitled usage cannot substitute project API quota.

## Acceptance checklist
1. Exact model/effort advertised by authorized route; independent capability revision tied to account/project.
2. Authorized credential remains local; no session extraction or browser automation via undocumented endpoints.
3. User confirms any cost. Current free Neon API route unavailable.
4. Dispatch idempotency, rate and budget reserve; no unknown retry.
5. Official response identity evidence binds request; distinguish requested config from provider-reported modelVersion and actual applied effort.
6. Only a genuine provider receipt proving both requested model and applied effort can satisfy strict live verification. Current interface does not provide the latter. Fixture green does not complete live acceptance.
