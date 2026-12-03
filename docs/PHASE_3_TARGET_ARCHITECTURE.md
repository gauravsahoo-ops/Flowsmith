# Flowsmith Phase 3 - Target Architecture and Technical Implementation Plan

**Date:** 2026-11-12  
**Base commit:** `f72e885`  
**Inputs:** `docs/PHASE_2_TECHNICAL_ASSESSMENT.md`, `docs/PHASE_2_REMEDIATION.md`,
`docs/ARCHITECTURE.md`, `docs/EXECUTION_ENGINE.md`, `docs/AI_GOVERNANCE.md`,
`docs/REPOSITORY_LAYER_PLAN.md`, `docs/LOGS_MONITORING_ARCHITECTURE.md`

---

## 0. Executive summary

Flowsmith should modernize as a **modular monolith with a separately
extractable execution plane**, not as a microservice rewrite.

The target architecture is organized around five durable capabilities:

1. **Run Orchestrator** - one authority for run state, scheduling, checkpoints,
   retries, cancellation, and recovery.
2. **Agent Runtime** - a first-class, durable ReAct runtime for workflow agents,
   builder agents, and operator agents.
3. **Tool Gateway** - the only path from an agent to a side effect, whether the
   tool is native, a connector operation, or an MCP tool.
4. **Approval Broker** - first-class human checkpoints with policy, quorum,
   expiry, escalation, and audit.
5. **Control/Execution Separation** - API and authoring remain in the control
   plane; workers, orchestrator, agent loops, and tool calls run in the execution
   plane.

The migration is a **strangler-fig program**: keep the existing FastAPI
application, public APIs, database, and workflow format stable while extracting
domain services behind ports and adapters. No big-bang rewrite, no tenant
migration, no workflow format break.

**Estimated program:** 14-19 weeks with 2-3 engineers, split into six workstreams
that overlap. The first shippable slice is the orchestrator extraction; the
agent/tool/approval slice follows once run state is durable and observable.

### 0.1 Implementation status (2026-11-13)

Implemented in the current tree:

- Architecture contracts: `app/platform/contracts.py` (event envelope, tool
  descriptor, policy decision, run snapshot/checkpoint, ports).
- Event helpers and in-memory bus: `app/platform/events.py`.
- Transactional outbox model/service/relay:
  `app/models/outbox_event.py`, `app/platform/outbox.py`,
  `app/platform/outbox_relay.py`, and the Redis Streams bus
  (`app/platform/redis_event_bus.py`). Relay is opt-in via
  `OUTBOX_RELAY_ENABLED`.
- Run state machine: `app/orchestration/state_machine.py`.
- Run coordinator with in-memory store/queue adapters:
  `app/orchestration/coordinator.py`.
- Tool registry with risk/idempotency metadata: `app/tools/registry.py`.
- Policy-enforced Tool Gateway: `app/tools/gateway.py`.
- Opt-in agent integration: `app/agents/tool_execution.py`, wired into
  `AIAgentNode` behind `AGENT_TOOL_POLICY_ENABLED` (default false).
- Durable approval request model, migration, service, and API:
  `app/models/approval_request.py`, `app/approvals/service.py`,
  `app/api/approvals.py`. Approval creation/decisions write outbox events in
  the same transaction and decisions write an audit event.
- Human-approval integration: `nodes/human_approval.py` creates the durable
  record; `resume_execution` mirrors the decision and treats a decided durable
  approval as authoritative.
- Durable mid-ReAct-loop tool approval:
  `app/agents/tool_execution.py` preflights a tool batch and raises
  `ToolApprovalRequired` before any call executes. `AIAgentNode` persists an
  encrypted checkpoint (messages, trace, tool cursor, pending call) in
  `Execution.pause_state`, creates the durable `ApprovalRequest`, and resumes
  exactly the approved call after the decision. Rejections fail with
  `APPROVAL_REJECTED`. The engine now stops scheduling descendants on a pause
  and the runtime persists/recover the pause state.
- Orchestration extraction foundation:
  `app/orchestration/checkpoint.py` (approval/retry/run-node/run-to-node seed
  planner used by `run_job`), `app/orchestration/retry.py` (bounded retry
  delay/budget policy, preserving `app.engine.executor` patch targets),
  `app/orchestration/cancellation.py` (process-local registry + durable cancel
  watcher), `app/orchestration/scheduler.py` (ready-set scheduler with
  pause/cancel/cycle semantics), `app/orchestration/finalizer.py` (pure
  pause/auth/terminal merge plans), and `app/orchestration/run_coordinator.py`
  (composes the job lifecycle). `run_job` is now a thin session-owning wrapper.
- Repository and application-service layer:
  `app/repositories/executions.py`, `approvals.py`, and `workflows.py` own the
  read queries. Execution writes (`start_execution`, `retry_execution`,
  `cancel`, `resume`) live in `app/services/execution_service.py`, which owns
  the CAS/transaction/queue/audit boundaries. `app/api/executions.py` keeps
  thin wrappers for the documented import/patch surface
  (`start_execution`, `has_running_execution`, `workflow_workspace`).
  Approval decision commits remain in `app/approvals/service.py` by design.
  `scripts/check_architecture.py` guards six domain packages.
- MCP sandbox and client factory:
  `app/tools/mcp/sandbox.py`, `app/tools/mcp/client_factory.py`. Subprocess is
  the default with minimal env and POSIX limits; Docker is opt-in with
  read-only root, tmpfs, non-root user, cap-drop, no-network by default,
  pids/memory/CPU limits, image/network allowlists, and fail-closed production
  policy. Per-server backend/image/workspace/network/read-only settings are
  persisted and wired through the factory (`e7f8a9b0c1d2` migration). An
  opt-in orphan-container reaper removes stale labeled containers.
- MCP sandbox deployment runbook and preflight:
  `docs/MCP_SANDBOX_DEPLOYMENT.md`,
  `scripts/check_mcp_sandbox_deployment.py`. The preflight validates production
  sandbox mode, Docker daemon/image/network contract, digest policy, and raw
  socket risk without pulling images or printing credentials.
- Outbox relay production gate: staging compose defaults
  `OUTBOX_RELAY_ENABLED=true`; `/api/readyz` reports `outbox_relay` and returns
  503 when enabled but not running.
- Tool-approval resume UX: the approvals detail drawer exposes an explicit
  "Resume run" action after a decision (no auto-resume) and reports 403/404/409
  failures.
- Nested sub-workflow approvals (Phase 1): database-sourced awaited children
  persist deterministic child `Execution` checkpoints, the root execution owns
  the `ApprovalRequest`, and the parent pauses with a public-only
  `type="sub_workflow"` descriptor. Resume replays completed child outputs and
  executes the paused child gate/tool without duplicating upstream side
  effects. Multi-item `onceForEach` uses one checkpoint per item, reuses
  completed items, stops at the first paused item, and never runs later items
  early. `defineBelow` children use a durable checkpoint tied to the parent
  workflow FK, and two-level nesting plus recursive descendant cancellation are
  covered. Child checkpoints are hidden from the default execution list and
  cannot be resumed or cancelled directly; parent cancellation cascades through
  all descendants. Fire-and-forget pause-capable children remain unsupported
  by design (there is no parent pause to resume).
