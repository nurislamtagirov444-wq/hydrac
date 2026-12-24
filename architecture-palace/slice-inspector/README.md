# Palace Slice/1 — offline fixture inspector

This deliberately narrow Python 3.11+ standard-library CLI checks whether a **synthetic** input is compatible with a specific existing Relay fixture. It reads a status once. It does not execute the proposed request or prove a profile is authenticated or assigned to a real task.

The normative interface and acceptance checks are in [CONTRACT.md](CONTRACT.md). **This README documents the frozen contract, not an observed successful run.** The source fields pin the unchanged baseline modules and upstream Relay; record the actual integrated slice commit and build/test evidence separately. There is no live provider, MCP server, OpenCode login, external agent or other account connection here.

## Trust boundary

- Use two trusted, clean local checkouts of this repository, one containing the integrated inspector and the other pinned to Relay `9a1bf6aa1ee90c5205038c740fab435abc6b9288`. The P01, P02 and P03 module directories must match Palace baseline `29219a236a0acc2db95086da7c5fc13bf2f9f09b`. The example below checks these boundaries without fetching anything.
- Use only the bundled **public synthetic** `fixture-a` profile and a newly initialized launcher fixture in a dedicated private temporary directory. Never point the CLI at a real, restored or historical queue, an account session, or an existing unrelated directory. Never put tokens, real IDs, passwords or credentials into the input.
- The owner controls the Python interpreter, imports, checkouts, directory permissions and filesystem. Exclude concurrent replacement or stale restoration; this is not protection against another process acting as the same OS user, nor an OS-enforced sandbox. Relay startup may issue DDL after read-only marker preflight; the operation is business-read-only.
- The manifest binds static synthetic input and the fixture instance. The inspector verifies the raw configuration bytes both before and after P01 profile loading; the trusted owner must keep the config stable during that read (not an adversarial write/race defense). The manifest is not a permission grant, durable policy generation, canonical task/intent binding or proof of dispatch. The marker is not an authentication token.

## Run command

From the integrated checkout:

```text
python -B architecture-palace/slice-inspector/inspector.py MANIFEST.json PROFILE_CONFIG.json ABSOLUTE_FIXTURE_ROOT REQUEST.json
```

Supply existing input files. The absolute fixture root must belong to the pinned upstream initializer and contain its matching filesystem and database marker. The trusted Relay checkout must be on the local Python import path. The inspector must not initialize a fixture, create a second ledger, call P01 `selected()` or P02 `Broker.call()`, or modify any existing task state.

## Manifest (exact keys)

| Field | Required value |
|---|---|
| `schema` | `palace-slice/1` |
| `mode` | `fixture-plan-only` |
| `palace_source` | `29219a236a0acc2db95086da7c5fc13bf2f9f09b` |
| `relay_source` | `9a1bf6aa1ee90c5205038c740fab435abc6b9288` |
| `fixture_instance` | The 32 lowercase hex characters from the new fixture's `fixture-marker.json` field `instance` |
| `project`, `queue`, `task`, `reader`, `profile` | `relay-demo`, `local`, `fixture-task`, `worker-a`, `fixture-a`, respectively |
| `profile_config_sha256` | SHA-256 of the exact profile configuration file bytes |
| `profile_sha256` | SHA-256 of the selected profile object encoded with P02 `broker.encode` |
| `namespace` | P01 `view(profile)["session_namespace"]` |
| `server`, `tool` | Exactly `catalog` / `read` or `build` / `inspect`, present in both pinned P01 grants and P02 fixture defaults |
| `request_sha256` | SHA-256 of the exact request file bytes |
| `expected_relay_revision`, `expected_relay_epoch` | JSON integers `1`, `0`, respectively |

Do not add fields. JSON is bounded strict UTF-8; duplicate keys and nonfinite numbers are rejected. The selected profile must be the synthetic fixture provider and auth, with credential_ref `none`, model `fixture`, effort `none`. Every digest is lower-case hex. Canonical encoding is P02 `broker.encode(value)`: ASCII JSON, sorted keys, compact separators, no NaN. The manifest's `binding_sha256` in a successful response hashes its canonical object representation; this is distinct from the **raw file** config/request hashes. Whitespace or trailing-newline changes to the latter change their digests. The profile object digest uses the parsed object, not the original file spelling.

An example request (one exact canonical encoding; no final newline is required):

```json
{"id":"demo-catalog","jsonrpc":"2.0","method":"tools/call","params":{"arguments":{"item":"manual"},"name":"read"}}
```

