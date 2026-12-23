# ADR: one HQ, one task authority

**Status:** accepted design for Z12; implementation, compatibility and browser acceptance are separate checks.  
**Base:** [task journal at ca48e01](https://github.com/nurislamtagirov444-wq/hydrac/blob/ca48e01bde7a85ceb78754b1f2becb12a42721cd/coordination/task-journal.json).

Review input: [public B12 design acceptance guidance](https://github.com/nurislamtagirov444-wq/hydrac/pull/4#issuecomment-8004082636); this is design review, not runtime acceptance.

## Decision

Enhance the existing SS-FX project instead of replacing its operating contracts or creating a second command system. Z12 is a desktop/mobile read-only HQ and an offline local draft preparation interface (web/PWA and CLI). The user-facing view must distinguish a delivered report from implementation, acceptance, and independently observed execution. It does not activate an external participant, change journal state, grant a capability or send a command.

| Existing component | Reuse and boundary |
| --- | --- |
| `coordination/task-journal.json` | Sole canonical numbered task authority in the repository. No independent mutable HQ task ledger. Journal paths, order and report gate remain intact. |
| `ssfx/task_journal.py` | Canonical sequence and evidence-reference validation for CLI; web projection must preserve the same ordering and active-task contract. |
| `ssfx/task_protocol.py` | Reuse for structured local CLI drafts; the protocol's validation and revision binding do not confer execution authority. |
| `ssfx/hq_cli.py` | New read-only adapter for status, validated snapshot and local draft export. Supplied commit/time are provenance labels, not independent verification. |
| `coordination/hub_dashboard.html` | Retain the existing legacy read-only Z5 snapshot view and links. It is not a second authority or automatically synchronized live status. |
| `hq/` | New presentation layer. Bundle a pinned journal snapshot, label its source/revision, and distinguish imported local data from the pinned source. A valid import is still not authenticated or a canonical journal update. |

No new account store, credentials, cookies, remote write endpoints, paid provider calls or external dispatch. Planned participants are not proven running workers; a local draft/export is not a send, acceptance, execution or cost reservation. Cache only the versioned app shell and the intended public snapshot; stale/offline data must not be presented as live. The private site, where authorized and verified, is a delivery surface, not a credential or task authority.

## Compatibility and migration

1. Inspect dependencies before changing behavior. Pin the source journal revision for each bundled snapshot and preserve the existing view/CLI/protocol paths. Document intentional additions and their provenance. Do not silently remove, overwrite, move or replace a prior interface.
2. Keep the canonical journal schema and ordered gate. Use the same representative golden fixtures in web/CLI testing: valid journal, wrong schema, duplicate keys/IDs, out-of-order task, inconsistent report state, exact source revision and current task. Match shared snapshot and export formats; where a surface supports fewer fields, state that explicitly rather than hiding a downgrade.
3. Validate size, shape, types and allowed evidence references before accepting imports; invalid data retains the last valid view. Treat imported labels and text as untrusted; do not evaluate embedded commands or render executable HTML. Local drafts remain separate and may only target the current in-progress task.
4. Verify old and new interfaces in isolated CI: existing Python/Node tests and legacy dashboard read-only behavior, CLI status/snapshot/draft cases, desktop and mobile Chromium, invalid input and unsafe links, PWA shell/reload/offline checks. A successful test of fixtures is not live dispatch or verified external account availability.
5. Rollback is the prior revision of the presentation bundle, not a rewrite or reset of the canonical journal. If a future incompatible contract is necessary, record the affected callers, explicit versioned migration, compatibility tests and rollback before changing it.

## Deferred

Z13 durable inter-participant context delivery and Z15 continuity/failover may consume validated drafts through separately authorized and verified existing contracts. Do not add a competing delivery ledger, blind retries, credential transfers or unsupported automatic handoff to Z12. Their implementation and acceptance remain separate numbered tasks.
