# Flowsmith Orchestration Runtime

**Status:** Current for the 2026-11-17 tree  
**Scope:** How a claimed queue job becomes a durable, observable run  
**Related:** [Architecture](ARCHITECTURE.md), [Execution engine](EXECUTION_ENGINE.md), [ADR index](adr/README.md), [MCP sandbox deployment](MCP_SANDBOX_DEPLOYMENT.md)

---

## 1. Purpose

The orchestration runtime is the layer between the queue and the workflow
engine. It owns the lifecycle of a run, not the business logic of an individual
node.

Its responsibilities are:

- enforce legal run-state transitions;
- create and persist checkpoints before a pause or retry;
- keep cancellation durable across processes and restarts;
- classify pauses for approval and credential re-authentication;
- finalize terminal state, telemetry, deliveries, metrics, and error workflows;
- record domain events through a transactional outbox;
- mediate agent/tool side effects through a policy-controlled gateway.

The design is a modular monolith. The runtime has no FastAPI imports and the
domain layer does not import `app.api`. Architecture boundaries are checked by
`scripts/check_architecture.py` and `backend/tests/test_architecture_boundaries.py`.

---

## 2. Runtime map

```
Queue job (Redis or PostgreSQL fallback)
        |
        v
backend/app/queue/worker.py
        |
        v
backend/app/execution_runtime.py::run_job
  - owns the SQLAlchemy session
  - injects engine, environment resolver, error workflow, HTTP client
        |
        v
backend/app/orchestration/run_coordinator.py::RunCoordinator.run
  - claim and transition to running
  - plan seed/checkpoint mode
  - invoke app.engine.executor.execute_workflow
  - watch durable cancellation
  - persist pause or terminal plan
  - emit events, metrics, deliveries, error workflow
        |
        +--> backend/app/orchestration/checkpoint.py
        +--> backend/app/orchestration/cancellation.py
        +--> backend/app/orchestration/finalizer.py
        +--> backend/app/orchestration/retry.py
        +--> backend/app/orchestration/scheduler.py
        +--> backend/app/platform/outbox.py
        +--> backend/app/approvals/service.py
        +--> backend/app/tools/gateway.py
```

Key entry points:

| Concern | Module |
|---|---|
| Claimed job execution | `backend/app/execution_runtime.py` |
| Run lifecycle | `backend/app/orchestration/run_coordinator.py` |
| Legal state transitions | `backend/app/orchestration/state_machine.py` |
| Replay/seed planning | `backend/app/orchestration/checkpoint.py` |
| Process-local + durable cancel | `backend/app/orchestration/cancellation.py` |
| Terminal and pause plans | `backend/app/orchestration/finalizer.py` |
| Retry policy | `backend/app/orchestration/retry.py` |
| Scheduling helpers | `backend/app/orchestration/scheduler.py` |
| Durable approvals | `backend/app/approvals/service.py` |
| Transactional outbox | `backend/app/platform/outbox.py`, `outbox_relay.py` |
| Tool policy gateway | `backend/app/tools/gateway.py` |
| MCP discovery and sandbox | `backend/app/tools/mcp/` |
| Execution service/repository seams | `backend/app/services/execution_service.py`, `backend/app/repositories/` |

---

## 3. Run lifecycle

### 3.1 States

`RunStatus` values are defined in `backend/app/platform/contracts.py` and match
the existing `executions.status` contract:

| State | Meaning |
|---|---|
| `queued` | Accepted and waiting for a worker |
| `running` | Claimed and executing |
| `waiting_approval` | Paused on a durable human-approval request |
| `waiting_auth` | Paused because a credential requires re-authentication |
| `retrying` | Scheduled for a retry |
| `cancelling` | Cancellation requested, not yet confirmed |
| `success` | Terminal success |
| `failed` | Terminal failure |
| `timeout` | Terminal timeout |
| `cancelled` | Terminal cancellation |

### 3.2 Legal transitions

`state_machine.py` defines the allowed transition graph and rejects illegal
moves. Examples:

