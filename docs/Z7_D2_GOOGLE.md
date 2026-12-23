# Z7 / D2 B07 — Google capability and evidence
Status: offline fixture contract, not live integration. Base e639b84c59923f98f35c23472b85582aa8d4ef0e.
No credentials, browser session, authentication, connection, API call, paid services or quota
circumvention are implemented, used or authorized by this package.

- Consumer Gemini CLI sign-in using personal Google AI Pro/Ultra credentials ceased serving on 18 June 2026.
  The old OAuth route and its quota are not a current entitlement. See [Google notice](https://developers.google.com/gemini-code-assist/docs/deprecations/code-assist-individuals).
- An AI Studio web-plan benefit is distinct from a developer API project's billing and limits.
  See [plan differences](https://aistudio.google.com/docs/google-ai-plans) and [API quotas](https://aistudio.google.com/docs/rate-limits).
  Quotas are project/model/tier scoped; do not aggregate accounts or keys to work around limits.
- Google documents explicit stable ID `gemini-4-neon` and levels low, medium, high, xhigh.
  Display label “Neon” alone is not evidence that a call used that ID. [Model documentation](https://aistudio.google.com/docs/models/gemini-4-neon)
  lists no free API tier, so no API is called here. Recheck [pricing](https://aistudio.google.com/docs/pricing) before any separately approved eligible integration; the Standard rates listed at review time were $3/M input and $15/M output (thinking included).
- [Thinking guide](https://aistudio.google.com/docs/thinking?generate-content=true) and [GenerateContent response contract](https://aistudio.google.com/api-reference/generate-content)
  distinguish a requested thinking level, returned modelVersion and response ID, and thinking token usage.
  None of these alone attests actual reasoning level. A version match is not an immutable model identity proof.
- Google AI Studio and Gemini Developer API require eligible adult users and supported regions;
  see [terms](https://aistudio.google.com/docs/terms#age-requirements) and [regions](https://aistudio.google.com/docs/available-regions).
  Do not activate live access where eligibility or required authorization is absent.

## Offline design
`ssfx/google_provider.py` prepares bounded text-only synthetic fixture requests, accepts an explicitly injected in-memory transport, and returns a separate evidence record. It contains no endpoint, network library, credential handling, or live transport. Model and effort input are exact and deliberately limited to the documented Neon pair set.
The strict default returns blocked before invoking a transport because effective thinking level cannot be independently confirmed. Explicit fixture inspection demonstrates shape handling only: a matching model, complete STOP candidate and non-empty response ID still produce blocked with effort unattested; no returned content or raw ID is exposed. Disallowed models, thinking modes, malformed or partial responses, quota errors and timeouts cannot yield a success result or automatic retry.
The optional compiled-task wrapper uses the pinned canonical task validation and keeps evidence outside the strict receipt shape. No changes to existing routes or the main branch.

Run the fixture suite in a permitted isolated test environment (no provider credentials or network):
```text
python3 -m unittest discover -s tests -p test_ssfx_google_provider.py -v
```
Only passing tests from an actual execution count as test evidence. Even passing fixture tests do not imply any account/model access, provider-reported real response, reasoning attestation, quota or verified live execution.
