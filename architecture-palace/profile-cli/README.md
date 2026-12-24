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

Observed verification on Windows Server, Python 3.13.12: initial 8 expected missing-entry failures, then 14/14 passing CLI integration tests; three separate real CLI A→B→A smoke sequences with distinct SQLite state, grant/deny readback, no provider calls. Linux, real account login, execution-side MCP enforcement, real session isolation and model routing remain unverified. No dependencies installed.
