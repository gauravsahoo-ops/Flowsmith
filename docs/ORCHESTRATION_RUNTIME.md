# Orchestration Runtime

Flowsmith executes workflows asynchronously through a durable queue and a
worker runtime. This document summarizes the boundaries between the engine,
the run coordinator, persistence, and live event delivery.

## Execution Lifecycle

1. **Submission** — `POST /api/workflows/{id}/run` (or a trigger) creates an
   `Execution` row in `queued` state and enqueues a job.
2. **Claim** — a worker claims the job atomically from PostgreSQL or Redis
   and marks the execution `running`.
3. **Run** — the execution runtime resolves workspace environment variables,
   credentials, and replay checkpoints, then invokes
   `execute_workflow` on the captured workflow snapshot.
4. **Finalize** — the run coordinator persists terminal or paused state,
   node statuses, trace previews, bounded results, delivery links, and
   telemetry. Delivery tracking and error-handler workflows run as durable
   side effects.

## Coordinator and Runtime Boundaries

- `app/orchestration/run_coordinator.py` owns the end-to-end job lifecycle,
  commits, telemetry finalization, pause/auth decisions, and error hooks.
- `app/orchestration/finalizer.py` contains pure plan builders for terminal,
  pause, and auth-pause outcomes.
- `app/orchestration/checkpoint.py` plans durable resume checkpoints and
  object-store keys for node outputs.
- `app/execution_runtime.py` is the process-facing surface used by both the
  embedded API consumer and standalone worker processes.

The runtime is stateless across processes: any worker can claim any job,
because execution rows and queue state are authoritative in shared storage.

## Engine Scheduling

The engine validates the graph, builds the ready-set scheduler, and executes
nodes with bounded parallelism (workflow `max_parallelism`, default 8).
Branches honor merge modes (`wait_for_all`, `wait_for_one`, `combine`), and
loops iterate over batches while accumulating downstream outputs. Node
execution receives a per-node context copy to keep concurrent branches from
racing on node identity and credentials. See
[EXECUTION_ENGINE.md](EXECUTION_ENGINE.md) for node contracts and expression
semantics.

## Events, Streaming, and Telemetry

- Executions emit lifecycle and node events (`node.started`, `node.step`,
  `node.completed`, `node.failed`, `execution.*`).
- The worker event sink persists events in `execution_events` in batches for
  external workers; the embedded consumer also publishes to the in-process
  event bus for WebSocket clients.
- Finalization writes normalized `ExecutionStep` rows and
  `ApiRequestTelemetry` records, keeping large payloads bounded and redacted.
- Live progress endpoints merge durable events with persisted rows while a
  run is still active.

## Cancellation, Pauses, and Resume

Cancellation is cooperative and durable: the cancel endpoint marks the row
`cancelling`, and a monitor task flips the shared cancellation event so
in-flight awaits and polling loops abort promptly. Human approvals and
credential re-authentication pause the run in `waiting_approval` or
`waiting_auth`, store the pause state and bounded results preview, and leave
the row open for resume. Resume seeds completed upstream outputs so side
effects are not re-run.

## Concurrency and Limiting

- Workflow-level parallelism is bounded by `max_parallelism`.
- Multi-item HTTP nodes use bounded per-item concurrency and preserve result
  ordering.
- Connector HTTP calls share a pooled client with timeouts, response-size
  caps, SSRF validation, provider throttling, and redaction.
- Worker heartbeats refresh job leases; stale claims are recovered and
  orphaned queued executions are reconciled by maintenance sweeps.

## Related Architecture Decisions

See the numbered records under `docs/adr/`, including
[ADR-001 modular monolith](adr/ADR-001-modular-monolith.md),
[ADR-002 PostgreSQL system of record](adr/ADR-002-postgres-system-of-record.md),
[ADR-003 transactional outbox](adr/ADR-003-transactional-outbox.md), and
[ADR-005 durable approvals](adr/ADR-005-durable-approvals.md).
