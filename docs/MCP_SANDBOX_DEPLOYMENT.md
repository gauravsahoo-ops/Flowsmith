# MCP Sandbox Deployment Runbook

This runbook is the operator contract for MCP stdio sandboxing. It complements
[PHASE_3_TARGET_ARCHITECTURE.md](PHASE_3_TARGET_ARCHITECTURE.md) and
[OBSERVABILITY.md](OBSERVABILITY.md).

## 1. Defaults and precedence

- `MCP_STDIO_SANDBOX_BACKEND=subprocess` is the development/escape-hatch
  default. It shares the host filesystem and network and is **not** a
  production sandbox.
- Per-server `sandbox_backend`, `sandbox_image`, `sandbox_workspace_mode`,
  `sandbox_workspace_path`, `sandbox_network`, and `sandbox_read_only` override
  the global defaults when set.
- Global `MCP_STDIO_*` settings remain the fallback for missing/empty server
  fields.
- In production, subprocess mode is rejected unless
  `MCP_STDIO_ALLOW_UNSANDBOXED=true` is set explicitly. Docker mode fails
  closed if the daemon/image is unavailable; it never silently falls back.

## 2. Required production posture

```env
APP_ENV=production
MCP_STDIO_SANDBOX_BACKEND=docker
MCP_STDIO_DOCKER_IMAGE=ghcr.io/org/mcp-runner@sha256:...
MCP_STDIO_DOCKER_IMAGES=ghcr.io/org/mcp-runner@sha256:...
MCP_STDIO_DOCKER_REQUIRE_DIGEST=true
MCP_STDIO_DOCKER_NETWORK=none
MCP_STDIO_DOCKER_NETWORKS=none
MCP_STDIO_SANDBOX_WORKSPACE_MODE=ephemeral
```

Per-server Docker backends must provide an image that is in the allowlist (or
the global image). `sandbox_workspace_mode=configured` requires an absolute
`sandbox_workspace_path` under the configured workspace root and mounts it
read-only by default.

## 3. Docker daemon topology

Do **not** mount `/var/run/docker.sock` into the application container by
default. Docker API access is effectively root on the host.

Preferred options, in order:

1. **Dedicated sandbox host / remote Docker Engine over TLS.**
   - The Flowsmith app sets `DOCKER_HOST=tcp://sandbox.internal:2376`,
     `DOCKER_TLS_VERIFY=1`, and the client certificate paths.
   - The sandbox host has no application database/Redis credentials and a
     restrictive egress policy.
   - `configured` workspace bind paths refer to the **daemon host**, not the
     Flowsmith API host.
2. **Rootless Docker or a dedicated local daemon** with an explicit
   `DOCKER_HOST`, no raw socket, and a restricted Unix group.
3. **Socket proxy** that only allows the endpoints Flowsmith needs
   (`containers/create`, `containers/start`, `containers/delete`,
   `containers/inspect`, `images/inspect`) and is not exposed to untrusted
   networks. This is still a high-risk option; prefer 1 or 2.

The shipped runtime image does not include the Docker CLI. A deployment using
Docker mode must either add the CLI to the image or run the API/worker on a
host with the CLI and a dedicated daemon.

## 4. Image and command controls

- Pre-pull the image; `MCP_STDIO_DOCKER_PULL=never` is the default.
- Pin production images by digest and set
  `MCP_STDIO_DOCKER_REQUIRE_DIGEST=true`.
- Keep the image allowlist non-empty in production.
- Commands are parsed as argv (POSIX rules), never through a shell. Empty
  commands, NUL/CR/LF, leading-dash argv[0], excessive argument counts, and
  overlong arguments are rejected.
- Containers run with read-only root, tmpfs `/tmp` and `/run`, non-root
  `65534:65534`, `--cap-drop ALL`, `no-new-privileges`, pids/memory/CPU
  limits, `--network none` by default, and no host devices or Docker socket.
- Environment values are passed through a mode-0600 `--env-file`; they never
  appear in argv, logs, or error messages.

## 5. Orphan containers

Every sandbox container carries:

- `flowsmith.mcp.sandbox=true`
- `flowsmith.mcp.server=<id>`
- `flowsmith.mcp.created=<epoch seconds>`

The maintenance loop reaps labeled containers older than
`MCP_STDIO_DOCKER_ORPHAN_TTL_S` (default 3600s) using `docker rm -f`, with a
bounded per-sweep cap. The sweep is fail-open: it never crashes maintenance.
Run it manually if needed:

```powershell
python -c "from app.tools.mcp.orphan_reaper import reap_mcp_orphans; print(reap_mcp_orphans())"
```

## 6. Preflight

Run before enabling stdio MCP servers in an environment:

```powershell
.venv\Scripts\python.exe scripts/check_mcp_sandbox_deployment.py
```

The script validates:

- production does not use subprocess without the explicit escape hatch;
- Docker CLI/daemon is reachable and is a Linux daemon;
- the configured image/allowlist is present;
- the configured network is allowlisted;
- digest and image-allowlist best practices are warned about;
- a raw local Docker socket is flagged for review.

It prints a JSON object with `status`, `checks`, `warnings`, and `errors`, and
exits non-zero on errors. It never pulls images or prints credentials.

## 7. Readiness and rollback

- `/api/readyz` includes the outbox relay state (when enabled) and the
  Postgres/schema/Redis checks. MCP Docker availability is validated by the
  preflight and by fail-closed sandbox startup.
- If Docker mode is misconfigured, stdio MCP discovery/invocation fails with a
  stable `MCP_SANDBOX_*` error; there is no downgrade to subprocess.
- Rollback: set `MCP_STDIO_SANDBOX_BACKEND=subprocess` **only** with a deliberate
  production exception, or disable the affected MCP server in the registry.
  Existing stdio clients and credentials are unchanged.
