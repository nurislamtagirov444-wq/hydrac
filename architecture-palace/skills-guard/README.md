# P07: offline skill quarantine

From the repository root, using Python 3 (standard library only):

```sh
python3 -B architecture-palace/skills-guard/skill_guard.py audit
python3 -B -m unittest discover -s architecture-palace/skills-guard -p 'test_*.py' -v
python3 -B architecture-palace/skills-guard/skill_guard.py verify manifest.json packet.json --reviewed-sha256 "$EXPECTED"
```

**What audit means.** The expected Git blob of the adjacent catalog is pinned in the code. A catalog change must be independently reviewed before updating that pin. The catalog contains 12 source records, six candidates under review and one excluded ID. A discovery record is not a license grant, an upstream signature, a verified folder inventory or permission to activate a skill.

**Optional integrity check, no imports.** The reviewer supplies the SHA-256 of the exact UTF-8 manifest bytes through a separate trusted channel. Do not copy this value from the submitted package or generate it from an unreviewed download. Before providing it, compare the entire folder/tree at the exact named upstream commit, all file paths and Git modes, licenses/notice obligations and per-file SHA-256 values. A reviewer-provided digest is an integrity anchor, not a signature. A packet assembled by its own sender without independent evidence must stay unchecked.

The local manifest is a JSON object with exactly these fields:

- `schema`: `quarantine/1`; `id`, `repo`, `commit`: one existing pinned catalog candidate.
- `permissions`: the empty list. No installation hooks or other top-level keys.
- `files`: 1–64 unique case-insensitive paths. Each record contains exactly `path`, `kind`, `mode`, `sha256`, `spdx`, `license_path`. Mode must be `100644`. Documents use `kind: document`, are Markdown under the candidate folder and must include its pinned SKILL.md. License records use `kind: license`, point to themselves and carry the reviewed scope/identifier (MIT, Apache-2.0 or BSD-3-Clause). For every document a corresponding license record binding that identifier is required. The reviewer determines whether the evidence actually applies: digest comparison cannot determine ownership, legal terms or completeness of a remote tree.
- The second file, the packet, is a single JSON object mapping those same path strings to base64-encoded UTF-8 bytes. No ZIP extraction or opening packet-supplied pathnames. Unrepresented hashes, added files and modified bytes are refused. Per input: 2 MiB maximum; per decoded file: 256 KiB. Use stable local regular files.

**Outcomes.** `audit` returns CATALOG_ONLY; a successful `verify` returns INTEGRITY_CHECKED_QUARANTINED. Neither grants permissions, copies files, dispatches tasks or executes any package contents. Invalid inputs return REJECTED, with a nonzero exit code and no untrusted text echoed. Known injection indicators, declarations of tools/hooks, executable modes and known script references are rejected. Marker checks are conservative examples, not proof of harmless text. Prose is not supplied to a model even when checks pass. No code delivery, online provenance fetch, legal clearance, scanner completeness or runtime activation is claimed. No real candidate bundle or independent reviewer manifest is shipped. Tests use synthetic data.
