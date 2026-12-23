# Z14 — team, capabilities and command planning

**Base:** [canonical journal, Z14 active](https://github.com/nurislamtagirov444-wq/hydrac/blob/f56c638a00123f8366bc50e55d98b150258a60dc/coordination/task-journal.json). This extends the existing task, delivery, context, watchdog and HQ interfaces; it is not a second authority or an external dispatcher.

## Roles and authority

| Role | Responsibility | Limit |
| --- | --- | --- |
| Owner | Approves task, scope, cost, destination and action as applicable | Authority is not inferred from a message or account label |
| Coordinator | Selects current numbered task, plans and assigns independent scopes | Cannot add permissions, credentials or override journal order |
| Lead | Coordinates bounded subtasks and handoffs | Only approved scope; no self-issued access or changing acceptance |
| Worker | Produces the exact assigned deliverable and receipt | One writer per overlapping path; no extra outbound communication |
| Independent reviewer | Reviews exact revision/evidence against acceptance | Read-only unless explicitly assigned a correction; never self-certify |
| Observer | Records evidence/checks and reports blockers | No launch, dispatch, retry or role promotion |
| Candidate | Await authenticated enrollment and explicit assignment | No operational authority |

The planned D1/D2/D3 slots remain 7+5+5=17, not a measured number of active workers. D4 is a candidate outside that count. D3 and D4 have exact public mailbox ACKs ([D3](https://github.com/nurislamtagirov444-wq/hydrac/pull/2#issuecomment-8005285482), [D4](https://github.com/nurislamtagirov444-wq/hydrac/pull/9#issuecomment-8005324148)); these establish correlated responses, not independent identity, automatic wake, runtime or permission. Subsequent exact correlated [D2 B14](https://github.com/nurislamtagirov444-wq/hydrac/pull/3#issuecomment-8005332214), [D3 C14](https://github.com/nurislamtagirov444-wq/hydrac/pull/2#issuecomment-8005337280) and [D4 wake ACK](https://github.com/nurislamtagirov444-wq/hydrac/pull/9#issuecomment-8005354765) show mailbox reachability; D3/D4 automatic wake is reported, not independently authenticated. A shared login, self-reported role or connector access is insufficient; D4 remains outside strict roster execution. Report planned, reported, observed artifact, independently verified execution separately. Do not equate any claimed model/mode with attested runtime.

## One task authority and bounded assignment

1. Read the current owner journal and exact base. Resolve current task, acceptance, scope and output before delegation. Reuse task protocol compilation, intent binding and context packer; keep canonical constraints and recipient authorization before relevance.
2. Select eligible participant with verified current account/connector scope, compatible method, capability/catalog revision and supported action. Capability discovery, a skill instruction, a plugin listing, or a provider label describes availability, not authority. If permission or exact model is unknown or required attestation unavailable, block that path.
3. Produce read-only plan with task/subtask, base/spec, recipient/role, scope, tool capability, prerequisites, budget and acceptance. Serialize deterministic references; no raw private prompt, account identifiers or credentials in public artifacts. Prevent overlapping writers and allow read-only review of the exact result. Do not silently substitute tools or accounts.
4. Existing relay/strict delivery owns operation reservation and UNKNOWN hold. Route queue owns route-specific budget/lease; both correlate exact operation. Planning grants no send, install, purchase or access. Host independently checks current auth, intent, tool, destination and user approvals at consumption, not only plan creation.
5. Result records cite exact evidence and revision. A reviewer must be independent from the implementer for that result; otherwise explicitly label self-review. Stop once acceptance met, or record blocker/uncertainty without reassigning ambiguous side effects. Preserve legacy interfaces and no competing task ledger.

## Command-to-capability map (routing recommendations, not new permissions)

| User intent | Existing suitable route | Condition / evidence |
| --- | --- | --- |
| Status, queue, next task | HQ read-only view / canonical journal / watchdog | Exact source revision, event age; no live claim from snapshot |
| SS/FX work plan | Existing task protocol and private SS workflow/router skills | Valid scope, current Z, exact intent; no send from plan |
| Submit/reconcile delivery | Existing strict relay + authorized route reservation | Fresh host binding and policy; UNKNOWN never blind retry |
| Code review and implementation | GitHub connected source, narrow exact paths/revisions; TDD/review skills | One writer, independent reviewer, readback and observed CI |
| Dependency/API reference | Context7 where suitable, official current vendor docs or compact search | Exact package/version, cited source; avoid redundant browsing |
| CI security | GitHub Actions + available pin-check | Exact checkout, minimum token permissions, full-SHA action refs, explicit test result; no supply-chain perfection claim |
| Deployment/site | Existing authorized Sites if a visual deliverable; existing Render/Vercel only when task requires | Verify access/share setting, no new paid resources or permissions |
| GitLab/Library backup | Existing authorized connector if specifically useful | Confirm destination/audience and only permitted artifacts; no duplicate public copies |
| Plugin/skill improvement | Existing private plugin update flow when needed, scoped version/readback | No new install, scopes, referral flow or credentials merely to use more tools |
| Model execution | Existing approved documented route only | Cost/budget and exact selection/authorization known; no account-to-key conversion or unsupported bypass |

The [scoped capability inventory](https://github.com/nurislamtagirov444-wq/hydrac/blob/f39d5b9e8e9fb30a6c8ab331ebb9554b896b2458/research/Z14_CAPABILITIES.md) recorded 1,159 exposed names in 52 groups and 167 Cloud skills, plus nine bounded service-read probes. Catalog counts do not equal working integrations; read evidence is not write authorization or a proof of separate account access.

At runtime discover actual tools and read only relevant contracts. Record the observed source, version/revision, action permission, freshness and outcome. This table is a decision aid; it does not assert every connector in every account is accessible. Choose existing evidence or the cheapest sufficient authorized route. No tool use for its own sake, unrelated affiliate workflow, quota rotation, new paid installation or cloud PC. Distinguish estimated bytes, provider token telemetry and monetary cost; unknown price or quota is not zero, and no paid action without approval.

## Current primary reference excerpts (2026-12-23)

Six distinct official pages were reviewed through relevant search excerpts, not full-page reads. These references inform the design; no wire-protocol certification or new integration is claimed.

- [OpenAI plugins security/privacy](https://developers.openai.com/plugins/guides/security-privacy): narrowly scoped data/permissions and consent; avoid irrelevant chat reconstruction.
- [OpenAI plugins authentication](https://developers.openai.com/plugins/build/auth): authenticate user-specific reads/writes; supported host OAuth flow, scope/refresh/revocation; not arbitrary service credentials.
- [MCP 2026-07-28 authorization](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization): resource/audience binding and least privilege.
- [MCP 2026-07-28 security guidance](https://modelcontextprotocol.io/docs/2026-07-28/tutorials/security/security_best_practices): explicit additional privileges and security boundary; no implicit privilege expansion.
- [A2A 1.0.1 specification](https://a2a-protocol.org/v1.0.1/specification/): versioned capability and security metadata, separate authentication/authorization.
- [GitHub Actions secure use](https://docs.github.com/en/actions/reference/security/secure-use): least-privilege workflow tokens, full SHA pinning and untrusted input handling.

## Acceptance

Validate role/grant boundaries and scope conflicts, stale or revoked capability, unknown price, invalid enrollment, self-review and replay. Existing Z13 delivery and prior HQ/journal behavior must remain intact. Test deterministic synthetic fixtures with exact source and report observed results; do not infer real account access, active workers, paid entitlement or provider effort from local tests.
