# Z14 — independent KR

Static review of exact worker sources. No tests were executed in this review; exact integrated CI is a separate acceptance step.

| Component | Independent finding and resolution |
| --- | --- |
| [Team policy final 567df143](https://github.com/nurislamtagirov444-wq/hydrac/commit/567df1434a1a42db37d5466899f75941ec60bdab) | Canonical 17 slots plus D4 candidate, current owner task/base and approved paths, independent principals, dependencies/active conflicts, bounded worker budget. Initial plan omitted required capability set and budget, risking a different tool being planned after assignment. Fixed: copy paths, sorted required capabilities and bounded budget in the result. Eight synthetic test methods. |
| [Tool router final 89baa683](https://github.com/nurislamtagirov444-wq/hydrac/commit/89baa68397c7ca6ef32631d21e2a9e0692f9a163) | Initial candidates lacked selected-worker binding; a different worker's capability could be planned. Fixed exact candidate/request/assignment worker, requested capability in plan, budget <= assignment budget, pinned base and path subset. Exact account/target/model/effort, independently verified and unexpired evidence, scoped approvals, unknown cost or prior UNKNOWN fail closed. Deterministic cost/route ordering; public docs do not receive private material. Seven synthetic test methods. |
| [Team CLI final 1edf3b26](https://github.com/nurislamtagirov444-wq/hydrac/commit/1edf3b26c83045e830da0282155118d5e4fd2cd0) | Strict bounded local JSON and duplicate-key rejection, exact journal/task/base, no alternative roster. Final CLI checks capability against assignment request, planned budget ceiling, and selected worker before router. Seven synthetic test methods. Output says supplied local snapshot not authenticated; no dispatch or authority_granted. |

The initial cross-layer findings were raised before integration and corrected at the listed revisions; 22 named synthetic methods inspected, not executed here. Team budget/cost are bounded abstract units, not dollars or provider tokens. Actual external authorization, affordability, exact current capability and separately attested model/effort must be checked by the consuming host. A role, catalog entry or user-supplied manifest is not independent proof, a permission grant or an executable command. Repeated pure plans do not reserve resources; the host must coordinate the existing strict delivery operation and route reservation before any authorized action. No new task ledger, provider call or external dispatcher was introduced in these reviewed modules.

## Public mailbox evidence and limits

- [D2 B14 result](https://github.com/nurislamtagirov444-wq/hydrac/pull/3#issuecomment-8005332214): exact correlated mailbox result, two native workers reported; no independent provider identity or applied-effort proof.
- [D3 enrollment ACK](https://github.com/nurislamtagirov444-wq/hydrac/pull/2#issuecomment-8005285482), [C14 result](https://github.com/nurislamtagirov444-wq/hydrac/pull/2#issuecomment-8005337280): exact mailbox response and automatic wake reported, direct review, no workers reported for this review.
- [D4 enrollment ACK](https://github.com/nurislamtagirov444-wq/hydrac/pull/9#issuecomment-8005324148), [wake ACK](https://github.com/nurislamtagirov444-wq/hydrac/pull/9#issuecomment-8005354765): exact correlated event/timestamp and current journal; automatic trigger reported. D4 is external coordinator candidate only, not a strict executable slot.

Thus correlated mailbox response evidence exists for D2, D3 and D4; the shared GitHub principal cannot authenticate separate Dot identities, actual wake mechanisms, individual worker runs or model/effort. Planned 17 slots remain unchanged; no inferred worker count increase. Do not assign operational rights on a mailbox ACK alone.

[Capability inventory](https://github.com/nurislamtagirov444-wq/hydrac/blob/f39d5b9e8e9fb30a6c8ab331ebb9554b896b2458/research/Z14_CAPABILITIES.md) separately records 1,159 exposed names in 52 groups, 167 Cloud skills and nine scoped read probes. Catalog counts do not equal active integrations; a read success does not establish write access, billing, external identity or dispatcher. No needless installation or paid resource is justified.

## Acceptance and regression

Use synthetic cases for duplicate/overlapping writes, same principal reviewer, stale journal/revision, wrong recipient/worker/capability, exceeding plan budget, stale/reported/catalog evidence, cross-account target/scope, missing strict attestation, unknown price/prior outcome and malformed/duplicate JSON keys. Verify existing delivery/queue/HQ/journal regressions without live provider calls. Label actual exact CI results only after observing them. The pure planner is not evidence that all accounts, tools or SK routes are operational.
