# Z11 defensive audit and remediation register

## Scope and evidence

Starting source/journal base: [3c7a8b37c46ecb8ddb7f42f4baa11baed164d94a](https://github.com/nurislamtagirov444-wq/hydrac/commit/3c7a8b37c46ecb8ddb7f42f4baa11baed164d94a). The review covers the scoped SS-FX journal, context packer, coordination and relay, watchdog, Google fixture/UI reservation contracts, and legacy local bridge/account-chat code. It uses source review and synthetic regression cases, not live attacks, provider requests, real-account access, credential handling, or independent attestations of external workers. No audit proves that every vulnerability has been found.

Priority in this register is relative to the workflow: P1 is a material gate, false-acceptance, or explicit-budget defect; P2 is an integrity, liveness, local boundary, or defensive-contract defect. The priority is not a claim of external exploitability or a CVSS score. Related defects are grouped into fix packages, with specific regression methods identified. Host/integration limitations and intended report-only states are separated below.

## Findings, fixes and exact regression trace

The following scoped fixes were delivered, integrated, and exercised in the successful exact-revision CI described below. The safe reproduction descriptions refer only to synthetic values, local temporary databases, or in-memory fixtures.

| ID | Priority | Source finding and safe synthetic reproduction | Remediation and regression trace |
| --- | --- | --- | --- |
| A1 | P2 | Malformed numbered journal field types, schema or evidence could be accepted or cause inconsistent validation errors. Feed invalid types and verify the sequential gate. | Strict schema and evidence types, controlled validation errors. `test_exact_schema_type`, `test_malformed_implementation_evidence`, `test_valid_next_task`. |
| A2 | P2 | A backward clock after observing an expired deadline could reopen or stale the projection. Observe expiry and then a synthetic clock rollback across reopen. | Persist a clock high-water mark on observed deadline miss, without changing substantive evidence or fabricating a heartbeat. `test_deadline_projection_persists_rollback_guard_across_restart`. |
| A3 | P2 | A supplemental weak report or timeout watermark could incorrectly reject an earlier exact definitive outcome discovered later. Use an exact operation readback and differing occurrence/reception times. | Weaker reports cannot prevent exact reconciliation; a same-operation result predating a timeout can settle unknown under the independently verified readback contract, while the watermark stays monotonic. `test_weak_supplement_does_not_block_earlier_exact_readback`, `test_exact_readback_can_settle_unknown_with_pre_timeout_result`. |
| A4 | P2 | Repeated delivery of an identical context record could change counts; the benchmark also needed an explicit revision manifest. Use an exact replay, not semantic deduplication. | Idempotent exact-ID replay; pin benchmark revision/source manifest. `test_repeated_delivery_same_record_id_is_idempotent` and the existing paired benchmark method extended with revision ordering. |
| B1 | P2 | Mutable direct ledger authority input could alter a local source/role map after validation. Use a synthetic mutable roster. | Immutable/deep-copied authority snapshot. `test_direct_ledger_authority_snapshot_is_immutable`. |
| B2 | P1 | A stale or unbound review rejection could affect a newer submission, including distinct reviews with the same candidate head. Use sequential synthetic submissions and an old review receipt. | Bind rejection to explicit submission ID and candidate commit; retain the candidate PR reference; permit trusted legacy replay without accepting new unbound rejections. `test_reject_binds_exact_current_submission_and_candidate`, `test_legacy_reject_replays_but_new_unbound_reject_fails_closed`. |
| B3 | P2 | Nonportable paths and concealed direction/control characters in events or references can undermine exact interpretation. Test boundary strings alongside legitimate Unicode and spaces. | Shared portable-path and invisible/control validation while keeping valid literal references. `test_untrusted_note_rejects_concealed_direction_and_controls`, `test_repository_refs_use_portable_literal_paths`. |
| B4 | P2 | Local relay preflight did not sufficiently constrain existing POSIX database file/parent/symlink conditions; untrusted transport labels needed opaque bounds. Use safe disposable file and label fixtures. | Private POSIX file/parent/symlink checks and opaque labels. `test_existing_broad_file_and_writable_parent_rejected`, `test_existing_symlink_target_is_not_opened`, `test_transport_source_labels_are_opaque_not_addresses`. This is not a Windows ACL or filesystem-race guarantee. |
| C1 | P1 | The known `google-ai-studio` UI label could enter the generic config-only reservation contract without dedicated UI metadata checks. Test alias and historical row classification, not a network request. | Normalize/reject the known UI alias in generic enqueue, claim and finish, retaining canonical fixture/API labels. Expanded `test_known_ui_aliases_cannot_enter_config_only_lane` and canonical synthetic route in existing truth tests. There is no dispatcher in this queue. |
| C2 | P2 | The synthetic fixture evidence object accepted inconsistent constructor/replacement attestation fields. Use synthetic object construction/replacement. | Fixed non-attestation fields and consistent model/response/reason metadata. `test_fixture_evidence_cannot_be_promoted_by_constructor_or_replace`, `test_fixture_model_metadata_is_consistent_with_reason`. |
| C3 | P2 | A nonreceived generic outcome accepted reported model/effort metadata. Give the local queue contradictory unknown/failure metadata. | Reject before mutation, keeping the existing lease for honest settlement. `test_non_received_outcome_cannot_claim_provider_report`. |
| C4 | P2 | Historical nonreceived rows could expose contradictory reported metadata after reopen/settlement. Seed a disposable legacy row. | Redact projection unless the mode and response-derived state allow those fields; preserve historical database bytes, no migration. `test_legacy_nonreceived_provider_metadata_is_hidden_without_migration`. |
| D1 | P1 | Malformed/incomplete or contradictory SSE events could be treated as final. Use synthetic premature terminal, conflicting lifecycle, nonempty canonical text and refusal cases. | Validate lifecycle identities/sequence/items and canonical final content; reject premature/conflicting completion and distinguish refusal. `test_completion_must_bind_canonical_nonempty_text`, `test_refusal_is_distinct_from_answer`, `test_premature_terminal_and_conflicting_lifecycle_rejected`, `test_consistent_text_done_passes`. |
| D2 | P1 | Upstream mismatch/unattested or historical cached receipt could become misleading done; an empty or explicitly noncompleted answer likewise cannot establish completion. Use in-memory receipts. | Preserve comparison, policy and receipt coherence; unverified old cache, explicit noncompleted/empty unknown, no promotion of unconfirmed result. `test_gemini_mismatch_and_unverified_are_not_done_and_receipts_preserved`, `test_empty_live_answer_is_unknown_not_done`, `test_legacy_replay_default_effort_is_unverified`, `test_explicit_noncompleted_receipt_is_unknown`. Despite test names, all CI inputs here are synthetic. |
| D3 | P2 | Local synchronous bridge inbound-body reading lacked the required absolute deadline. Use a synthetic clock and successive reads. | Absolute inbound deadline; legitimate upstream operation can still serialize the server. `test_deadline_is_absolute_across_reads`. |
| D4 | P1 | An explicitly required hard output cap unsupported by a legacy route must not be silently ignored. Supply the unsupported cap to a mocked transport boundary. | Reject before transport. `test_required_hard_budget_fails_before_network`. No provider invocation in this test. |

Additional defense-in-depth: `test_host_recheck_binds_account_and_rejects_revoked_ui_reservation` checks current local reservation/opt-in, exact supplied route/config/payload and opaque observed-account alias before an intended UI action. The return is explicitly not dispatch authorization or actual account authentication. `test_block_resume_remains_report_not_runtime_authorization` preserves report-only state semantics, not an asserted new external privilege.

## Worker scope and integration

Exact branch deliveries were compared to the starting base and source read back; the five packages keep non-overlapping assigned paths. Delivery alone is not test execution. The integration CI below establishes the executed regression result.

- [A: context, journal, watchdog](https://github.com/nurislamtagirov444-wq/hydrac/commit/352bde6b84459b102cc3d4a1323ec8e2e62e2953) — 7 files, 7 new test methods, existing benchmark revision assertions extended.
- [B: coordination, relay, task protocol](https://github.com/nurislamtagirov444-wq/hydrac/commit/fba520ab8bd811a5d60746cfb20dc419b75a3ac6) — 6 files, 9 new test methods.
- [C: Google queue and fixture evidence](https://github.com/nurislamtagirov444-wq/hydrac/commit/9704a9cbd68d9fc67787ded3528953dcc0455d2f) — 6 files, 5 new test methods plus an expanded alias regression.
- [D: legacy bridge and account chat](https://github.com/nurislamtagirov444-wq/hydrac/commit/49b4ffba7c98f075bf97343753c28011bbf7a5eb) — 4 files, 10 new test methods.
- [E: adversarial harness and workflow](https://github.com/nurislamtagirov444-wq/hydrac/commit/9e87b68876c1cd0617fb8b289800d35cb9754ae8) — 2 files, 8 new harness methods.

## Executed verification

The first integrated attempt, [CI 51404942874](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51404942874), checked out `edf478771668576879bcaaaceb577bc3e9ff1d21` and failed with a test-helper TypeError (duplicate `kind` argument). A subsequent test-only helper correction was integrated; this first failure is not counted as a pass.

Successful exact checkout and run: [0cbe887fc5381718500727d8b0e2faa4c06cfa14](https://github.com/nurislamtagirov444-wq/hydrac/commit/0cbe887fc5381718500727d8b0e2faa4c06cfa14), [CI 51405284441](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51405284441), job `158834976744`. Checkout SHA read back from job logs matches that commit. The isolated loopback-only run reports 252 Python tests from 32 modules, journal validated, and 10 Node tests passed with zero failures: **262 named offline tests**. All 39 newly added methods (A 7, B 9, C 5, D 10, E 8) were cross-matched to successful named test log entries. These are regression and fixture checks, not live-account tests.

The eight harness methods execute a bounded 264-case synthetic matrix with seeds 1101, 1102 and 1103. Reported outcomes: 118 expected rejection cases, 146 valid/mixed cases, zero harness failures. The 264 subcases are inside the eight named harness methods; do not add them to the 262 test count.

| Harness group | Subcases |
| --- | ---: |
| Journal | 48 |
| Envelope | 48 |
| Relay | 40 |
| Context | 32 |
| Watchdog | 32 |
| Queue | 32 |
| Concurrency | 16 |
| Size | 16 |
| **Total** | **264** |

Separate Actions Pin Check reported 2/2 direct action references pinned to full commit SHAs. This is a direct-reference check, not a complete dependency or supply-chain audit.

## Residual boundaries and intended semantics

- A trusted host must authenticate identity/authority out of band and verify the exact task, source, challenge, version, PR and changed paths; a CI receipt proves tested artifact state at its exact revision, not worker identity, selected account, model or effort. The current CI tuple does not encode complete actual PR wire identity.
- Required context IDs, current revisions and scopes must be supplied completely by an authorized host. An internally coherent pack does not independently establish external permissions or real token/model quality.
- A local database owner and trusted filesystem are assumed. POSIX preflight restrictions do not guarantee Windows ACLs, ancestor security, path-replacement races or hostile in-process code resistance.
- A stable external operation ID must be maintained by the caller. A renamed retry cannot be distinguished from an independent new operation merely by an equal prompt; no global prompt deduplication or blind retry is authorized. Unknown outcomes require original-operation reconciliation.
- Local UI recheck verifies supplied metadata and current reservation/opt-in at the time checked, not actual profile authentication, future consent, cost, or an atomic external click. Revocation blocks new reservations/recheck; completing a receipt for a previously attempted operation is deliberately still possible. A static tariff is only a planning estimate, not authorization of future paid use.
- Cache/profile receipt binding across sign-out/relogin remains a conditional host integration limitation, not an established external replay exploit. A legitimate synchronous provider operation can still serialize the legacy bridge; the read deadline fix is not a concurrency architecture change.
- Reported start/block, shared-login ACKs, UI selections, matching fixture receipts and successful CI are deliberately distinct evidence grades. None alone authenticates an external account, worker, provider runtime, applied reasoning, or task success. A watchdog expiry is an unknown outcome, not proof of a hung/offline worker. The watchdog and queue do not dispatch work, change permissions, or send external notifications themselves.

No real-account authorization, hidden endpoint, credential access, paid request, remote dispatch, unrestricted production security, independent runtime identity or model/effort attestation is established by this report. Further integration and live-boundary testing require a separately authorized scope, appropriate identity and cost controls, and isolated synthetic endpoints where possible.