- `queued -> running`, `queued -> cancelling`, `queued -> failed`
- `running -> waiting_approval`, `running -> waiting_auth`, `running -> retrying`
- `running -> success`, `running -> failed`, `running -> timeout`, `running -> cancelling`
- `waiting_approval -> running` after approval, or `-> failed` / `-> timeout` / `-> cancelled`
- `waiting_auth -> running` after reconnect, or terminal failure paths
- terminal states are immutable

`transition()` supports optimistic concurrency through `expected_version`. A
stale caller cannot overwrite a newer snapshot.

### 3.3 Start

The API creates the execution and enqueues a durable job. When a worker claims
the job, `RunCoordinator.run()`:

1. loads the execution row and returns `cancelled` immediately if a cancel
   landed before the claim;
2. performs a compare-and-swap into `running`, so a concurrent cancel is not
   clobbered by an unconditional read-modify-write;
3. computes queue wait time with timezone normalization for SQLite and
   PostgreSQL (`_queue_wait_ms`);
4. resolves credentials once for the run and caches them only for that
   execution;
5. invokes the engine with the selected seed/checkpoint plan.

Duplicate retry submissions are handled separately by
`ExecutionService.retry()`: an `idempotency_key` that matches an existing retry
history row returns the prior result with `idempotent_replay=True` instead of
creating another run.

### 3.4 Execution and checkpoints

Before the engine runs, the coordinator chooses a seed plan:

| Mode | Use |
|---|---|
| `fresh` | Normal run; no seed |
| `approval` | Resume after approval, replaying all nodes except the paused node |
| `node_retry` | Retry a failed node and descendants while keeping upstream output |
| `run_node` | Run one node with upstream context |
| `run_to_node` | Run the graph up to a target node without executing downstream nodes |

`checkpoint.py` stores node outputs and planned skipped nodes so a pause or
retry does not re-execute already-completed external side effects. The
`ancestor_ids()` helper is cycle-safe and transitive.

### 3.5 Pause plans

`finalizer.py` builds explicit plans:

- **Approval pause** - execution enters `waiting_approval`; the approval record
  is durable and carries the run, node, workflow, organization, workspace,
  reason, preview, risk tier, approvers, quorum, separation-of-duties flag, and
  expiry.
- **Auth pause** - execution enters `waiting_auth`; the credential can be
  reconnected and the run resumed without re-running completed nodes.
- **Terminal plan** - success, failure, timeout, or cancellation; persists node
  statuses, trace errors, timing, delivery links, telemetry, and metrics.

### 3.6 Cancellation

Cancellation has two layers:

1. **Process-local event** - `cancellation.signal(execution_id)` flips an
   in-process event so the engine can stop between nodes immediately.
2. **Durable DB flag** - a watcher polls the execution row; `cancelling` or
   `cancelled` flips the local event even when the worker that owns the job is
   in another process. This is what makes cancellation work across external
   workers and restarts.

The engine checks the event at node boundaries; cancellation is cooperative and
does not kill a node mid-call.

### 3.7 Finalization

The finalizer is the only place that writes terminal execution state. It:

- computes node statuses from the trace;
- attaches typed error codes per node;
- marks webhook deliveries;
- records execution-finished metrics;
- persists telemetry and trace data;
- triggers the configured error workflow exactly once, with no cascading error
  handlers for handler runs;
- emits `run.completed`, `run.paused`, `run.resumed`, or failure events.

---

## 4. Durable approvals

Approvals are first-class records in `approval_requests`, not ephemeral flags.

`backend/app/approvals/service.py` supports:

- create, list, get, approve, reject, cancel, and expire;
- quorum (`quorum >= 1`);
- separation of duties, so the requester cannot be the sole approver by default;
- per-request approver lists;
- TTL with `expires_at`;
- redacted arguments and preview payloads;
- a unique decision nonce to prevent double decisions;
- outbox events for `approval.requested` and `approval.decided`.

The API surface is in `backend/app/api/approvals.py`; the UI is the Approvals
page. A run resumes through the coordinator's approval seed plan, so completed
nodes are not replayed.

**Operational note:** approval requests are organization/workspace scoped. An
approver must have access to the run's workspace; otherwise the API returns a
non-enumerating error.

---

## 5. Transactional outbox and event relay