- Tenant/workspace-scoped MCP server registry:
  `app/models/mcp_server.py`, `app/tools/mcp/registry.py`,
  `app/api/mcp_servers.py`.
- MCP tool policy and descriptor generation:
  `app/tools/mcp/policy.py` (untrusted/allowlist/risk decisions, namespaced
  `mcp.<server>.<tool>` descriptors).
- MCP execution adapter:
  `app/tools/mcp/executor.py` (policy → client → normalized, output-capped
  `ToolResult`).
- MCP tool discovery/cache:
  `app/models/mcp_tool_cache.py`, `app/tools/mcp/discovery.py`, and
  `POST /api/mcp/servers/{id}/discover`.
- MCP stdio transport and credential resolution:
  `app/tools/mcp/transport_stdio.py`, `app/tools/mcp/credentials.py`;
  discovery now resolves bearer/credential servers and selects stdio vs
  HTTP/SSE transport. Stdio includes the `initialize` handshake, minimal child
  environment, and POSIX memory/CPU limits.
- Approval UI: durable tool-approval tab on the existing `/approvals` page
  (`frontend/src/features/approvals/`), preserving the legacy run-pause inbox.
- MCP Servers UI: registry/discovery tab on the existing Integrations page
  (`frontend/src/features/mcp/`).
- Architecture guardrails: `scripts/check_architecture.py`, CI gates, and
  ADR-001..010 under `docs/adr/`.
- Deployment/CD definition: `.github/workflows/deploy.yml` (GHCR image, SBOM,
  signing, staging, protected production, rollback) plus
  `docs/DEPLOYMENT_PIPELINE.md`.
- Observability architecture: `docs/OBSERVABILITY.md` (OTel traces, log schema,
  metrics catalog, SLOs, dashboards, runbooks).
- Foundation tests: `backend/tests/test_phase3_foundation.py` (17 tests).
- Approval service/API tests: `backend/tests/test_approvals.py` (visibility,
  decision authority, fallback inbox, order/status, repository reads).
- Approval integration tests: `backend/tests/test_approval_integration.py`
  (7 tests, including pending-request cleanup on cancellation).
- Mid-loop tool approval tests: `backend/tests/test_agent_tool_approval.py`
  (10 tests, including API → queue → engine pause/decide/resume, rejection,
  encrypted-state binding, second-gated-call pause, and quorum enforcement).
- Nested sub-workflow approval tests:
  `backend/tests/test_subworkflow_approval.py` (27 tests: child checkpoint,
  root-owned request, approve/reject/resume, persisted-success reuse,
  multi-item reuse/pause, defineBelow, two-level nesting, recursive cancel,
  child-busy guard, timeout authority, event isolation, unsupported modes,
  and child-checkpoint API guards).
- Orchestration extraction tests: checkpoint seed planner (36), retry policy
  (28), cancellation ownership (65), scheduler pause/cancel/cycle (9),
  finalizer golden plans (40), and RunCoordinator (10); all included in the
  702-test integration suite.
- Repository/application-service tests: `backend/tests/test_repositories/`
  plus `backend/tests/test_services/test_execution_service.py` (28 write
  service tests) and the migrated handler coverage in the 702-test suite.
- MCP per-server/API/registry/discovery tests: **88 passed**.
- MCP sandbox/orphan-reaper tests: **51 passed** (`test_mcp_sandbox.py` +
  `test_mcp_orphan_reaper.py`), plus **1 opt-in live Docker round trip**
  (`test_mcp_docker_sandbox.py`) against a real `python:3.12-slim` container.
- MCP tool policy editing: `PATCH /api/mcp/servers/{id}/tools/{tool_id}` plus
  risk/enabled controls in the MCP Servers UI.
- Outbox tests: `backend/tests/test_outbox.py` (3 tests) plus
  `backend/tests/test_outbox_relay.py` (11 tests): **14 passed**.
- Approval UI tests: **21** frontend tests.
- Migration chain: merge revision `b7c8d9e0f1a2` joins the pre-existing
  telemetry/core heads; then `c8d9e0f1a2b3` (approvals), `d9e0f1a2b3c4`
  (MCP servers), `f4a5b6c7d8e9` (outbox), `c3d4e5f6a7b8` (MCP tool cache), and
  `e7f8a9b0c1d2` (per-server MCP sandbox columns). `alembic heads` reports a
  single head.

The in-repo Phase 3 implementation is complete as of 2026-11-16, subject to the
explicit fire-and-forget pause limitation and the operator/vendor gates listed
below.

Verification completed:

- Full backend suite (chunked `-n 2`, same test corpus): **4,310 passed,
  23 skipped, 0 failed**. The opt-in Docker sandbox test is skipped by default
  and was run separately (1 passed).
- Focused serial integration suite (orchestration, repositories, application
  services, MCP, approvals, nested workflows, engine, execution APIs,
  telemetry, reliability, architecture boundaries): **702 passed**.
- Nested sub-workflow approval suite (including child-checkpoint API guards):
  **27 passed**.
- MCP Docker sandbox live round trip (opt-in, real container): **1 passed**.
- Frontend approval tests: **21 passed**; MCP Servers UI tests: **2 passed**;
  full frontend coverage 33.68% statements / 34.93% lines / 24.69% functions;
  build and lint pass.
- Schema parity: migrations match models (58 tables); `alembic heads` reports
  the single head `e7f8a9b0c1d2`.
- Docker images rebuilt; `/api/health` is `ok`; `/api/readyz` reports schema
  `e7f8a9b0c1d2` and both Postgres/Redis ready.

Not yet completed: fire-and-forget pause-capable sub-workflows are explicitly
unsupported (there is no parent pause to resume), MCP production daemon
topology is an operator deployment step (the enforcement/preflight contract is
implemented), and execution of the deployment/CD workflow requires staging and
production secrets/protected environments. Live HubSpot/Salesforce
certification remains blocked on real vendor credentials. Those are sequenced
in section 12.

---

## 1. Current state and design drivers

### 1.1 Current topology

Today Flowsmith is a single FastAPI application that can run an embedded queue
consumer or external workers:

```mermaid
flowchart LR
    UI[React UI] --> API[FastAPI API]
    API --> PG[(PostgreSQL)]
    API --> Q{Queue adapter}
    Q -->|DB queue| W1[Embedded consumer]
    Q -->|Redis queue| W2[External worker]
    W1 --> EX[Execution runtime]
    W2 --> EX
    EX --> ENG[Workflow executor]
    ENG --> NODES[Native / connector / AI nodes]
    NODES --> EXT[External systems]
    API --> WS[WebSocket / SSE]
    EX --> WS
```

This is a sound starting point: it already has durable executions, worker
heartbeats, orphan recovery, cancellation, pause/resume, and telemetry. The
problem is not the deployment shape; it is that responsibilities are concentrated
in a few large modules.

### 1.2 Evidence from Phase 2

