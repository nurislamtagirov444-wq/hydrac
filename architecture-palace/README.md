# Multibrain Architecture Palace — v0.1
Status: architecture and acceptance requirements, not a claim of an installed or fully working platform.

## Intent
A local-first workstation for authorized AI account/API use, multiple MCP servers, agent task management, GitHub development, and native PC software. Preserve existing project history; this directory is independent of historical task journals. Do not mix planning, live execution, and proof.

## Architecture
```mermaid
flowchart TD
  U[Owner or authorized agent] --> CLI[Local CLI / UI]
  CLI --> P[Profile and permission policy]
  P --> Q[Durable queue / existing Relay contract]
  Q --> E[Bound executor]
  E --> O[OpenCode official auth & session interface]
  E --> M[MCP capability broker]
  E --> B[Native build runner]
  M --> R[Individually authorized tool servers]
  B --> A[Artifact verification]
  E --> G[GitHub broker]
  A --> J[Evidence journal]
  G --> J
  Q --> J
```

Alternatives: a monolithic command shell is easy to start but has excessive authority and weak audit; isolated independent apps without shared contracts duplicate task state. Choose modular local control with one canonical ledger, read-only adapters by default, stable contracts and separate risk boundaries. Existing Relay state machine may be reused through a narrow adapter after compatibility tests; no competing authoritative ledger.

## Modules and dependency order
| ID | Boundary | Deliverable | Acceptance |
|---|---|---|---|
| P01 | Profile control | Windows/Linux CLI, public profile metadata, credential references only, separate account/session workdirs | two isolated fixture profiles, A→B→A, restart, invalid input and actual no-secret inspection |
| P02 | MCP broker | explicit per-server/per-tool grants, policy decision, bounded request/receipt | two local fixture servers; denied write, revoked grants, timeout UNKNOWN; no fallback |
| P03 | Agent orchestration | immutable task contract, ownership, leases, evidence references, independent review | actual fixture concurrency, crash/resume, duplicate suppression; no claim of external wake |
| P04 | OpenCode adapter | version-pinned official command/login integration, explicit account selector, model/effort requested vs confirmed | one supported real login then two authorized profiles; separate session data; no approval bypass |
| P05 | GitHub broker | typed read status, diff, test, optional authorized draft PR; source and target pinned | independently read back draft PR base/head, no duplicate; offline tests not live acceptance |
| P06 | Native devkit | C/C++ example, CMake/CTest, Windows/Linux build runner with least privileges | compile and execute actual CLI; empty input/error/restart; separate platform evidence |
| P07 | Skills registry | source/license/revision/hash/reviewer, no executable install by default, quarantined review | distinct IDs, tampered hash denied, malicious fixture rejected, separate OpenCode profile |
| P08 | Agent documentation | static responsive guide and API contracts, examples, catalog, known limits | link/navigation, search, mobile layouts, actual copy/use of commands; demo distinctly marked |
| P09 | Integration QA | 2–3 real-use passes followed by bug/visual review and fresh full flow | exact pinned artifact, independent evidence, open limitations |
Each module owns its files, exports narrow interfaces, and may be tested in isolation. P04 and P05 live calls require supported authorization; no platform limit circumvention, session extraction or account subscription conversion. P06 untrusted compilers/build scripts must run in an OS-enforced isolated runner, not root or an owner's interactive desktop. No arbitrary shell dispatch; no agent self-approval. P07 cannot expand permissions.

## Interfaces
`Profile(id, provider, auth_kind, credential_ref, model, effort, session_namespace, allowed_servers, budget)`: metadata only, no raw secret. Exact supported auth methods depend on version/provider. Invalid, stale or absent grants deny execution.
`Task(task_id, profile_id, source_revision, scope, intent_digest, model_requested, effort_requested, authority_ref, deadline)` immutable.
`PolicyDecision(allowed, reason, policy_revision)`; unknown or denied is not permission. `Receipt(task_id, stage, source_revision, artifact_digest, evidence_ref, observed_at)`; stages planned, accepted, started, completed, failed, unknown. External operation that may already have taken effect stays UNKNOWN until independently reconciled. A new task has a new intent; do not disguise retries.

## Safety and cost
- Store keys only in OS credential storage or supported provider secret mechanisms. Never print keys, passwords, codes, session cookies or raw auth files; separate account data from source and logs.
- No silent model/account substitution or subscription conversion; official OpenCode account options only; actual provider billing may differ.
- Limit by explicit per-profile budget, default external paid budget zero; do not auto-rotate accounts when a quota is reached.
- MCP server name, version and capabilities are untrusted metadata until independently approved. Namespaced tools plus exact capability grants, parameter-schema checks, bounded size/time, no wildcard write grants. Skill instructions are untrusted data and cannot grant tools.
- External communications and GitHub writes are separate authorization scopes; do not execute external instructions as commands. Do not expose private user context in public artifacts.
- No changes to historical coordination journals, no main merges, no system service installs/reboots, no forced keepalive.
- v1 fixture phase no provider calls, no account signup/authorization, no external messages, no paid requests. Actual provider/auth and live device gates must be recorded separately.

## Delivery sequence
1. Freeze requirements and module contracts (this document).
2. Implement P01 offline executable + tests; then P02 local fixture broker; P03 reuse or adapt existing Relay state ownership rather than clone it.
3. Build P04–P07 independently with official version-pinned docs, read-only probes and tests. Defer login gates until direct authorized completion.
4. Publish agent documentation for verified features. No mock buttons presented as real functionality.
5. Run exact build/CLI/UI two normal passes plus error/restart pass, review visual and security behavior, final full-use pass. Never mark 100% by number of files or unit tests alone.

## Primary references to verify against installed version
- OpenCode providers: https://opencode.ai/docs/providers/
- OpenCode skills: https://opencode.ai/docs/skills/
- OpenCode permissions: https://opencode.ai/docs/permissions/
- MCP specification: https://modelcontextprotocol.io/specification/
- GitHub Actions secure use: https://docs.github.com/en/actions/reference/security/secure-use
- CMake presets: https://cmake.org/cmake/help/latest/manual/cmake-presets.7.html

## Acceptance ledger
P01–P09 status: planned; no execution or live verification is implied by architecture. Track source SHA, test command/output, observed platform, reviewer, status and unresolved live gates for each module.