Its server is bound separately in the manifest; no server or permission may be selected by arbitrary request properties. The other fixed request uses tool `inspect`, server `build`, and exactly one argument, `{"target":"debug"}` or `{"target":"release"}`. Catalog accepts exactly one item, `manual` or `status`. Use public request IDs only, with the P02 lower-case ASCII identifier rules and 1024-byte request bound. The P02 validation here is syntactic/capability compatibility, not execution.

## Copyable setup (Windows or Linux)

Use a trusted Python 3.11+ executable and Git. Save this helper as `make_slice_demo.py` **outside both checkouts**, in a directory you control. Pass the integrated Palace checkout and the separately pinned Relay checkout as two arguments. This creates only temporary example inputs and the **one upstream synthetic fixture** through its explicit trusted launcher. It does not create a Palace selection database or another task ledger. If you have not yet integrated the inspector, stop after reading the example; the command depends on that file. No network or dependency installation is needed for the example.

```python
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

BASE = "29219a236a0acc2db95086da7c5fc13bf2f9f09b"
RELAY = "9a1bf6aa1ee90c5205038c740fab435abc6b9288"

if len(sys.argv) != 3:
    raise SystemExit("usage: make_slice_demo.py PALACE_CHECKOUT RELAY_CHECKOUT")
palace_src, relay_src = (Path(a).resolve(strict=True) for a in sys.argv[1:])

def git(src, *args):
    return subprocess.check_output(
        ["git", "-C", str(src), *args], text=True
    ).strip()

for src in (palace_src, relay_src):
    if git(src, "status", "--porcelain", "--untracked-files=all"):
        raise SystemExit("Use clean trusted checkouts.")
if git(relay_src, "rev-parse", "HEAD") != RELAY:
    raise SystemExit("Wrong Relay commit.")
git(palace_src, "diff", "--exit-code", BASE, "--",
    "architecture-palace/profile-cli",
    "architecture-palace/mcp-broker",
    "architecture-palace/relay-adapter")

ap = palace_src / "architecture-palace"
inspector = ap / "slice-inspector" / "inspector.py"
if not inspector.is_file():
    raise SystemExit("Integrated inspector is missing.")

def load(name, file):
    spec = importlib.util.spec_from_file_location(name, file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

palace = load("example_palace", ap / "profile-cli" / "palace.py")
broker = load("example_broker", ap / "mcp-broker" / "broker.py")

env = os.environ.copy()
env["PYTHONPATH"] = str(relay_src)
env["PYTHONDONTWRITEBYTECODE"] = "1"

work = Path(tempfile.mkdtemp(prefix="palace-slice-demo-")).resolve()
root = work / "relay-fixture-demo"  # must not exist before init
subprocess.run(
    [sys.executable, "-B", "-m",
     "ssfx.relay_vnext.stdio_fixture_launcher",
     "init", "relay-readonly-fixture-v1", str(root)],
    cwd=relay_src, env=env, check=True,
)
marker = json.loads((root / "fixture-marker.json").read_text(encoding="utf-8"))
config = ap / "profile-cli" / "profiles.example.json"
profile = palace.load_profiles(config)["fixture-a"]

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def inspect(manifest, request):
    p = work / (request.stem + "-manifest.json")
    p.write_bytes(broker.encode(manifest))
    return subprocess.run(
        [sys.executable, "-B", str(inspector), str(p),
         str(config), str(root), str(request)],
        cwd=palace_src, env=env, check=False,
    ).returncode

for server, tool, args in (
    ("catalog", "read", {"item": "manual"}),
    ("build", "inspect", {"target": "debug"}),
):
    raw = broker.request("demo-" + server, tool, args)
    request = work / (server + ".json")
    request.write_bytes(raw)
    manifest = {
        "schema": "palace-slice/1",
        "mode": "fixture-plan-only",
        "palace_source": BASE,
        "relay_source": RELAY,
        "fixture_instance": marker["instance"],
        "project": "relay-demo",
        "queue": "local",
        "task": "fixture-task",
        "reader": "worker-a",
        "profile": "fixture-a",
        "profile_config_sha256": sha(config.read_bytes()),
        "profile_sha256": sha(broker.encode(profile)),
        "namespace": palace.view(profile)["session_namespace"],
        "server": server,
        "tool": tool,
        "request_sha256": sha(raw),
        "expected_relay_revision": 1,
        "expected_relay_epoch": 0,
    }
    if inspect(manifest, request) != 0:
        raise SystemExit("Expected fixture inspection was not accepted.")

# Deliberately wrong request digest. A new process must deny the input.
# This changes only the temporary manifest, never the Relay database.
bad = dict(manifest, request_sha256="0" * 64)
if inspect(bad, request) != 2:
    raise SystemExit("Unexpected exit code for the invalid digest.")

# Restore correct manifest and start a fresh read, not an operation retry.
if inspect(manifest, request) != 0:
    raise SystemExit("Expected repeated fixture inspection was not accepted.")
print("Temporary synthetic example directory:", work)
```