| Driver | Current evidence | Architectural consequence |
|---|---|---|
| Executor concentration | `engine/executor.py` 1,353 lines; `_run_one` 585 lines at `:654` | Scheduling, retry, trace, persistence, and node dispatch cannot evolve independently |
| Runtime concentration | `execution_runtime.py` `run_job` spans ~580 lines | Claim, execute, finalize, cancel, error handlers, and metrics are coupled |
| API/read-model coupling | `api/executions.py` 2,159 lines; `_build_execution_query` 283 lines at `:503` | Read models and query logic cannot be reused by workers or agents |
| Telemetry coupling | `services/telemetry_service.py` 2,380 lines; search matcher 589 lines at `:920` | Search and telemetry pipelines are hard to scale or test in isolation |
| AI registry concentration | `ai/llm_registry.py` 1,159 lines; `_init_all_providers` 923 lines at `:236` | Provider onboarding is code-heavy and error-prone |
| Tool surface | `ai/tools.py` 1,076 lines; `run_tool` at `:1052` | Tool policy, execution, approval, and formatting are one function |
| MCP is partial | `ai/mcp_client.py` 245 lines with an in-memory registry; `api/mcp.py` static tool list | No tenant-scoped MCP server registry, no stdio, no policy/approval integration |
| Approval is node-only | `nodes/human_approval.py` 122 lines; `run_tool` returns `pending_approval` as a string | Tool-level approvals do not durably pause the run |
| Coupling | 6 import cycles; `connectors.__init__` fan-out 169; `db` fan-in 106 | Module boundaries are weak; tests require large application slices |
| Confidence | Backend 14.1% / frontend 33.2% coverage; no architecture tests | Refactors need contract tests and import rules before movement |

### 1.3 Design drivers

- Preserve existing run semantics and public API behavior.
- Make run state and approvals durable before adding more agent autonomy.
- Make every side effect pass through one policy-enforced gateway.
- Treat MCP servers and tool output as untrusted input.
- Keep the system operable by a small team: one deployable initially, clear
  module boundaries, one database.
- Make observability and CI gates part of the architecture, not a later task.

---

## 2. Modernization strategy

### 2.1 Principles

1. **Modular monolith first.** Extract logical boundaries behind Python ports;
   deploy separately only when a boundary has independent scaling or security
   needs.
2. **Postgres is the system of record.** Runs, checkpoints, approvals, audit, and
   MCP configuration live in Postgres. Redis is transport/cache, not authority.
3. **Commands are explicit; events are facts.** Internal writes go through
   application services; state changes publish immutable events.
4. **Tool Gateway is mandatory.** No agent, node, or MCP client calls an external
   side effect directly.
5. **Approvals are first-class.** A pause is a persisted state, not an in-memory
   wait.
6. **Default deny for capabilities.** Agents receive explicit, scoped tool and
   data grants per run.
7. **Strangler migration.** New paths run beside old paths behind feature flags;
   delete old paths only after shadow/contract evidence.
8. **One versioned contract per boundary.** Event, tool, approval, and run
   contracts carry schema versions.

### 2.2 Target topology

```mermaid
flowchart TB
    subgraph CP["Control Plane"]
        UI[React UI]
        API[FastAPI API]
        AUTHOR[Workflow Authoring / AI Builder]
        CATALOG[Connector & Agent Catalog]
        ADMIN[Admin / Policy / Approvals UI]
    end

    subgraph EP["Execution Plane"]
        COORD[Run Orchestrator]
        SCHED[Graph Scheduler]
        AGENT[Agent Runtime]
        TOOLS[Tool Gateway]
        APPROVE[Approval Broker]
        WORKERS[Worker Pool]
        RECOVERY[Lease / Recovery Manager]
    end

    subgraph DATA["Data & Messaging"]
        PG[(PostgreSQL)]
        REDIS[(Redis Streams / Cache)]
        OUTBOX[(Outbox)]
        OBJECT[(Object Storage)]
    end

    subgraph EXT["External Boundary"]
        CONN[Connectors / APIs]
        MCP[MCP Servers]
        LLM[LLM Providers]
    end

    UI --> API
    API --> AUTHOR
    API --> CATALOG
    API --> ADMIN
    API --> COORD
    COORD --> SCHED
    SCHED --> WORKERS
    WORKERS --> AGENT
    WORKERS --> TOOLS
    AGENT --> TOOLS
    TOOLS --> CONN
    TOOLS --> MCP
    AGENT --> LLM
    COORD --> APPROVE
    APPROVE --> PG
    COORD --> PG
    COORD --> OUTBOX
    OUTBOX --> REDIS
    REDIS --> WORKERS
    WORKERS --> PG
    API --> WS[WebSocket / SSE]
    OUTBOX --> WS
```

The control plane and execution plane are **logical** boundaries at first. The
same image can run API, worker, or both. The important change is that execution
state and side effects no longer live inside route handlers.

### 2.3 Migration shape

```mermaid
flowchart LR
    A[Current monolith] --> B[Ports + repositories]
    B --> C[Run Orchestrator extraction]
    C --> D[Agent Runtime + Tool Gateway]
    D --> E[MCP registry + Approval Broker]
    E --> F[Queue consolidation + scale-out]
    F --> G[Legacy paths removed]
```

Each step has a feature flag and a rollback path. The old executor remains the
default until the new orchestrator passes shadow runs against the same workflow
snapshots.

---

## 3. Modules to refactor

### 3.1 Refactoring map

| Module | Current problem | Target | Phase |
|---|---|---|---|
| `backend/app/engine/executor.py` | 1,353 lines; `_run_one` 585 lines; scheduling, retry, dispatch, tracing, persistence intertwined | `orchestration/graph.py`, `orchestration/scheduler.py`, `orchestration/node_runner.py`, `orchestration/retry.py`, `orchestration/checkpoint.py` | 1 |
| `backend/app/execution_runtime.py` | `run_job` ~580 lines; claim/finalize/cancel/error paths coupled | `orchestration/coordinator.py`, `orchestration/finalizer.py`, `orchestration/recovery.py` | 1 |
| `backend/app/api/executions.py` | 2,159 lines; query builder 283 lines; read/serialization in route module | `executions/api.py` (thin), `executions/read_service.py`, `executions/repository.py` | 1-2 |
| `backend/app/services/telemetry_service.py` | 2,380 lines; search matcher 589 lines | `telemetry/search.py`, `telemetry/matchers.py`, `telemetry/pipeline.py` | 2 |
| `backend/app/db.py` + route queries | `db` fan-in 106; transaction boundaries inconsistent | `platform/db.py` + per-aggregate repositories per `REPOSITORY_LAYER_PLAN.md` | 1-3 |
| `backend/app/ai/llm_registry.py` | 1,159 lines; `_init_all_providers` 923 lines | `ai/providers/catalog.py` (data/table driven), `ai/providers/registry.py` | 2 |
| `backend/app/ai/client.py` | `chat_completion` complexity 39/111 statements | `ai/gateway.py` + provider adapters; one adapter per provider | 2 |
| `backend/app/nodes/ai_agent.py` | 411-line node owns the ReAct loop, memory, and output formatting | `agents/runtime.py`; node becomes a thin adapter | 2 |
| `backend/app/ai/tools.py` | 1,076 lines; registry + handlers + approval flag + runner | `tools/registry.py`, `tools/gateway.py`, `tools/native/*` | 2 |
| `backend/app/ai/mcp_client.py` | 245 lines; in-memory registry; HTTP-only; no per-tenant config | `tools/mcp/registry.py`, `tools/mcp/client.py`, `tools/mcp/policy.py`, `tools/mcp/transport/*` | 3 |
| `backend/app/api/mcp.py` | Static tool list; 245-line `call_mcp_tool`; admin tools exposed directly | `mcp/server.py` with typed tools, scopes, rate limits, adapter to application services | 3 |
| `backend/app/nodes/human_approval.py` | 122-line node owns pause persistence | `approvals/service.py`, `approvals/policy.py`; node delegates to broker | 4 |
| `backend/app/queue/worker.py`, `queue/db_queue.py`, `queue/redis_queue.py` | Two queue semantics; worker owns lifecycle decisions | `platform/queue/port.py`, `platform/queue/postgres.py`, `platform/queue/redis.py`, `workers/consumer.py` | 5 |
| `backend/app/api/auth.py` | 1,692 lines; login/session/MFA/SSO in one router | `identity/auth_service.py`, `identity/sessions.py`, `identity/api.py` | 2-3 |
| `backend/app/connectors/__init__.py` | 169-module fan-out; eager registration | `connectors/catalog.py`, lazy registry, generated definitions | 5 |
| `frontend/src/pages/CredentialsPage.jsx` etc. | 2,191 / 2,075 / 1,593-line components | Feature modules: `features/credentials`, `features/settings`, `features/executions` | 5 |
| `.github/workflows/ci.yml` | Good baseline, but no architecture/contract/security gates | PR/main/nightly/release pipelines with required checks | 6 |

