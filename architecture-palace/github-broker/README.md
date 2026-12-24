# P05 · Offline GitHub broker

Python 3.10+ standard library. This module inspects two **synthetic, pinned** repository snapshots. It cannot reach GitHub, invoke a workflow, push a branch, or open a real pull request. The SQLite file is an idempotency guard and time checkpoint for this fixture only, not a second project task ledger.

## Run

From the repository root:

```sh
python -m unittest discover -s architecture-palace/github-broker -p 'test_*.py' -v
```

On Windows, `py -3 -m unittest discover -s architecture-palace/github-broker -p "test_*.py" -v` also works with a supported interpreter. No dependency installation, tokens or network required. Each test owns a temporary database. The test implementation and a CI run are different pieces of evidence.

## Interface

- `Pins(repo, head_ref, head_sha, base_ref, base_sha)` binds one repository and both named branches to full revisions. The fixture accepts a deliberately narrow branch/path alphabet, not every name legal on GitHub. All-zero, identical, abbreviated, or moving selectors are rejected. Synthetic revision labels are not hashes of the in-memory file contents.
- `repo.read(pins, path, side="head"|"base")` returns the text or raises on a missing file. `repo.diff(pins, path)` returns a unified text comparison, not an applicable patch. Empty file additions/deletions can have no text hunk; use `status.changed_paths` to see them.
- `repo.status(pins)` returns changed paths and the required test's status (**read only; nothing is run**). The configured repository, head revision, required suite name and enum state must match, else UNKNOWN. The comparison and suite are fixtures, not a GitHub Checks verdict.
- `broker.request_draft(op, pins)` is an optional **simulated** write. Grant configuration is separate from the request and deny-by-default. It requires exact pins, unexpired grant, changes, and a passing required test. The durable reservation comes before submission. A second authorization immediately before dispatch revalidates the exact pins, required test, grants and time. An existing compatible draft can satisfy the operation without being created by this client.
- `broker.reconcile(op, pins)` is read-only with respect to the provider fixture. It accepts exactly one matching, still-draft row with both revisions/ref names and a positive PR number. No result, multiple results, or a mismatch leaves UNKNOWN. This does not release a reservation. Returning a historical confirmation on replay is not a statement that the draft is still open now.
- `FixtureBroker.close()` releases the local database connection. Preserve the same fixture DB for restarting clients. Exact replay returns its recorded state, never another send; aliasing either the operation ID or repository/head-branch/base-branch pair to a new intent is denied. There is deliberately no guard-reset or retry command.

## Clock and guard I/O

Every authorization check atomically records valid wall-clock observations in a singleton checkpoint in the same SQLite file, **before** evaluating expiry or other grant conditions. Values must be finite numeric seconds in [0, 2^53−1]; regression below the committed high-water mark denies fresh dispatch, including after restart. A denied expired grant still advances the checkpoint. A fresh clock and explicit valid grant can be evaluated once time catches up. Timestamp observations cannot establish what an unsampled or malicious clock did; the fixture assumes a trusted local clock and that the DB is not deleted, replaced or restored to stale bytes.

A new fixture DB creates the reservation and checkpoint tables together. Legacy DBs that have reservations but no clock checkpoint permit only historical replay/reconciliation, not fresh dispatch. No automatic migration or reset is authorized.

An SQLite read, reservation/commit or post-reservation update error returns UNKNOWN, with no new submission based on that error. After a successful reservation, no fault releases that hold. If the reservation or DB itself could not be read, UNKNOWN is conservative and does not prove a new row was durably created. A later explicit reconciliation may observe the same existing matching draft; it never submits. A previously confirmed row is historical evidence. If the DB cannot be opened, setup fails rather than enabling a different file.

## Coverage and boundaries

The supplied 19 tests cover pinned status/read/diff; input and revision drift; pending, stale and failed test results; explicit grants; readback of an existing draft; dropped responses; interruption before dispatch; restart and duplicate suppression; two concurrent clients on the same fixture database; invalid time, expiration followed by restart/rollback, rollback and expiry between authorization checks, pinned-ref drift before dispatch, legacy checkpoint absence, and SQLite read/write lock failures with separately reconciled evidence. Each returned operation status is labeled `offline-fixture`.

**Not live acceptance.** No external identity, network transport, OS sandbox, provider-side uniqueness, token scope, live draft number, or independent real GitHub response is verified. The in-memory provider is for one trusted local test process; the SQLite guard assumes a trusted local filesystem. Do not copy this guard into Relay as a second authoritative ledger or expose the mutable fixtures as a service. GitHub writes would require a separately authorized, supported adapter; it must account for moving refs and outside writers, then independently read back repository, head/base refs **and** object IDs, draft flag, and PR number. An ambiguous external outcome must remain held without retry.