Invoke with real local checkout paths (the quotation marks are intentional, especially on Windows):

```text
python -B make_slice_demo.py "/absolute/path/to/palace-checkout" "/absolute/path/to/relay-checkout"
```

On Windows use ordinary absolute drive paths in place of the POSIX examples. The paths, helper location and setup-generated root must be private and trusted. The script retains temporary artifacts for review and intentionally does not delete or recreate a failed fixture. It never uses a real task. The initializer seeds only its one synthetic queued task; subsequent inspector calls are separate read-only observations. Merely running the helper and seeing the expected exit codes does not establish full acceptance.

## Interpret the response

Each response must have the permanent limits `fixture_only:true`, `external_execution_verified:false`, and `executes:false`. Expected outcomes:

| Exit | Inspection | Relay | Plan | Meaning |
|---|---|---|---|---|
| 0 | `ok` | Exact validated status; `QUEUED`, epoch 0, revision 1 | `compatible_fixture` | Compatible synthetic inputs and observed fixture state, not permission to run. |
| 0 | `ok` | Other exact validated status | `blocked` | State or revision prevents even the compatible plan. |
| 2 | `denied` | `null` | `not_evaluated` | Malformed manifest, bad input/config/request pins or tuple; do not dispatch. |
| 2 | `unavailable` | `null` | `not_evaluated` | Valid manifest with wrong fixture instance (reject before status), unreadable/denied/malformed status, or marker drift; no accepted observation. |

For a successful read the `relay` object is the exact P03 projection. A **read actual UNKNOWN** is a real state of this fixture with held/spent true; it stays blocked and must not be retried, re-armed, reset or treated as a confirmed failure. **Unavailable is not UNKNOWN**: the inspector does not know the task state and must not invent it. RELEASED is not a successful result either. No raw request, raw reply, secret, fabricated receipt or permission to launch belongs in the JSON output.

## Verification (to run after integration)

Keep the Relay checkout exact and clean as above. From the integrated Palace checkout, set the Relay import path using one of these shell-specific commands, then run the test suites. Replace the example paths with your two existing local checkouts; do not install a similarly named public package.

POSIX:

```sh
export PYTHONPATH="/absolute/path/to/relay-checkout"
export PYTHONDONTWRITEBYTECODE=1
python3 -B -m unittest discover -s architecture-palace/slice-inspector -p 'test_*.py' -v
python3 -B -m unittest discover -s architecture-palace/profile-cli -p 'test_*.py' -v
python3 -B -m unittest discover -s architecture-palace/mcp-broker -p 'test_*.py' -v
python3 -B -m unittest discover -s architecture-palace/relay-adapter -p 'test_*.py' -v
```

PowerShell:

```powershell
$env:PYTHONPATH = 'C:\absolute\path\to\relay-checkout'
$env:PYTHONDONTWRITEBYTECODE = '1'
python -B -m unittest discover -s architecture-palace/slice-inspector -p 'test_*.py' -v
python -B -m unittest discover -s architecture-palace/profile-cli -p 'test_*.py' -v
python -B -m unittest discover -s architecture-palace/mcp-broker -p 'test_*.py' -v
python -B -m unittest discover -s architecture-palace/relay-adapter -p 'test_*.py' -v
```

The P02 regression suite itself uses fixed spawned local fixture workers, and P01 tests create dedicated temporary planning state. That is separate testing of the old modules; the new inspector must not call those execution/selection paths. Never point those tests at owner data. Both platforms must record the exact Palace and Relay SHAs, Python version, actual test counts and failures, and the raw CI evidence. Verify that there **are** tests discovered, no reliance on a skipped dependency, and the contract's negative cases, no-dispatch instrumentation, schema/logical dump/files preservation, observed UNKNOWN vs unavailable, and fresh CLI passes. Exit code 0 alone is insufficient if zero tests ran. Review `CONTRACT.md` before any acceptance claim.

No live accounts, external execution, real MCP interoperability, canonical write path or durable policy revocation is accepted by this slice. No public credentials or personal data belong in the repository. No existing journal migration, no automatic replay and no provider calls.