### 3.2 Target package layout

```text
backend/app/
  platform/
    config.py          # settings, feature flags
    db.py              # engine/session, no domain queries
    events.py          # EventEnvelope, outbox publisher
    errors.py          # typed application errors
    observability.py   # logging, metrics, tracing setup
  identity/
    api.py             # thin auth/session routes
    service.py         # password/SSO/MFA/SCIM orchestration
    sessions.py        # AuthSession lifecycle/revocation
    permissions.py     # RBAC/ABAC decisions
  workflows/
    api.py
    repository.py
    validation.py
    versions.py
  executions/
    api.py             # thin read endpoints
    repository.py
    read_service.py    # list/detail/search projections
    finalizer.py
  orchestration/
    coordinator.py     # RunCoordinator
    graph.py           # compiled DAG
    scheduler.py       # readiness/parallelism
    node_runner.py     # node adapters
    retry.py
    checkpoint.py
    recovery.py
    state_machine.py
  agents/
    runtime.py         # durable ReAct loop
    planner.py
    memory.py          # adapter over existing tiers
    models.py          # AgentTask/AgentResult/AgentBudget
  tools/
    registry.py
    gateway.py         # policy + execution + redaction
    native/            # current TOOLS handlers
    mcp/
      registry.py
      client.py
      policy.py
      transport/http.py
      transport/stdio.py
  approvals/
    api.py
    service.py
    policy.py
    models.py
    notifications.py
  connectors/          # catalog + runtime adapters (existing, lazy)
  credentials/         # vault/resolver/rotation (existing)
  telemetry/
    api.py
    search.py
    matchers.py
    pipeline.py
    audit.py
  workers/
    consumer.py        # claim/execute loop
  api/                 # remaining thin routers
```

### 3.3 Boundary contracts

Create these as `typing.Protocol` interfaces or abstract base classes under
`platform/contracts.py`:

```python
class RunStore(Protocol):
    def create(self, command: StartRun) -> Run: ...
    def load(self, run_id: str) -> Run: ...
    def save_checkpoint(self, run_id: str, checkpoint: Checkpoint) -> None: ...
    def transition(self, run_id: str, event: RunEvent, expected_version: int) -> None: ...

class JobQueue(Protocol):
    async def enqueue(self, job: Job) -> str: ...
    async def claim(self, worker_id: str) -> Job | None: ...
    async def heartbeat(self, job_id: str, worker_id: str) -> None: ...
    async def complete(self, job_id: str, status: str) -> None: ...

class EventBus(Protocol):
    def publish(self, event: EventEnvelope) -> None: ...
    async def subscribe(self, topic: str, handler: Callable) -> None: ...

class ToolGateway(Protocol):
    async def invoke(self, request: ToolInvocation) -> ToolResult: ...

class ApprovalBroker(Protocol):
    async def request(self, request: ApprovalRequest) -> ApprovalDecision: ...
    async def decide(self, request_id: str, decision: ApprovalDecision) -> None: ...
```

Rules:

- Repositories return domain objects, not ORM sessions.
- Route handlers own HTTP concerns only: auth dependency, validation, response
  envelope.
- Workers call application services, not repositories directly.
- No domain module imports `api.*`; use `platform.events` for cross-boundary
  notifications.
- Import-linter rules make the dependency direction explicit.

---

## 4. AI agent architecture

### 4.1 Agent types

| Agent | Purpose | Default capabilities |
|---|---|---|
| **Workflow Agent** | Executes an `ai_agent` node inside a run | Tools declared on the node, read/write scoped to the run |
| **Builder Agent** | Generates/modifies workflows from natural language | Workflow read, draft write, simulator/validator; no runtime side effects |
| **Operator Agent** | Investigates executions, connectors, and platform health | Read-only diagnostics; approval for remediation actions |

All three use the same runtime, policy engine, tool gateway, memory adapter, and
trace format. They differ only in capability profile and approval policy.

### 4.2 Agent runtime

```mermaid
flowchart TB
    T[AgentTask] --> P[Planner / Prompt Assembly]
    P --> M[Model Gateway]
    M --> D{Decision}
    D -->|final| F[AgentResult]
    D -->|tool call| C[Capability Check]
    C -->|denied| X[Policy Denial + Audit]
    C -->|approval required| A[Approval Broker]
    A -->|approved| G[Tool Gateway]
    C -->|allowed| G
    G --> O[Observation + Redaction]
    O --> S[Checkpoint]
    S --> P
```

The runtime is a state machine, not an in-memory loop:

- `agent.started`
- `agent.iteration.started`
- `agent.model.completed`
- `agent.tool.requested`
- `agent.tool.completed` / `agent.tool.failed`
- `agent.approval.requested` / `agent.approval.decided`
- `agent.completed` / `agent.failed`

Each iteration persists:

- messages (with secrets redacted),
- model/provider/model id and token usage,
- tool calls and argument hashes,
- observations (truncated + content hash),
- budget consumed,
- next state.

### 4.3 Memory

Keep the existing six-tier memory model but put it behind `agents/memory.py`:

- working window (run-local),
- summary buffer (compressed),
- episodic vector/lexical memory,
- entity/fact store,
- scratchpad,
- full buffer.

Rules:

- Memory is scoped by `tenant_id`, `workspace_id`, `agent_id`, and `session_id`.
- Retrieved memory is labeled as untrusted context, not instructions.
- Secrets are never written to memory.
- A run can opt out; `memory_type=none` is the default for sensitive agents.
- Retention and deletion follow workspace policy.

### 4.4 Model gateway

Replace the monolithic provider registry with a data-driven catalog:

