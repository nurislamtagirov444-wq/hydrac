# B16 / Z16: Docker MCP preflight

**Decision (2026-12-23):** Do not deploy the Gateway on the reported Windows Server. No compatible local Linux Engine was demonstrated there. The upstream standalone repository is archived; this assessment does not establish a maintained, supported standalone release. The doctor records **reported prerequisites**, not demonstrated compatibility, runtime availability, or permission to dispatch an MCP tool.

## What was observed, and by whom

[D1’s read-only report](https://github.com/nurislamtagirov444-wq/hydrac/pull/3#issuecomment-8006251037) describes Windows Server 2022 Standard, build 20348. Docker CLI was not on the observed PATH; D1 saw no Docker or WSL services, and `wsl --status` returned usage instead of usable status. Those are snapshot claims, not probes by D2. They do not prove that no Docker binary, WSL installation, or Engine exists anywhere. No compatible local Linux Engine was confirmed.

## Platform and maintenance evidence

- [Docker Desktop Windows FAQ](https://docs.docker.com/desktop/troubleshoot-and-support/faqs/windowsfaqs/): Windows Server is not supported by Docker Desktop. Do not treat workstation instructions or the presence of WSL as an exception.
- [Docker Engine binaries for Windows](https://docs.docker.com/engine/install/binaries/#install-server-and-client-binaries-on-windows): the native Windows Server daemon runs Windows containers, not Linux containers. Discovering a Windows Engine would not satisfy this Linux-container lane.
- [MCP Gateway](https://docs.docker.com/ai/mcp-catalog-and-toolkit/mcp-gateway/): Docker describes both [Desktop Toolkit](https://docs.docker.com/ai/mcp-catalog-and-toolkit/toolkit/) integration and a separate Gateway CLI plugin for Docker Engine without Desktop. The plugin uses an existing working Engine to run containerized servers; it does not supply a Linux Engine. A Windows plugin path in a manual is not Windows Server support for the Linux workload.
- [Official Gateway repository](https://github.com/docker/mcp-gateway): the owner archived it on **2026-12-17**; GitHub marks it read-only ([repository metadata](https://api.github.com/repos/docker/mcp-gateway), `archived: true`). The manual still points there for releases. Neither the published instructions nor an old binary prove ongoing fixes or compatibility with a given Engine. No maintained replacement or supported release pairing was verified in this assessment; this is not a claim that none exists.

## Offline doctor contract

`ssfx/docker_mcp_doctor.py` uses only supplied evidence. Example invocation for a **sanitized local fixture**, not a host probe:

```text
python -B -m ssfx.docker_mcp_doctor < snapshot.json
```

The CLI takes no arguments and consumes a finite, closed UTF-8 JSON input containing one object (at most 4096 bytes); duplicate keys and nonfinite numbers are rejected. The byte limit does not bound wall-clock time: reading standard input can block if a producer never closes its stream or completes the read. A caller must supply a finite input and enforce an external process deadline. Supply exactly these keys. This Linux example is synthetic; versions are illustrative, not recommendations:

```json
{
  "schema": 1,
  "host_os": "linux",
  "cli": "present",
  "cli_version": "28.1.0",
  "engine": "present",
  "engine_version": "28.1.0",
  "engine_os": "linux",
  "context": "local_owner_approved",
  "plugin": "present",
  "plugin_version": "v0.12.2"
}
```

- `schema`: integer 1. `host_os`: `linux`, `windows_server`, `windows_client`, `macos`, or `unknown`.
- `cli`, `engine`, `plugin`: `present`, `missing`, `unknown`, `error`, or `timeout`. `present` means reported as present in this particular sanitized observation; it is not evidence that a component is installed and accessible everywhere. Installation inventory, catalog membership, a reported presence/version, and observed operation are distinct evidence. Do not mark an Engine or plugin as present merely because it appears in a package listing or catalog; even presence is not a successful runtime observation. Each version is a numeric string of 2–4 dot-separated groups of 1–6 ASCII digits (optional initial `v`) or `null`; use `null` for every component not reported present. `engine_os` is the daemon’s OS, not the client host: `linux`, `windows`, or `unknown`; use `unknown` when the engine is not present.
- `context`: `local_owner_approved`, `other`, or `unknown`. This is a label for an independently established context, never a request to connect. Do not provide endpoints, context names, environment variables, raw Docker output, credentials, or identifiers.
- `status_scope` is always `local_prerequisites_only`. `status` applies only to **local prerequisites**: `reported_complete` means the fixture reports every required local Linux label and version; `blocked` means a known prerequisite fails; `unknown` means the evidence does not establish a verdict. The Linux example yields the local reason `local_linux_prerequisites_reported`, not a compatibility guarantee. The result contains `reasons` and `gateway_reasons` lists. Known blockers include `windows_server_desktop_unsupported`, `<component>_missing`, `linux_engine_required`, and `context_not_approved_local`. Missing versions, timeouts, errors and unverified context/host/engine OS are uncertain evidence; known blockers take precedence.
- A separate `gateway_status` remains `blocked` (`upstream_archived_no_supported_release_verified`). `compatibility_verified`, `dispatch_allowed`, and `live_verified` always remain false, including for the Linux example: neither specific version compatibility nor live operation is verified. Valid snapshots exit 1 while the gateway gate remains closed; invalid input, arguments, or input errors exit 2. There is intentionally no live probe mode.

## Compatibility plan for a different, owner-approved Linux host

1. Consider only an **existing**, user-owned Linux environment for which local use has already been approved. From an independently available, sanitized inventory, establish host OS, local context, CLI, Linux Engine and plugin versions. If no such inventory exists, leave the evidence unknown. Do not reach into another host, switch context, or forward a daemon socket.
2. Use the offline fixture to separate a known blocker from a missing observation. Even a complete Linux fixture does not establish that the stack works, that its specific server image supports the Engine OS/architecture, or that a tested release is maintained.
3. Before any separately scoped integration, require current official maintenance/security ownership, an explicit compatible plugin/Engine pairing, and target image platform evidence. If these cannot be established, leave the gateway blocked. `reported_complete` alone is not a basis to run workloads.

No host commands, Docker API calls, installs, service starts, plugin activation, image pulls, config writes, socket exposure, Desktop flag overrides, account/provider calls, or paid resources are part of this preflight. There is no live transport or end-to-end result.
