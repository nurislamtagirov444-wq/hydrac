# P04 · OpenCode offline adapter (v2.6.6)

This module prepares an explicit, **non-dispatchable** model selection for a named fixture profile, rehearses A → B → A with separate local directories, and can optionally verify OpenCode's own database-path selection on an offline disposable Windows x64 test machine. It contains **no** login, model dispatch, server launch, session resume, credential import/export, account enumeration/switch, retry or rotation code. No network client or package dependency. Python 3.11+.

From this directory:

```sh
python adapter.py preview --profile fixture-a --model openai/example --effort high
python adapter.py rehearse
python -m unittest -v test_adapter
```

`openai/example` is a made-up catalog ID, not a model that can be used. The output shows separately what was requested (model/variant) and what was observed (nothing). A syntactically valid selector is **not** evidence of account access, catalog availability, price or runtime effort. No claims are derived from a model's own text. The offline profile names are exact metadata aliases, never real account identities. The result is a planning document, not a serialized tool call. No prompts or credentials belong on this command line.

### What changes in rehearsal

Each invocation creates one fresh private temporary tree, with separate home, config, cache, data, state, intended session DB, work and temp locations per alias. Two **synthetic workspace marker** files are written and read back A/B/A; the tree is then discarded. The rehearsal never creates an OpenCode session or database. There is no second task ledger and no persistent selected/global account.

### Optional real, bounded diagnostic (not a login)

On a trusted, disposable **Windows x64**, obtain the exact official CLI ZIP separately and keep the original filename. Do not supply a desktop installer, API key, credential database, installed executable, personal project directory, or existing provider session. This program never fetches an archive. Running real binaries requires an authorized isolated environment; use a network-disabled host to enforce egress policy. Environment variables and temp directories alone are not OS security boundaries.

```powershell
python adapter.py probe-win --archive .\opencode-windows-x64.zip
```

The wrapper validates the pinned SHA-256 on its private staged copy; then it extracts only the named CLI executable to a fixed private path (no bulk ZIP extraction), not to PATH. It invokes only `--version` and `debug paths db`. For two aliases and a return to the first, the wrapper insists on **exactly** 2.6.6 and each profile's intended DB location from the actual CLI. It passes a newly constructed environment, including independent XDG paths and `OPENCODE_DB`; no ambient provider configuration or keys are copied. The CLI starts in an empty scratch workspace. A mismatch, invalid binary, timeout or unavailable platform **stops** the probe; interaction is disabled. Neither stderr, the path string, raw child output nor file contents are reported. This is path selection only, not verified per-account ACLs, credentials or session contents. A source/test commit alone is not proof this optional native probe ran.

**Source pin and command contract:** [release v2.6.6](https://github.com/anomalyco/opencode/releases/tag/v2.6.6); [asset digests](https://github.com/anomalyco/opencode/releases/expanded_assets/v2.6.6). Upstream commit `bd15a6c20e7fc1af357e209f5627f184e644c40c`. Official `opencode-windows-x64.zip` SHA-256: `27c459b7507a9d1c9177130113ddfc030dd2002a6377492a619eb0d8719bed02`. Digest is for that archive, not an installed executable.

| Upstream interface, pinned at the commit | Meaning / adapter boundary |
|---|---|
| [CLI intro: paths and private servers](https://github.com/anomalyco/opencode/blob/bd15a6c20e7fc1af357e209f5627f184e644c40c/services/site/src/docs/content/cli/index.mdx) | Default server is shared. Standalone avoids sharing that server but is not storage or OS isolation by itself. The documented DB selector prints a path without opening the DB. |
| [CLI commands](https://github.com/anomalyco/opencode/blob/bd15a6c20e7fc1af357e209f5627f184e644c40c/services/site/src/docs/content/cli/commands.mdx), [models/variants](https://github.com/anomalyco/opencode/blob/bd15a6c20e7fc1af357e209f5627f184e644c40c/services/site/src/docs/content/models.mdx) | The preview represents the documented per-run selector as `--model provider/model#variant` plus `--standalone`; never a bare default or silent downgrade. Not all model/variant combinations exist; variant names need not equal applied reasoning effort. |
| [CLI providers](https://github.com/anomalyco/opencode/blob/bd15a6c20e7fc1af357e209f5627f184e644c40c/services/site/src/docs/content/cli/providers.mdx) | Upstream documents interactive `auth login openai` and the TUI provider picker. Reference only. No auth command is runnable through this adapter. |

**Unmet live acceptance:** supported owner-approved login, independent account enrollment, real session isolation and provider response evidence. Continue only on explicit owner authorization; no substitute routes or quota rotation. Fixture and native diagnostic results cannot close these gates. A new upstream release requires new pinned evidence, asset digest and compatibility tests.