- provider id, display name, base URL, auth type, model list, capabilities
  (tool calling, JSON schema, vision, streaming), context window, cost.
- one adapter per provider family; retries/timeouts/circuit breakers in the
  gateway.
- routing policy: task type, cost ceiling, latency target, data residency,
  fallback order.
- hard budgets per run: max tokens, max cost, max iterations, wall-clock.
- no provider credentials in prompts; the gateway resolves a credential handle
  at call time.

### 4.5 Agent guardrails

- System policy is assembled by the runtime; user/tool content cannot modify it.
- Tool outputs are wrapped as `untrusted_observation` with provenance.
- Dynamic tool registration is forbidden at runtime; only pre-approved tools.
- The agent cannot approve its own request, change its budget, or grant scopes.
- Every tool call is checked against the run's capability set.
- Durable tool approval: gated side effects pause before execution, the
  checkpoint is encrypted and bound to the run/node, and resume executes only
  the approved call (a rejection fails with `APPROVAL_REJECTED`).
- Loop detection: repeated identical tool calls are rejected or require
  approval.
- Output validation: response format/JSON schema, size limits, PII redaction.
- Kill switch: cancel run, revoke capability token, quarantine agent profile.

---

## 5. Central orchestrator

### 5.1 Components

| Component | Responsibility |
|---|---|
| **RunCoordinator** | Accept `StartRun`, validate, persist run, enqueue, expose state |
| **GraphScheduler** | Compile DAG, compute readiness, enforce parallelism/fan-out limits |
| **NodeRunner** | Dispatch to native node, connector operation, agent runtime, approval, subworkflow |
| **CheckpointStore** | Persist node outputs, run state, retry counters, approval state |
| **RetryPolicy** | Classify retryable vs terminal, backoff, jitter, idempotency keys |
| **RecoveryManager** | Leases, heartbeats, orphan detection, resume/abort decisions |
| **Finalizer** | Terminal status, error handlers, deliveries, metrics, audit |
| **EventPublisher** | Outbox write in the same transaction as state change |

### 5.2 Run state machine

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running: worker claims
    queued --> cancelled: cancel before claim
    running --> waiting_approval: approval required
    running --> waiting_auth: credential reauth required
    running --> retrying: retryable failure
    retrying --> running: backoff elapsed
    waiting_approval --> running: approved
    waiting_approval --> failed: rejected/expired
    waiting_auth --> running: credential restored
    running --> success
    running --> failed
    running --> timeout
    running --> cancelling: cancel requested
    cancelling --> cancelled
    success --> [*]
    failed --> [*]
    timeout --> [*]
    cancelled --> [*]
```

Invariants:

- Only the coordinator writes terminal state.
- Every transition carries `expected_version` (optimistic concurrency).
- A worker lease is required to execute; lease loss stops further side effects.
- Checkpoints are written before the next node is scheduled.
- Resume replays persisted outputs; it never re-runs completed upstream nodes.
- Approval and auth pauses are durable and survive worker restart.

### 5.3 Scheduling and concurrency

- Per-run parallelism limit (default 4, workflow-configurable).
- Per-tenant and per-workspace concurrency quotas.
- Per-tool and per-MCP-server rate limits.
- Priority classes: interactive, scheduled, bulk.
- Fair-share scheduling across tenants.
- Backpressure: queue depth and DB pool metrics feed admission control.
- Fan-out caps for loops and subworkflows to prevent runaway graphs.

### 5.4 Durability and idempotency

- `run_id` and `node_id` form the idempotency scope for effects.
- Node adapters receive an idempotency key.
- Connector operations declare idempotency (`idempotent`,
  `conditionally_idempotent`, `non_idempotent`).
- Non-idempotent effects require approval or a compensating action.
- Outbox rows are written with the state change; a relay publishes to Redis
  Streams and marks delivered.
- Consumers dedupe by `event_id`; handlers are at-least-once safe.

### 5.5 Recovery

- Worker heartbeat + lease expiry -> orphan recovery.
- A recovered run resumes from the last checkpoint; side effects after the
  checkpoint are reconciled by idempotency key.
- Poison jobs go to a dead-letter queue with the run snapshot and trace.
- Cancellation is durable (`cancelling`) and cooperative between nodes.
- Recovery actions emit `run.recovered` and an audit event.

---

## 6. Agent communication

### 6.1 Model

Agents do not call each other directly. They communicate through the
orchestrator using typed commands and events.

```mermaid
sequenceDiagram
    participant O as Orchestrator
    participant A as Agent Runtime
    participant P as Policy Engine
    participant G as Tool Gateway
    participant M as MCP Server / Connector

    O->>A: AgentTask(task_id, goal, budget, capabilities)
    A->>A: plan + model call
    A->>P: authorize(tool, args, context)
    P-->>A: allow / deny / approval_required
    A->>G: invoke(tool, args, idempotency_key)
    G->>M: call
    M-->>G: result
    G-->>A: normalized observation
    A->>O: checkpoint + events
    A-->>O: AgentResult(status, output, trace)
```

### 6.2 Envelope

All internal messages use a versioned envelope:

```json
{
  "event_id": "evt_...",
  "event_type": "agent.tool.requested",
  "schema_version": 1,
  "occurred_at": "2026-11-12T10:00:00Z",
  "tenant_id": "org_...",
  "workspace_id": "ws_...",
  "run_id": "exec_...",
  "node_id": "agent_1",
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
  "correlation_id": "corr_...",
  "causation_id": "evt_...",
  "idempotency_key": "exec_...:agent_1:iteration_3:tool_2",
  "payload": {}
}
```

Rules:

- Commands are point-to-point and idempotent (`command_id`).
- Events are immutable facts, at-least-once, deduped by `event_id`.
- `schema_version` is mandatory; breaking changes require a new version.
- Payloads never contain raw credentials or unbounded tool output.

### 6.3 Event catalog

| Event | Producer | Consumers |
|---|---|---|
| `run.queued` | RunCoordinator | workers, UI |
| `run.started` | worker | UI, metrics |
| `run.paused` | coordinator | UI, approvals |
| `run.resumed` | coordinator | UI, metrics |
| `run.completed` | finalizer | UI, billing, audit |
| `node.started` / `node.completed` / `node.failed` | scheduler | UI, telemetry |
| `agent.iteration.completed` | agent runtime | telemetry, UI |
| `agent.tool.requested` / `agent.tool.completed` | agent runtime | policy, audit, UI |
| `approval.requested` / `approval.decided` / `approval.expired` | approval broker | UI, notifications, audit |
| `tool.invoked` / `tool.completed` / `tool.failed` | tool gateway | telemetry, audit |
| `connector.health_changed` | health monitor | UI, alerting |
| `audit.event` | all services | audit sink |

### 6.4 Multi-agent patterns

Supported patterns:

- **Single agent** with tools.
- **Supervisor + workers**: supervisor decomposes work and dispatches
  `AgentTask` messages; workers return `AgentResult`; no peer-to-peer calls.
- **Pipeline handoff**: deterministic workflow nodes pass typed outputs; agent
  nodes can consume them.
- **Human-in-the-loop**: approval broker pauses the supervisor or worker.

Not supported initially:

- Free-form agent chat rooms.
- Agents spawning arbitrary agents.
- Agents altering their own tool list or budget.

These require explicit product and security review.

---

## 7. MCP tool integrations

### 7.1 Current gap

The current code has:

- an in-memory `MCPRegistry` (`ai/mcp_client.py:196-245`),
- HTTP-only JSON-RPC calls,
- a static Flowsmith-as-MCP-server tool list (`api/mcp.py:42-173`),
- no tenant-scoped server configuration, tool policy, approval, or stdio.

Target: a persisted, policy-enforced MCP subsystem with both client and server
roles.

### 7.2 Data model

```text
mcp_servers
  id, tenant_id, workspace_id, name, transport (http|sse|stdio),
  endpoint, auth_type, credential_id, trust_level,
  allowed_tools (json), denied_tools (json), enabled,
  created_by, created_at, updated_at

