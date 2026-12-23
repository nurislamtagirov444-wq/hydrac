# SS-FX: one project index

| Area | Canonical entrypoint | Evidence / status |
|---|---|---|
| Numbered task journal | `coordination/task-journal.json`, `python -m ssfx.task_journal coordination/task-journal.json` | Read-only queue, no real agent launch |
| Inter-team inbox | PR #4 D1; #3 D2; #2 D3; issue #1 | D1 event proven; D2/D3 not confirmed |
| Logical slots | `coordination/roster-z5.json` | 17 planned, D1-07 reserved, external unknown |
| Task package | `ssfx/task_protocol.py` | Requested/reported/attested distinct |
| Durable local state | `ssfx/relay_protocol.py` + `ssfx/coordination.py` | Local SQLite, trusted adapter required |
| Linux batch | `ssfx/batch_cli.py`, `ssfx/batch_web.py`, `build_z4.py` | Fixture only, 300 tasks verified |
| Read-only command hub | `build_z5.py`, `coordination/hub_dashboard.html` | 29 tests and actual Chromium in Z5 |
| Android prior prototype | `fx-android` branch | Earlier delivery, live model/account use unverified; not current baseline |
| Research | `research/`, `docs/` | Separate metadata screening from reviewed README and primary docs |
| Z6 | issue #7, ss-fx-z6 | Audit and regression |

## Rules
- СС: 7+5+5 planned logical slots, separate active counts; D1 coordinates, D2/D3 must confirm independently.
- ФХ: use authorized available methods autonomously; do not bypass authentication, platform restrictions, or user confirmation.
- УБ: check current relevant primary sources and compare solutions; do not advertise a numerical search count as fully read evidence.
- КР: independent dissent, reproducible tests, list unverified assumptions; no self-attested model or completion claims.
- Зn: sequential owner tasks, only start next after prior report. Parallel workers may cooperate inside a task.
- No Dot Cloud PC. GitHub Actions for authorized reproducibility. No new live login or secrets in public project. Model names are requested, not proof.

No deletion or main overwrite; older branches are history. The indexed source branch is `ss-fx-z6`, not a production deployment. Live D2/D3 and exact provider capabilities remain open. Board and Z5 snapshot are historical, not dynamic.
