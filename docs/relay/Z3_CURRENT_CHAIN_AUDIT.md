# Z3 scoped communication audit — 2026-12-24
Baseline df950aa99248fff393f84d55f4dd654476f86d94; source/manifest and role exact ASTRA63-Z3 10602c9d07d8893910d46723e7018569a7181dc8 blob bcbf5bd801ef7d56bcf7eb7870654f7670635807. D1 own high returned criteria; D2/D3/D4 actual read-only audit results, controller oversight. Shared transport principal is not independently authenticated Dot identity.

## Actual selected prior chains
| Round/worker | Input / early / result comment IDs | Server elapsed early/final seconds |
|---|---|---:|
| HEALTHFAST D2 | 8028136479 / 8028145737 / 8028156513 | 22 / 46 |
| HEALTHFAST D4 | 8028133777 / 8028145732 / 8028156800 | 28 / 53 |
| Z1 D2 | 8028805937 / 8028818977 / 8028942178 | 29 / 315 |
| Z1 D3 | 8028807087 / 8028820467 / 8028918025 | 31 / 256 |
| Z1 D4 | 8028802476 / 8028816080 / 8028878936 | 31 / 176 |
| Z2 D2 | 8029138956 / 8029150738 / 8029187569 | 27 / 106 |
| Z2 D3 | 8029141074 / 8029153880 / 8029230467 | 29 / 199 |
| Z2 D4 | 8029137162 / 8029160899 / 8029204077 | 52 / 147 |

D3 [full evidence](https://github.com/nurislamtagirov444-wq/hydrac/pull/4#issuecomment-8029472333); D1 independently read all 24 unique original/early/result server records, all unedited, chronology and final early backlink verified. D3 independently compared phase event/challenge/source/manifest; timing 22–52s early, 46–315s final, selected sample not a guaranteed SLA, throughput, backend, or continuous readiness. No new test ping.

## Actual Z3 failure and corrective actions
- D1 manifest pinned before assignment but canonical journal lacked Z3. D3/D4 early HOLD_NOT_STARTED [8029319285](https://github.com/nurislamtagirov444-wq/hydrac/pull/4#issuecomment-8029319285)/[8029315774](https://github.com/nurislamtagirov444-wq/hydrac/pull/4#issuecomment-8029315774), no start. D1 corrected journal commit573c632ac456d3ffc27a236729c2428a7f5410db blob73e51120e23d677a27e79fc2533d406b36af46b6, historical rows unchanged. Separate continuations #8029364195/#8029365382 confirmed same unstarted read-only scope. D3/D4 advisory results returned #8029472333/#8029436667. Corrective exception recorded, not compliant original HEALTHFAST READY-to-RESULT or automatic reopening; any terminal HOLD stays terminal in future validator.
- D2 [result](https://github.com/nurislamtagirov444-wq/hydrac/pull/4#issuecomment-8029385752), [clarification](https://github.com/nurislamtagirov444-wq/hydrac/pull/4#issuecomment-8029414435): preflight observed stale Z2 journal blob2f16bdd; exact commit and actual state at start unknown, recorded native start10:12:50Z. READY was incorrect; no retroactive validity. User informed. Useful source findings independently reviewed; protocol nonconforming.
- D4 independent [findings](https://github.com/nurislamtagirov444-wq/hydrac/pull/4#issuecomment-8029436667) agree no generic independent three-comment validator. Existing coordination_round.validate_ack one ACK, dot_onboarding.correlate_enrollment invitation/one ACK, relay durable primitives and delivery contract separate. D1 verified pinned source reads; no new tests executed in audit.

## Required next correction, not yet implemented
One additive pure normalized-input validator for canonical journal active pin before assignment/READY/start, then assignment → early READY → single RESULT. Independently read exact project/PR/body/pins, immutable commit+blob, chronology/exclusive expiry/highwater, distinct events/challenges/IDs, backlink, occupied claims, terminal holds. Missing/edited/stale/unknown fails closed; preserve terminal outcomes, no automatic continuation. Pure validator cannot establish host truth, CAS durability or cross-service atomicity; separate host integration gate and real identity/provider/remote MCP remain open. No credentials or private IDs. No duplicate transport.
