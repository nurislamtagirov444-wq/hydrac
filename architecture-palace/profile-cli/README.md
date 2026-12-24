# Offline profile CLI — first executable slice

Python 3.11+ standard library only. Run from this folder:

```sh
python -m unittest -v test_palace
python palace.py --config profiles.example.json --state demo.sqlite3 list
python palace.py --config profiles.example.json --state demo.sqlite3 select fixture-a
python palace.py --config profiles.example.json --state demo.sqlite3 check build inspect
python palace.py --config profiles.example.json --state demo.sqlite3 select fixture-b
python palace.py --config profiles.example.json --state demo.sqlite3 check build inspect
python palace.py --config profiles.example.json --state demo.sqlite3 status
```

This is an offline planning tool, not an OpenCode login manager, an actual MCP broker, or an account session sandbox. It never authenticates, retrieves a secret, or executes a tool. Selection is persistent metadata; distinct namespaces are identifiers, not actual isolated account directories. The check command reads current grants, returns a boolean plan and `executes:false` always. Edit only example fixture profiles when testing. Do not put keys in JSON.

## State-file ownership

Use a dedicated **new filename** for `--state`; only explicit `select PROFILE` creates it. A status/check on an absent file returns no selection/denied without creating a database. The PAL1 application marker, schema version 1 and exact single-table schema distinguish Palace's planning metadata from Relay, account data and old unmarked Palace files. An existing file, even if empty or from an older Palace version, is never initialized or migrated. If the file is unmarked, incompatible or unavailable, preserve it. For old state choose a new separate filename and explicitly select the wanted profile again; no identity or permission is carried over automatically.

Normal use requires a trusted local filesystem, ordinary canonical paths, a private directory and no concurrent path replacement or untrusted same-OS-user processes. The guard checks regular files, aliases, sidecars, header, exact schema through a read-only connection and again under the write lock; the marker is not cryptographic authentication or an OS isolation mechanism. It does not import historical journals, follow symbolic links or adopt hardlinks. An interrupted creation, stale rollback/WAL sidecar or unavailable file is fail-closed; do not delete recovery files or replace the old state automatically. A preflight rejects WAL-mode files and existing sidecars before opening SQLite; use only the default rollback-journal profile.

New preservation regression tests cover foreign and legacy SQLite, unmarked matching schema, marked state with an extra trigger, wrong schema version, pre-existing sidecar, pre-existing empty/non-database files, hardlinks and symlinks where supported. They assert content bytes and directory entries unchanged across rejected status, check and select. These newly added tests require CI verification; earlier tests below predate this change.

Observed verification on Windows Server, Python 3.13.12: initial 8 expected missing-entry failures, then 14/14 passing CLI integration tests; three separate real CLI A→B→A smoke sequences with distinct SQLite state, grant/deny readback, no provider calls. Linux, real account login, execution-side MCP enforcement, real session isolation and model routing remain unverified. No dependencies installed.