mcp_tool_cache
  id, server_id, tool_name, description, input_schema,
  risk_class, discovered_at, schema_hash, enabled

mcp_invocations
  id, run_id, node_id, server_id, tool_name, arguments_hash,
  status, latency_ms, error_code, approval_id, created_at
```

### 7.3 Client flow

```mermaid
flowchart LR
    A[Agent Tool Call] --> R[MCP Registry]
    R --> P[Policy + Risk Check]
    P -->|denied| X[Deny + Audit]
    P -->|approval| H[Approval Broker]
    H -->|approved| C[MCP Client]
    P -->|allowed| C
    C --> T[Transport Adapter]
    T --> S[MCP Server]
    S --> N[Normalize + Cap Output]
    N --> A
```

Rules:

- Tool names are namespaced: `mcp.<server>.<tool>`.
- Discovery is cached; schema changes invalidate the cache and require review.
- Default trust is **untrusted**; only allowlisted tools are callable.
- Risk classes: `read_only`, `write`, `destructive`, `external_side_effect`,
  `financial`, `pii`.
- `write`+ requires approval by default; `destructive`/`financial` require
  quorum.
- Arguments are validated against the discovered JSON schema before invocation.
- Timeouts, output size caps (e.g. 256 KB), and rate limits are enforced at the
  gateway.
- stdio servers run in a sandboxed child process with CPU/memory/time limits and
  no host filesystem by default.
- HTTP/SSE servers go through the SSRF-safe egress proxy; private networks need
  an explicit workspace policy.
- Every invocation is audited with redacted arguments and a result hash.

### 7.4 Server mode

Flowsmith remains an MCP server for external agents, but the static tool list is
replaced by scoped, typed tools:

- OAuth2/PAT authentication with per-tool scopes.
- Tools map to application services, not raw SQL or admin functions.
- Admin tools (`create_backup`, etc.) are disabled by default and require an
  admin scope plus approval.
- `trigger_workflow`, `get_execution`, and `list_workflows` are read/write
  scoped per workspace.
- Rate limits and audit per client.
- Tool descriptions and schemas are versioned.

---

## 8. Human approval checkpoints

### 8.1 Policy tiers

| Tier | Example | Default decision |
|---|---|---|
| 0 - Read-only | list records, read execution | Auto-approve |
| 1 - Low-risk write | create a draft, update a non-critical field | Policy may auto-approve or notify |
| 2 - External side effect | send email, create CRM record, run workflow | Single approver |
| 3 - Destructive/high-value | delete records, bulk update, payment/refund | Two approvers or manager + owner |
| 4 - Security-sensitive | credential change, permission grant, MCP server enable | Admin + security reviewer |

Policy inputs: tool risk class, connector operation idempotency, data
classification, amount/value thresholds, workspace policy, agent profile, run
origin (manual/schedule/webhook).

### 8.2 Approval request

```text
ApprovalRequest
  id, tenant_id, workspace_id, run_id, node_id, tool_name
  risk_tier, reason, summary
  arguments_redacted, preview/diff, affected_resources
  requested_by, requested_at, expires_at
  approvers (user/role/group), quorum, separation_of_duties
  status (pending|approved|rejected|expired|cancelled)
  decision, decided_by, decided_at, decision_nonce, signature
```

### 8.3 Flow

```mermaid
sequenceDiagram
    participant A as Agent/Node
    participant O as Orchestrator
    participant P as Policy Engine
    participant B as Approval Broker
    participant U as Approver
    participant G as Tool Gateway

    A->>P: authorize(action)
    P-->>A: approval_required(request_spec)
    A->>O: request checkpoint
    O->>B: create ApprovalRequest
    O-->>A: suspend run (waiting_approval)
    B->>U: notify (inbox/email/Slack)
    U->>B: decision + nonce
    B->>B: verify identity/quorum/SoD
    B->>O: resume(run_id, decision)
    O->>G: invoke approved action
    G-->>O: result
```

Rules:

- The pause is a persisted run checkpoint, not an in-memory wait.
- Resume is idempotent; replaying a decision cannot execute twice.
- The agent cannot approve, reject, or alter approvers.
- Separation of duties: requester cannot be sole approver for tier 3/4.
- Expiry policy: reject and fail the run, or escalate; configurable per policy.
- Notifications contain a signed, short-lived action link; no secrets in URLs.
- Approval decisions are audited with before/after state and evidence hash.

### 8.4 API and UI

- `GET /api/approvals?status=pending` - inbox.
- `GET /api/approvals/{id}` - evidence, diff, risk reason.
- `POST /api/approvals/{id}/decide` - approve/reject with nonce.
- `POST /api/approvals/{id}/escalate` - reassign.
- WebSocket/SSE event: `approval.requested`, `approval.decided`.
- UI: approval drawer with run context, redacted arguments, affected resources,
  diff/preview, and audit trail.

---

## 9. Security and permission boundaries

### 9.1 Zones

```mermaid
flowchart LR
    PUB[Public Edge] --> CP[Control Plane]
    CP --> EP[Execution Plane]
    EP --> EG[Egress Gateway]
    EG --> EXT[External Systems]
    EP --> VAULT[Credential Vault]
    CP --> VAULT
    EP --> AUDIT[Immutable Audit]
    CP --> AUDIT
