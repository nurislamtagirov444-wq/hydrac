# Z7 — supported AniNexus / ALLAI-CHAT staging bridge

Source review on the owner's existing Windows installation: application README documents vertical isolated sessions and built-in prompt broadcasting, with insert-only by default and optional submit. The locally exposed preload is `window.allai.getState()` and `window.allai.broadcastPrompt(text, submit, tabIds, newChat)`; shared types list provider IDs `gemini` and `aistudio`, tab IDs, and per-tab result `ok` / optional `submitted`. The app does not expose a documented model or thinking-level setter or provider-signed execution receipt through these methods. No session files, cookies, account labels or provider private endpoints were inspected or copied.

`integrations/aninexus/google-stage.cjs` accepts this documented bridge in a trusted renderer (not a third-party webpage). Discover returns only opaque local Google tab IDs and route type. Create explicit assignments with requested `gemini-4-neon` + `high`/`xhigh`, distinct authorized tab IDs, task IDs and prompt text. One insert-only broadcast per identical prompt; different prompts stay separate, no unintended provider or account fallback. Fresh chat, never automatic submit. If app reports an uncertain result, stop remaining groups and do not retry automatically. This enables fast preparation across existing accounts, but it does not attest entitlement, actual selected model or execution, and cannot use an inaccessible desktop.

## Integration example (trusted host, no secrets)
```js
const {discoverGoogleTabs, stageGoogleBatch} = require("./integrations/aninexus/google-stage.cjs");
// "allai" is the existing app's documented context bridge, NOT a provider session.
const available = discoverGoogleTabs(await allai.getState());
// Explicit user-authorized task assignment only: use a real tab ID observed above.
const result = await stageGoogleBatch(allai, [
  {requestId:"local-1", tabId:available[0].tabId, provider:available[0].provider,
   model:"gemini-4-neon", effort:"xhigh", prompt:"Review the assigned public code and return findings."}
], {stageOnlyAuthorized:true, reserveGroup: trustedDurableCoordinatorReserve});
```
The host must supply a durable reservation callback backed by the local GoogleQueue, returning true only after all request IDs are exclusively reserved. A refused/unknown reservation stops staging; a timeout remains reserved for explicit reconciliation. No in-memory callback is acceptable for live use. The returned status may be `inserted_review_required`, not provider task completion. Operator reviews visible High/XHigh and eligible subscription in each selected tab before submission. This cannot be silently promoted to live automatic dispatch.

## Family entitlement and quota
[Google AI Pro help](https://support.google.com/accounts/answer/16476811) confirms family sharing of eligible AI benefits. [Restrictions](https://support.google.com/googleone/answer/16105039) define specific eligibility, including Studio Neon. [Gemini Apps quota](https://support.google.com/gemini/answer/16275805) and Studio limits are distinct; do not infer a separate quota from an account label or automatically switch accounts to evade a cap. Keep user-owned eligible profiles explicit, honor shared budgets and errors. The existing GoogleQueue groups shared limits.

## Validation
`node --test integrations/aninexus/google-stage.test.cjs` uses only in-memory mocks of the documented app bridge. Live desktop app was detected, but accessibility/screenshot timed out and native session bridge was unavailable; local AI Hub gateway also refused connection. No claim that this source has been injected into the live app or that any model received a request. No restart, unfreeze, credential or account changes.
