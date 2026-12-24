# P02 · Offline fixture MCP capability broker

Python 3.11+ standard library. Run from this directory:

```sh
python -m unittest -v test_broker
python broker.py
```

The demo should print three JSON receipts: completed, denied, completed. These are local fixture observations, not live MCP server evidence.

**Contract.** A bound executor passes a trusted profile, server and expected policy revision independently of an untrusted, size-bounded UTF-8 JSON-RPC `tools/call` envelope. A server advertisement, argument or result cannot grant a tool. An empty grant set is the default. Tests/demo explicitly install only the public fixture tuples matching the P01 example. Catalog/read accepts one `item` (`manual` or `status`); build/inspect accepts one `target` (`debug` or `release`). Additional keys, alternate casing, wildcard writes, stale revision, nonmatching scope and unknown tools are denied before dispatch. One in-flight call per instance; busy is not queued.

**Transport and bounds.** Each accepted request starts exactly one fixed fixture handler in a short-lived spawned Python process, never an arbitrary command, external connector or network host. Request/reply maximum: 1024 bytes each. A matching JSON-RPC reply must contain the exact expected public fixture content. The resulting receipt (at most 512 bytes) includes no raw arguments or response text, only a bounded public request ID, revision, outcome and SHA-256 of a validated reply. Use public operation IDs only. The timeout covers worker launch and response acceptance; OS cleanup can take additional time. No fallback or automatic retry. Kill/reap is resource cleanup, **not rollback**. After a deadline, malformed/missing reply or transport error, the caller must keep UNKNOWN; absence of evidence is not evidence that a call did not execute.

**Trust and scope.** Trusted local control code alone constructs policies and revokes grants. A lock rechecks grants and policy revision at the launch boundary. Revocation blocks subsequent starts; it does not cancel already-started work. The sample policy is in memory; policy revision is process-local, not an authorization token or durable identity. The broker owns no task database: the canonical executor/Relay must authenticate the profile, pin the policy generation across restarts, reserve/de-duplicate an intent before calling, hold UNKNOWN and reconcile authoritative evidence. Recalling this adapter manually can launch another operation. The caller adds task, source revision, policy generation and evidence location to its canonical record. No actual Relay integration, MCP initialization/discovery/SDK/HTTP/stdio interoperability, OS security sandbox, real credentials, providers or accounts are demonstrated.

**Coverage in the supplied unittest suite:** both fixture endpoints; A→B→A selection; exact grants and empty policy; denied write; revocation and stale revision; input/output bounds and unrelated/missing replies; timeout with one attempted server; busy refusal; invalid configuration. Test outcomes require executing the command above at the recorded commit, not inferring success from this list.