The outbox prevents a committed business transaction from losing its event.

`backend/app/platform/outbox.py`:

- writes an `outbox_events` row in the same transaction as the state change;
- gives each event a stable id, type, tenant/workspace/run scope, correlation
  id, payload, attempt count, and availability time;
- publishes in batches with at-least-once semantics;
- leaves unpublished rows available for the next pass;
- moves exhausted rows to a terminal failure state after `max_attempts`.

`backend/app/platform/outbox_relay.py` is a background loop that opens a short
database session per pass, publishes one batch through `RedisEventBus`, and
closes the session. It does not hold a connection or transaction between
intervals.

**Current runtime status:** the relay is feature-flagged by
`OUTBOX_RELAY_ENABLED`. The health endpoint reports `outbox_relay: disabled`
when the flag is off. The implementation is present and tested, but the local
stack is not currently running the relay. Enable it only after the Redis event
consumer is configured for the target environment.

Events are versioned contracts; see
[ADR-009](adr/ADR-009-event-versioning.md) and
[ADR-003](adr/ADR-003-transactional-outbox.md).

---

## 6. Tool gateway and MCP sandbox

### 6.1 Tool gateway

`backend/app/tools/gateway.py` is the single side-effect path for agent tools.
It enforces:

- tool registration and schema validation;
- workspace/organization scope;
- policy decisions (allow, deny, require approval);
- redaction of arguments in audit/event payloads;
- invocation metrics and error classification;
- routing to local tools or MCP executors.

The gateway is the boundary that makes "no raw side effects from the model"
enforceable. See [ADR-004](adr/ADR-004-tool-gateway.md) and
[ADR-007](adr/ADR-007-secrets.md).

### 6.2 MCP servers

`backend/app/tools/mcp/` implements:

- server registry and credentials (`registry.py`, `credentials.py`);
- tool discovery (`discovery.py`);
- invocation (`executor.py`);
- policy and approval integration (`policy.py`);
- stdio child-process transport (`stdio.py`);
- Docker sandbox backend (`sandbox.py`);
- orphan container reaping (`orphan_reaper.py`);
- client factory (`client_factory.py`).

MCP servers are untrusted by default. The default development backend is a host
subprocess; production requires the Docker backend with an image allowlist,
digest pinning, `--network none`, a read-only root, non-root user, and resource
limits. The operator contract is
[`MCP_SANDBOX_DEPLOYMENT.md`](MCP_SANDBOX_DEPLOYMENT.md).

**Current runtime status:** stdio MCP is implemented and tested. Docker sandbox
mode requires the Docker CLI/daemon topology described in the runbook and has
not been validated in the current local compose stack.

---

## 7. Data model

The orchestration runtime owns or writes these tables:

| Table | Purpose |
|---|---|
| `executions` | Authoritative run state and timing |
| `execution_steps` | Per-node trace rows |
| `execution_events` | Durable event log for streaming/replay |
| `approval_requests` | Durable human approvals and quorum |
| `outbox_events` | Transactional event fan-out |
| `mcp_servers` | MCP server definitions and sandbox config |
| `mcp_tool_cache` | Discovered tool metadata cache |
| `webhook_deliveries` | Inbound delivery linkage |
| `jobs` | Queue job state and worker ownership |

Schema parity is checked by `backend/scripts/check_schema_parity.py`. On
2026-11-17 it reported 57 tables matching model metadata at Alembic head
`e7f8a9b0c1d2`.

---

## 8. Configuration and flags

| Variable | Default | Effect |
|---|---|---|
| `QUEUE_EMBEDDED_CONSUMER` | `true` in development | Runs a worker consumer inside the API process |
| `OUTBOX_RELAY_ENABLED` | unset/disabled | Starts the outbox relay loop and reports it in `/api/readyz` |
| `MCP_STDIO_SANDBOX_BACKEND` | `subprocess` | `subprocess` (development) or `docker` (required in production) |
| `MCP_STDIO_SANDBOX_FALLBACK` | `fail` | Docker mode fails closed; it does not silently fall back |
| `MCP_STDIO_ALLOW_UNSANDBOXED` | `false` | Explicit production escape hatch; should remain false |
| `MCP_STDIO_DOCKER_IMAGE` / `..._IMAGES` | empty | Allowlisted sandbox images |
| `MCP_STDIO_DOCKER_REQUIRE_DIGEST` | `false` | Require digest-pinned images in production |
| `MCP_STDIO_DOCKER_NETWORK` / `..._NETWORKS` | `none` | Sandbox network policy |
| `MCP_STDIO_DOCKER_ORPHAN_TTL_S` | `3600` | Orphan container age before reaping |
| `MCP_STDIO_DOCKER_ORPHAN_SWEEP_INTERVAL_S` | `300` | Reaper cadence |

