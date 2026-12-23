# Z13 — exact destination and reliable context delivery

This design extends existing SS-FX contracts, not a second orchestration system. The numbered owner journal remains canonical; the existing relay is the logical delivery ledger. A route-specific reservation protects a single physical attempt under that same logical operation, not a second independent authority. No real account identifiers, credentials, private prompts, or external runtime evidence are present here.

## 1. Stable identity and intent

Bind every handoff to the current numbered owner task, subtask identifier, immutable task specification and source revision, intended recipient, authorized route/capability revision, and exact account/profile, host, tab/session, chat and context references appropriate to that route. These references are opaque, privately resolved identifiers, not credentials or proof of ownership. Bind the operation identifier and payload/context digest to that destination. An authorized host must perform preflight, compare the actual readback against every field, and stop on stale, ambiguous, missing or different values. A UI label or a shared login is insufficient for independent identity. No issuing an API key from a subscription session, scraping browser tokens, or unsupported endpoint use.

Do not reopen a different chat, create a substitute context, change the model/effort, switch accounts, or broaden scope silently. A new approved operation needs its own defined intent, and cannot evade an unknown prior outcome by merely renaming, reassigning, or changing the payload. Separate independent subtasks may be concurrent if their scopes and operation identities differ.

## 2. State and recovery

- Owner journal: exact current in-progress task; no later task before the previous report. A report, implementation, acceptance and external execution remain distinct.
- Relay: durable reservation first, uniqueness over operation/nonce and logical task slot. Duplicate identical receipts are idempotent; conflicting or mismatched identities rejected. A transport ACK proves transport only.
- Route adapter: a compatible capability profile and authorized account are necessary, not sufficient. Recheck live binding and revocation immediately before consuming a one-shot reservation. A crash or uncertain external side effect holds the same operation as unknown. Do not retry blindly, including automatic SDK or account fallback.
- Reconcile using the original correlation and independently trusted readback, not a self-report or fresh request. A confirmed non-execution may close the prior operation; any later attempt still requires the intended new-operation policy. A successful response proves neither independent applied model/effort nor account entitlement.
- No cross-database atomicity with a remote UI click: the trusted host coordinates relay and route reservation, persists before any send, and reconciles failures. Local code cannot authenticate a physical browser session, prevent a hostile host from inventing observations or guarantee exactly-once external side effects. These are integration acceptance conditions.

Use bounded read-only reconciliation and permitted event mechanisms. Replayed events carry the same authenticated identity and original operation binding. Delivery does not imply wake, acceptance, agent spawn, completion or execution. Deadline absence/missing response means unknown, not a hung or offline participant. Keep a single source of task order and report observed state with timestamp and evidence grade.

## 3. Context packing

Reuse task protocol compilation and the existing context packer; authorize recipient, current revision and required fields before ranking and exact deduplication. Retain goal, scope, constraints, negatives, evidence provenance, immutable references, uncertainty and required acceptance intact. Send only the minimum authorized context for the intended destination. If required information is absent or exceeds the budget, block; never truncate required constraints silently. Keep opaque provider conversation/interaction IDs scoped to the authorized project/account and destination. Context byte reductions are not provider token usage or quality measurements. No full private conversation replication into public GitHub or new credential store.

## 4. Primary source coverage (reviewed 2026-12-23)

Relevant excerpts from 12 distinct official documentation/specification pages were opened; this is not 12 full-document reads. Provider availability, terms and capabilities are time-sensitive and must be rechecked before a real operation. No calls were sent to model APIs.

| Source | Design consequence |
| --- | --- |
| [OpenAI API overview](https://developers.openai.com/api/reference/overview) | API access uses supported project credentials or workload federation; request IDs are trace/debugging aids, not a documented send-deduplication guarantee. |
| [OpenAI API subscription credits](https://developers.openai.com/api/docs/guides/chatgpt-api-credits) | Eligible Pro/Business owners separately link an API organization; subscription access alone does not establish a configured key, credit balance or permission. |
| [OpenAI conversation state](https://developers.openai.com/api/docs/guides/conversation-state) | Supported API conversation/response lineage can carry context; this does not expose a consumer UI chat as an API session. |
| [OpenAI reasoning](https://developers.openai.com/api/docs/guides/reasoning) | Model, endpoint and effort/mode support varies. Requested values must be capability-checked, not inferred from product names. No independent applied-effort attestation is inferred from configuration alone. |
| [OpenAI webhooks](https://developers.openai.com/api/docs/guides/webhooks) | Verify authenticity of event deliveries and deduplicate; then retrieve correlated resource status where authorized. |
| [OpenAI MCP Events](https://developers.openai.com/plugins/build/mcp-events) | Eligible subscribed Dot/chat tasks depend on configured server, subscription, scope, workspace controls and verified callback delivery; source event or shared GitHub alone is not proof of an agent waking. |
| [Gemini API keys](https://aistudio.google.com/docs/api-key) | API authentication and project/service-account association are distinct from an AI Studio sign-in. |
| [Google AI plans](https://aistudio.google.com/docs/google-ai-plans) | Studio UI quota and separately claimed API credits differ; eligibility and billing setup are not assumed. No new billing or account linkage. |
| [Gemini Interactions](https://aistudio.google.com/docs/interactions-overview) | Optional previous interaction reference provides API-side state; stateless behavior is supported. Preserve authorized context lineage and retention requirements; do not map arbitrary UI chats to it. |
| [Gemini thinking](https://aistudio.google.com/docs/thinking) | Official API table lists low/medium/high/xhigh for gemini-4-neon. That documented capability is not proof the selected route/account supports it or that a live request used it. |
| [A2A v1.0 specification](https://a2a-protocol.org/v1.0.0/specification/) | A client-specified context must not be silently replaced when unsupported; task/context identifiers and versioned capabilities matter. Message-send idempotency is optional, so never rely on it universally. |
| [MCP 2026-07-28 authorization](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization) | HTTP authorization uses scoped resource and audience binding; authorization is not transferable between arbitrary services. |

A2A/MCP are interoperability references, not claims that SS-FX implements or is certified for either wire protocol. Existing supported connector routes may be reused with explicit authorization/verification; no new paid calls, credentials, endpoint or remote service is required for offline testing.

## 5. Acceptance boundary

Planned worker slots, a report about a worker, verified task receipt, and independently observed execution are distinct. A receipt must not elevate any planned external participant to confirmed active without a trusted observation of that exact participant and operation. Cross-Dot/SK enrollment, identity, live account/tab/chat access, applied model/effort, actual token/cost and end-to-end remote execution remain separately unproven until exact, authorized live evidence exists. Use synthetic fixtures to verify the local contract without exposing actual data.