```

- **Public edge:** TLS, WAF/rate limit, auth.
- **Control plane:** API, authoring, admin; no direct external side effects.
- **Execution plane:** workers, agents, tool gateway; least-privilege service
  identity.
- **Egress gateway:** SSRF-safe HTTP, allowlists, private-network policy.
- **Vault:** envelope encryption, short-lived credential leases.

### 9.2 Identity and authorization

- Reuse existing OIDC/SAML/SCIM and AuthSession.
- Roles: owner, admin, editor, runner, viewer, approver, auditor.
- Resource permissions: workflow, credential, data table, connector, MCP
  server, run.
- Agent capability tokens are per-run, scoped, expiring:
  - `tool:<name>:invoke`
  - `connector:<id>:<operation>`
  - `data:<table_id>:read|write`
  - `workflow:<id>:run`
  - `approval:request`
- Default deny; policy decision returns allow/deny/approval with a reason code.
- Tenant isolation is enforced in repositories, not only route handlers.
- Service-to-service identity uses mTLS or signed service tokens when the
  execution plane is split out.

### 9.3 Secrets

- Agents and prompts receive credential handles, never raw secrets.
- Tool Gateway resolves the secret at the last possible moment.
- Logs/traces/events redact secret fields and tool arguments by schema.
- Credential rotation and revocation invalidate leases.
- No secrets in MCP URLs, prompts, memory, or approval notifications.

### 9.4 Prompt injection and untrusted content

- Tool/MCP output is labeled `untrusted_observation`.
- Retrieved documents and web content are data, never system instructions.
- The runtime strips control directives and enforces output schemas.
- Tool calls are authorized by policy, not by model claims.
- Dynamic tool discovery cannot expand the run's capability set.
- High-risk actions require human approval regardless of model confidence.
- Content provenance (source, hash, trust level) is recorded in the trace.

### 9.5 Sandbox and egress

- Code node: existing child-process sandbox; keep CPU/memory/time limits.
- MCP stdio: sandboxed subprocess/container; no host FS by default.
- MCP HTTP/SSE and connectors: egress gateway + SSRF policy + TLS.
- Per-tool rate limits and circuit breakers.
- Kill switch per run, agent, workspace, and MCP server.

### 9.6 Audit

- Append-only audit table with hash chain (`prev_hash`, `event_hash`).
- Events: auth, permission change, credential access, tool invocation, approval,
  MCP server change, config change.
- Separate retention from operational logs.
- Export to SIEM; tamper-evident verification job.

---

## 10. CI/CD workflow

### 10.1 Pipeline shape

```mermaid
flowchart LR
    PR[Pull Request] --> L[Lint + Typecheck]
    L --> U[Unit + Contract]
    U --> C[Coverage Ratchet]
    C --> S[SAST + Secret Scan]
    S --> D[Dependency Audit]
    D --> M[Migration Up/Down]
    M --> B[Frontend Build + E2E Smoke]
    B --> R[Review + Required Checks]
    R --> MAIN[Merge to Main]
    MAIN --> I[Build Signed Image + SBOM]
    I --> STG[Deploy Staging]
    STG --> SM[Smoke + E2E]
    SM --> CAN[Canary 10%]
    CAN --> PROD[Production]
    PROD --> RB[Rollback on SLO breach]
```

### 10.2 Required PR checks

| Gate | Tooling | Blocking |
|---|---|---|
| Version consistency | `scripts/check_version_consistency.py` | Yes |
| Backend lint/typecheck | ruff, pyright | Yes |
| Backend unit/contract | pytest, coverage ratchet | Yes |
| Frontend lint/test/build | oxlint, vitest coverage, vite build | Yes |
| E2E smoke | Playwright (critical paths) | Yes |
| Dependency audit | pip-audit, npm audit (production) | Yes |
| SAST/secret scan | bandit, secret scanner | High findings block |
| Migration check | alembic upgrade/downgrade on empty DB | Yes |
| Schema parity | existing parity script | Yes |
| Architecture rules | import-linter / dependency-cruiser | Yes |
| OpenAPI diff | breaking-change check | Yes |
| Container scan | Trivy/Grype | High/critical block |
| License/SBOM | CycloneDX | Report |

### 10.3 Main, nightly, release

- **Main:** build once, sign image (cosign), publish SBOM/provenance, deploy
  staging, run migrations, smoke, canary.
- **Nightly:** live vendor acceptance (`pytest -m live`), load/soak, DR drill,
  dependency scan, MCP contract tests.
- **Release:** semantic version, changelog, Helm chart, migration plan,
  rollback rehearsal.

### 10.4 Database and rollout

- Expand/contract migrations only; no destructive change in the same release.
- Migrations run as a separate job before app rollout.
- Feature flags for orchestrator, agent runtime, MCP, and approvals.
- Canary by tenant/workspace; compare error rate, latency, and run success.
- Rollback: previous image digest + forward-compatible schema.

---

## 11. Monitoring and logging

### 11.1 Telemetry architecture

```mermaid
flowchart LR
    API[API] --> OTEL[OpenTelemetry SDK]
    WORKER[Worker/Orchestrator] --> OTEL
    AGENT[Agent Runtime] --> OTEL
    TOOL[Tool Gateway/MCP] --> OTEL
    OTEL --> COL[Collector]
    COL --> TRACE[Tracing Backend]
    COL --> MET[Metrics Backend]
    COL --> LOG[Log Store]
    API --> AUDIT[Audit Store]
    WORKER --> AUDIT