The full configuration surface is in `backend/.env.example` and
[`DEPLOYMENT.md`](DEPLOYMENT.md).

---

## 9. Failure modes and recovery

| Failure | Behavior |
|---|---|
| Worker crashes while running | Job lease expires; another worker reclaims; execution state and checkpoints are in PostgreSQL |
| Redis unavailable | PostgreSQL queue fallback is used; readiness reports the failure |
| Duplicate retry submission | Retry idempotency key returns the existing retry result instead of starting a second run |
| Approval expires | Approval moves to expired; the run follows the terminal/retry policy |
| Approval decision replay | Unique decision nonce rejects a second decision |
| Cancellation across processes | Durable `cancelling` flag is observed by the watcher |
| Outbox publish fails | Row remains pending and is retried; at-least-once delivery |
| MCP Docker daemon unavailable | Docker mode fails closed; no unsandboxed fallback |
| MCP orphan container | Labeled container is reaped after TTL by maintenance |
| Node retry | Seed plan keeps upstream outputs and excludes failed descendants |

Known limitations:

- The outbox relay is not enabled in the current local runtime.
- The Docker MCP sandbox is not deployed in the current local stack.
- The full backend suite has not been executed on an isolated test database in
  this cycle; see the current status report for the test-harness caveat.
- Multi-host failover is not proven beyond the published single-host benchmark.

---

## 10. Verification

| Check | Result on 2026-11-17 |
|---|---|
| Architecture boundaries | `scripts/check_architecture.py` passed |
| Schema parity | 57 tables, head `e7f8a9b0c1d2` |
| Runtime health | `/api/health` 200; `/api/readyz` 200 with PostgreSQL/schema/Redis OK |
| Orchestration/MCP/approval focused run | 232 passed; 34 setup/teardown errors caused by truncating the live development database while the app containers were connected |
| SQLite queue portability | 3 passed: FIFO/exclusive claim, stale requeue, future-retry eligibility |
| Frontend unit tests | 536 passed across 61 files |
| Backend lint | Ruff passed |
| Live Salesforce acceptance | Blocked on an expired sandbox token; the SQLite queue timeout root cause is fixed and the rerun reaches Salesforce (see `docs/LAUNCH_READINESS_CHECKLIST.md` gate C9) |
| Live HubSpot acceptance | Contact read passes; custom-object discovery returns 403 for the current token scope |

The focused run is evidence that the pure orchestration, checkpoint, approval,
outbox, and MCP tests execute. It is not a substitute for a clean full-suite run
on a dedicated test database.

---

## 11. Related decisions

- [ADR-001: Modular monolith with an extractable execution plane](adr/ADR-001-modular-monolith.md)
- [ADR-002: PostgreSQL as system of record](adr/ADR-002-postgres-system-of-record.md)
- [ADR-003: Transactional outbox](adr/ADR-003-transactional-outbox.md)
- [ADR-004: Tool gateway](adr/ADR-004-tool-gateway.md)
- [ADR-005: Durable approvals](adr/ADR-005-durable-approvals.md)
- [ADR-006: Untrusted MCP servers](adr/ADR-006-untrusted-mcp.md)
- [ADR-007: No raw secrets in agent context](adr/ADR-007-secrets.md)
- [ADR-008: Repository layer per aggregate](adr/ADR-008-repository-layer.md)
- [ADR-009: Versioned event and command contracts](adr/ADR-009-event-versioning.md)
- [ADR-010: Feature-flagged strangler migration](adr/ADR-010-feature-flagged-migration.md)
