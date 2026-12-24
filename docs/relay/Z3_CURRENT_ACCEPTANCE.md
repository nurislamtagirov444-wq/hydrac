# Z3-FIX scoped acceptance — 2026-12-24
## Completed
Source, tests and guide integrated on relay-vnext-fixtures at e3a8c45ac42ec878a0a07f674749a5a84a6c7885; exact four new blobs verified, no other paths. Required full regression at 0ecde0e7e257c87ebe80c8d84fffa887075482de, only +5/-2 workflow lines beyond integration, no test weakening.

- D2 [source/result](https://github.com/nurislamtagirov444-wq/hydrac/pull/4#issuecomment-8029885662) module 38934c61233f98c985d0ce7240731d2d7ae604a0, 38 tests fbdfc25848ef044335059f002b661518b3897eae.
- D4 [independent tests](https://github.com/nurislamtagirov444-wq/hydrac/pull/4#issuecomment-8029754742) 15 tests 699eae86735a828eca0c0d82bd3380a21695915c.
- D3 [operator guide](https://github.com/nurislamtagirov444-wq/hydrac/pull/4#issuecomment-8029808185) 32ff2efb2247307052a42c592c261389650b40a9.
- D1 coordinated and integrated; independent controller reviewed exact scope and actual CI. Earlier Z3 audit in Z3_CURRENT_CHAIN_AUDIT.md retained.
- Exact [full run 51567079149](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51567079149) job159376281583 raw actual 38+15 = 53/53 new tests, 968 Python = 480 prior +175 additional coordination/new +313 Relay, 51 Node = 30 prior +11 worker +10 preview, total 1019 named and 584 additional cases separately. All required steps successful, no skipped/expected failure. Actual frozen snapshot JS parity, worker Chromium 6 flows/PWA, HQ 6 screenshots and preview 3 screenshots. Separate [offline run 51567079215](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51567079215) repeats 313 named +10 Node, do not double count.
- Artifacts [HQ screenshots/PWA](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51567079149/artifacts/17760074293), [worker screenshots](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51567079149/artifacts/17759319455), [preview screenshots](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51567079149/artifacts/17761035434).

## Boundaries
Pure validation checks typed active journal pin, exact identity of logical task fields, phase/order, edited timestamps, expiry, terminal hold and global occupied collision; no dispatch/authority/independent identity/retry flags. Host must independently retrieve same raw body/ID and compute digest, make serial immediate head→immutable reads→head around each phase, verify current STOP/revocation, CAS reserve/persist and preserve tombstones. No claim cross-service atomicity or automatic provider/account enforcement. D1/D3 strict pre-send/pre-start sequential observation provenance not independently demonstrated; D3 explicitly reported uncertainty; no retroactive proof or replay. D2 old erroneous READY retained as nonconforming. Actual live independent identities/remote wake remain open.

Scoped source/fixture acceptance PASS; universal live Z3 remains partial. Proceed to Z4 next criterion without re-running identical generic pings or altering historical numbered rows.