```

- Propagate W3C `traceparent` through job payloads, events, and MCP calls.
- Every span carries `tenant_id`, `workspace_id`, `run_id`, `node_id`,
  `tool_name`, `agent_id` (no secrets).
- Sampling: head-based for normal runs; tail-based retain errors/slow runs.
- Logs are JSON with `timestamp`, `level`, `service`, `event`, `correlation_id`,
  `trace_id`, `run_id`, `tenant_id`, `message`, `error_code`.
- Audit events are separate from operational logs and immutable.

### 11.2 Metrics

| Domain | Metrics |
|---|---|
| Runs | started, completed by status, duration, queue wait, p95/p99 |
| Queue | depth, oldest age, claim latency, lease expiry, dead-letter |
| Nodes | duration, retries, failures by node type/error code |
| Agents | iterations, tool calls, tokens, cost, model latency, loop detection |
| Tools/MCP | invocations, latency, error rate, timeouts, output size |
| Approvals | requested, pending age, decision latency, expiry, escalation |
| Connectors | request rate, error rate, auth failures, rate limits |
| Platform | DB pool, statement timeouts, Redis lag, worker heartbeats |

### 11.3 SLOs and alerts

| SLO | Target | Alert |
|---|---|---|
| API availability | 99.9% | 5xx rate > 1% for 5m |
| Run success rate | > 99% excluding user errors | burn-rate alert |
| p95 run latency | per workflow class | > 2x baseline for 10m |
| Queue wait p95 | < 5s interactive | > 30s for 5m |
| Approval backlog | < 10 pending/workspace | oldest > 1h |
| Tool error rate | < 1% | > 5% for 5m |
| DB pool saturation | < 80% | > 90% for 5m |

### 11.4 Dashboards and runbooks

- Platform health: API, DB, Redis, workers, queue.
- Execution: throughput, success/failure, latency, top error codes.
- Agent/tool: iterations, cost, tool errors, MCP health.
- Approvals: backlog, age, approver load.
- Connectors: per-provider health and rate limits.
- Runbooks for: queue backlog, worker loss, DB saturation, MCP compromise,
  approval deadlock, credential outage.

---

## 12. Implementation plan

### 12.1 Workstreams

| Phase | Weeks | Deliverable | Exit criteria |
|---|---|---|---|
| **0 - Foundation** | 1-2 | ADRs, ports/contracts, package skeleton, import-linter, event envelope, feature flags | Architecture tests pass; no behavior change |
| **1 - Orchestrator** | 3-4 | RunCoordinator, GraphScheduler, CheckpointStore, outbox, recovery | Shadow runs match old executor; pause/resume/cancel tests pass |
| **2 - Repositories & read models** | 3-4 (overlap) | Execution/workflow/credential repositories; read services | Route handlers thin; query-count and contract tests pass |
| **3 - Agent runtime & tool gateway** | 3-4 | AgentRuntime, model gateway, tool registry/gateway, policy | Existing agent tests pass; new budget/deny tests pass |
| **4 - MCP** | 2-3 | DB registry, HTTP/SSE/stdio transports, tool policy, server mode | MCP contract tests; SSRF/sandbox tests; audit |
| **5 - Approvals** | 2-3 | ApprovalRequest model, policy tiers, API/UI, notifications | Tool-level pause/resume; quorum/expiry/SoD tests |
| **6 - CI/CD & observability** | 2 (overlap) | Required checks, SBOM/signing, OTel dashboards, live/load jobs | Gates enforced; SLOs/alerts live |
| **7 - Scale & cutover** | 2-3 | Queue consolidation, multi-host, canary, legacy removal | 2x benchmark; failover drill; old path deleted |

Total: **14-19 weeks** with 2-3 engineers. Phases 1-2 and 3-4 can overlap; phase 5
depends on the orchestrator and tool gateway.

### 12.2 First 30 days

1. Write ADR-001..008 and freeze the event/tool/approval contracts.
2. Add `platform/contracts.py` and import-linter rules.
3. Extract `RunCoordinator` and `CheckpointStore` behind a feature flag.
4. Move execution list/detail queries into a read service.
5. Add OTel spans around claim -> execute -> finalize and the outbox relay.
6. Add contract tests for the current executor and approval flow as a safety net.

### 12.3 First 90 days

- Orchestrator default for new runs; old path shadow-only.
- Agent runtime extracted; existing `ai_agent` node delegates to it.
- Tool gateway mediates native tools, connector operations, and MCP.
- Approval broker handles tool-level and node-level pauses.
- MCP server registry persisted and tenant-scoped.
- CI gates for architecture, contracts, migrations, coverage, SBOM.
- Dashboards and SLO alerts live.

### 12.4 Cutover rules

- New orchestrator runs in shadow for at least 1,000 representative runs.
- Compare terminal status, outputs, node statuses, retries, and latency.
- Zero unexplained divergence before default-on.
- Keep old executor behind a flag for one release after cutover.
- Rollback requires no schema rollback (expand/contract).

---

## 13. Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Execution behavior drift | Wrong workflow outcomes | Shadow runs, golden traces, contract tests, feature flag |
| Approval deadlocks | Runs stuck indefinitely | Expiry/escalation policy, backlog alerts, manual override with audit |
| MCP supply-chain compromise | Data exfiltration / destructive action | Untrusted default, allowlist, sandbox, egress, quorum approval |
| Prompt injection via tool output | Unsafe actions | Untrusted labels, policy gate, no dynamic capabilities, human approval |
| Queue migration regressions | Lost/duplicate jobs | `JobQueue` port, dual-run, idempotency, dead-letter, drain procedure |
| Repository refactor drift | Auth/data leaks | Slice-by-slice, contract tests, tenant-isolation tests |
| Agent cost/latency | Budget overrun | Per-run budgets, model routing, caching, kill switch |
| Team capacity | Program stalls | Phase gates, small slices, no big-bang, defer non-critical modules |
| Coverage remains low | Regressions | Ratchet gate, contract tests per boundary, patch coverage |

---

## 14. Architecture decision records

| ADR | Decision | Rationale |
|---|---|---|
| ADR-001 | Modular monolith + extractable execution plane | Preserves delivery speed; avoids distributed-system overhead |
| ADR-002 | Postgres is the system of record; Redis is transport/cache | Durable runs/approvals; Redis loss must not lose state |
| ADR-003 | Transactional outbox + at-least-once events | Reliable events without dual-write inconsistency |
| ADR-004 | Tool Gateway is the only side-effect path | Central policy, approval, redaction, audit |
| ADR-005 | Approvals are first-class durable entities | Tool-level HITL, quorum, expiry, audit |
| ADR-006 | MCP servers are untrusted by default | Supply-chain and prompt-injection defense |
| ADR-007 | No raw secrets in agent context | Limit blast radius; resolve at tool boundary |
| ADR-008 | Repository layer per aggregate, migrated incrementally | Testability, tenant isolation, transaction clarity |
| ADR-009 | One event/command schema with versioning | Safe evolution across services and replays |
| ADR-010 | Feature-flagged strangler migration | Rollback and shadow evidence |

---

## Appendix A - Target package tree

```text
backend/app/
  platform/
    config.py
    db.py
    contracts.py
    events.py
    errors.py
    observability.py
    queue/
      port.py
      postgres.py
      redis.py
  identity/
    api.py
    service.py
    sessions.py
    permissions.py
  workflows/
    api.py
    repository.py
    validation.py
    versions.py
  executions/
    api.py
    repository.py
    read_service.py
    finalizer.py
  orchestration/
    coordinator.py
    graph.py
    scheduler.py
    node_runner.py
    retry.py
    checkpoint.py
    recovery.py
    state_machine.py
  agents/
    runtime.py
    planner.py
    memory.py
    models.py
  tools/
    registry.py
    gateway.py
    native/
    mcp/
      registry.py
      client.py
      policy.py
      transport/
  approvals/
    api.py
    service.py
    policy.py
    models.py
    notifications.py
  connectors/
  credentials/
  telemetry/
  workers/
  api/
```

## Appendix B - Contract sketches

### Event envelope

```python
@dataclass(frozen=True)
class EventEnvelope:
    event_id: str
    event_type: str
    schema_version: int
    occurred_at: datetime
    tenant_id: str
    workspace_id: str | None
    run_id: str | None
    node_id: str | None
    trace_id: str | None
    correlation_id: str
    causation_id: str | None
    idempotency_key: str | None
    payload: dict[str, Any]
```

### Tool descriptor

```python
@dataclass(frozen=True)
class ToolDescriptor:
    name: str                    # mcp.<server>.<tool> or native.<name>
    description: str
    input_schema: dict[str, Any]
    risk_class: str              # read_only|write|destructive|external_side_effect|financial|pii
    idempotency: str             # idempotent|conditionally_idempotent|non_idempotent
    timeout_s: float
    max_output_bytes: int
    source: str                  # native|connector|mcp
    source_id: str | None
```

### Approval policy decision

```python
@dataclass(frozen=True)
class PolicyDecision:
    outcome: str                 # allow|deny|approval_required
    reason_code: str
    risk_tier: int
    required_approvers: list[str]
    quorum: int
    expires_in_s: int
    evidence: dict[str, Any]
```

## Appendix C - Acceptance checklist

- [ ] Old and new orchestrators produce identical terminal state/output on the
      shadow corpus.
- [ ] Tool-level approval pauses and resumes durably across worker restart.
- [ ] MCP tool calls are denied by default unless allowlisted and scoped.
- [ ] No secret appears in logs, traces, events, memory, or approval payloads.
- [ ] Tenant isolation tests pass for every new repository.
- [ ] Contract tests exist for run, event, tool, approval, and MCP boundaries.
- [ ] Coverage ratchet enforced; architecture and migration checks block PRs.
- [ ] OTel traces connect API -> queue -> worker -> node -> tool/MCP.
- [ ] Canary and rollback rehearsed on staging.
- [ ] Phase 2 P1 items remain closed; remaining P2 items are tracked in the
      roadmap.
