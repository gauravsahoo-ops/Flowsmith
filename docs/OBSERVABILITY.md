# Flowsmith Observability Architecture

**Status:** Phase 3 target architecture, with the currently implemented pieces
called out explicitly  
**Scope:** traces, structured logs, audit events, metrics, SLOs, dashboards,
retention, and runbooks for the API, queue, workers, orchestrator, agent
runtime, tool gateway, MCP integrations, and deployment pipeline  
**Related:** [Phase 3 target architecture, section 11](PHASE_3_TARGET_ARCHITECTURE.md#11-monitoring-and-logging),
[logs and monitoring architecture](LOGS_MONITORING_ARCHITECTURE.md),
[logs and monitoring operations](LOGS_MONITORING_OPERATIONS.md),
[deployment pipeline](DEPLOYMENT_PIPELINE.md),
[security guide](SECURITY_GUIDE.md)

---

## 1. Purpose and current state

Flowsmith already has a useful telemetry foundation, but it is not yet a
complete observability product. This document separates what is implemented
from what Phase 3 must add so operators do not rely on a capability that does
not exist.

### 1.1 Implemented in the current tree

| Capability | Where |
|---|---|
| OpenTelemetry SDK dependency and W3C TraceContext propagation | `backend/app/telemetry/tracer.py` |
| In-memory span exporter and optional OTLP HTTP exporter | `backend/app/telemetry/tracer.py`; configured by `OTEL_EXPORTER_OTLP_ENDPOINT` and `OTEL_EXPORTER_OTLP_HEADERS` |
| Inbound `traceparent` extraction, request span, response `X-Trace-Id` and `traceparent` | `backend/app/telemetry/middleware.py`, wired in `backend/app/main.py` |
| Queue trace context injection and worker extraction | `backend/app/queue/db_queue.py`, `backend/app/queue/redis_queue.py`, `backend/app/execution_runtime.py` |
| Workflow and node spans | `backend/app/execution_runtime.py`, `backend/app/engine/executor.py` |
| Outbound HTTP connector/node trace headers | `backend/app/nodes/http_request.py` |
| Transactional outbox relay and Redis Streams event bus | `backend/app/platform/outbox.py`, `outbox_relay.py`, `redis_event_bus.py`; started from the API lifespan in `main.py` |
| MCP stdio transport for discovery/client calls | `backend/app/tools/mcp/transport_stdio.py` |
| Execution context variables (`current_execution_id`, `current_workspace_id`, `current_node_id`, `current_organization_id`) | Defined in `backend/app/telemetry/context.py`; execution, workspace, and node values are set during execution in `engine/executor.py` |
| Prometheus text endpoint at `GET /api/metrics`, bearer-authenticated | `backend/app/main.py`, `backend/app/metrics.py` |
| Request metrics and a request log record with bounded fields | `MetricsMiddleware` in `backend/app/main.py` |
| Append-only-style audit table and `audit_events_total` counter | `backend/app/models/audit.py`, `backend/app/audit.py`, `backend/app/metrics.py` |
| Grafana dashboard and Prometheus scrape config for the Compose stack | `deploy/grafana/dashboards/flowsmith.json`, `deploy/prometheus.yml` |

The outbox relay claims rows with `SELECT ... FOR UPDATE SKIP LOCKED`, so
multiple API replicas can run it safely. Delivery is at-least-once; consumers
must dedupe by `event_id`. When `OUTBOX_RELAY_ENABLED=true`, `/api/readyz`
includes `checks.outbox_relay` (`ok`, `not_running`, or `disabled`) and returns
503 if the relay task is not running. The staging compose defaults it on for
both the app and worker services.

### 1.2 Not implemented yet

| Gap | Consequence | Phase 3 action |
|---|---|---|
| JSON log formatter | Logs are text by default; `extra={"fields": ...}` is not serialized by the standard formatter | Add a JSON formatter in `app/platform/observability.py` and configure API, worker, orchestrator, and migration entry points |
| Automatic MCP trace propagation | `tools/mcp/executor.py` accepts `headers` but does not inject `traceparent` itself; the stdio transport has no trace metadata yet | Inject in the Tool Gateway before every MCP call; carry the same context over stdio JSON-RPC |
| Outbox trace persistence and consumer tracing | `EventEnvelope.trace_id` exists, but `OutboxEvent` has no trace column and `to_envelope()` currently sets `trace_id=None`; consumers do not create linked spans | Add trace context to the outbox row, restore it in the relay, and link consumer spans |
| Hash-chained audit | `audit_events` has no `prev_hash`/`event_hash` yet | Add the chain, verification job, and SIEM export |
| Queue, agent, tool, approval, and platform metrics | Only execution/HTTP/webhook/approval/MCP counters exist | Add the metric catalog in section 6 |
| Alert rules and dashboards as code | Thresholds live in prose; one Grafana dashboard is checked in | Add versioned alert rules and the dashboards in section 8 |
| Tail sampling and Collector deployment | The SDK default sampler is used | Deploy an OTel Collector with tail sampling for errors and slow traces |
| Structured log redaction tests at the formatter boundary | Redaction exists at capture points | Add formatter-level tests that fail if a secret-shaped field is emitted |
| Tracer resource version | `init_tracer()` defaults `service.version` to `1.0.0` when it auto-initializes | Pass the product `VERSION` and deployment environment explicitly from the application bootstrap |

---

## 2. Telemetry architecture

```mermaid
flowchart LR
    UI[Browser / API client] -->|traceparent| API[FastAPI API]
    API -->|traceparent in job payload| Q[(Queue: Postgres / Redis)]
    Q --> W[Worker / Orchestrator]
    W --> N[Node runner]
    N --> A[Agent runtime]
    N --> T[Tool Gateway]
    T --> C[Connectors / external HTTP]
    T --> M[MCP server]
    A --> LLM[LLM provider]

    API --> OTEL[OpenTelemetry SDK]
    W --> OTEL
    A --> OTEL
    T --> OTEL
    OTEL --> COL[OTel Collector]
    COL --> TR[Tracing backend]
    COL --> MET[Metrics backend]
    COL --> LOG[Log store]

    API --> AUDIT[(Audit store)]
    W --> AUDIT
    T --> AUDIT
    AUDIT --> SIEM[SIEM / immutable archive]
```

Design rules:

1. **Trace context is a first-class part of every hop.** It travels in headers
   for HTTP, in the job payload for the queue, in the event envelope for the
   outbox, and in JSON-RPC metadata for MCP.
2. **Audit is not a log stream.** Audit records are durable, access-controlled,
   and retained separately from operational logs.
3. **High-cardinality identifiers never become metric labels.** `run_id`,
   `node_id`, `user_id`, `approval_id`, and raw URLs belong in traces, logs, or
   exemplars, not in Prometheus labels.
4. **No secret reaches a span, log line, event payload, or metric label.**
   Credential handles and argument hashes are acceptable; raw credentials and
   unbounded tool output are not.
5. **Every signal has an owner and a retention period.** A signal with no
   dashboard, alert, or investigation use is removed rather than accumulated.

---

## 3. Trace propagation

### 3.1 Wire format

Flowsmith uses W3C Trace Context:

```text
traceparent: 00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01
tracestate:  vendor=value
```

- `traceparent` is a 32-hex-character trace ID and a 16-hex-character parent
  span ID.
- `tracestate` is optional vendor state and must be forwarded unchanged.
- The API also returns `X-Trace-Id` (32 hex characters) for support and
  client-side correlation. It is a convenience header, not a replacement for
  `traceparent`.
- Sampling decisions are made by the SDK and/or the Collector. A downstream
  service must not start a new trace merely because it cannot parse a header;
  it should start a new root span and record the parse failure.

### 3.2 Hop-by-hop contract

| Hop | Carrier | Implementation | Status |
|---|---|---|---|
| Client -> API | Inbound `traceparent`/`tracestate` headers | `OpenTelemetryMiddleware.dispatch` extracts headers and creates an `HTTP <method> <path>` span | Implemented (span name uses the concrete path today; route-template naming is a target) |
| API response -> client | `X-Trace-Id` and `traceparent` response headers | `OpenTelemetryMiddleware.dispatch` | Implemented |
| API -> queue | `traceparent`/`tracestate` fields injected into the job payload by `inject_trace_context(payload)` | `db_queue.py`, `redis_queue.py` | Implemented |
| Queue -> worker | `extract_trace_context(job.payload)` as the parent context | `execution_runtime.py` | Implemented |
| Worker -> workflow | `workflow.execute <name>` span with parent context | `execution_runtime.py` | Implemented |
| Workflow -> node | `node.<type>` span, `current_node_id` context variable | `engine/executor.py` | Implemented |
| Node -> connector / HTTP | `inject_trace_context(outbound_headers)` | `nodes/http_request.py` | Implemented |
| Node -> Tool Gateway | `ToolInvocation.traceparent` or equivalent context field | Tool Gateway contract | **Target** |
| Tool Gateway -> MCP HTTP/SSE | `traceparent`/`tracestate` HTTP headers | `tools/mcp/executor.py` currently forwards caller-provided headers only | **Target** |
| Tool Gateway -> MCP stdio | JSON-RPC `params._meta.traceparent` and `tracestate` | `tools/mcp/transport_stdio.py` exists, but it does not carry trace metadata yet | **Target** |
| Worker -> outbox | `EventEnvelope.trace_id` and `correlation_id` | `app/platform/events.py`, `app/models/outbox_event.py`, `app/platform/outbox_relay.py` | Envelope and relay implemented; `OutboxEvent` does not persist `trace_id` yet |
| Outbox relay -> consumer | Producer span link plus extracted context from the event | `app/platform/redis_event_bus.py` and downstream consumers | Publish implemented; consumer span links are **target** |
| API -> WebSocket/SSE | Connection span; each published event carries `run_id` and `trace_id` | WebSocket/SSE publisher | Partial; add trace metadata to frames |
| Flowsmith as MCP server | Inbound `traceparent` extracted before tool execution | `api/mcp.py` | **Target** |
| Approval notification -> approver | `trace_id`/`run_id` in the notification record; no secrets in links | `api/notifications.py` | Partial; trace ID is present in the event payload |

### 3.3 Span naming and required attributes

Span names must be bounded. Use the route template, workflow name, node type,
or tool name, never a raw URL with IDs or query strings.

| Span | Name pattern | Required attributes |
|---|---|---|
| HTTP request | `HTTP <METHOD> <route-template>` | `http.method`, `http.route`, `http.status_code`, `http.duration_ms`, `service.name` (the current middleware sets `http.method`, `http.url`, `http.target`, `http.client_ip`, `http.status_code`, and `http.duration_ms`, but not `http.route`) |
| Workflow run | `workflow.execute <workflow-name>` | `workflow.id`, `run.id`, `trigger`, `tenant.id`, `workspace.id` |
| Node | `node.<node-type>` | `node.id`, `node.type`, `node.name`, `run.id` |
| Agent iteration | `agent.iteration` | `agent.id`, `run.id`, `node.id`, `agent.iteration`, `model.provider`, `model.name` |
| Model call | `model.call <provider>` | `model.provider`, `model.name`, `model.latency_ms`, `model.tokens.input`, `model.tokens.output` |
| Tool invocation | `tool.invoke <tool-name>` | `tool.name`, `tool.risk_class`, `tool.idempotency`, `run.id`, `node.id`, `policy.outcome` |
| MCP call | `mcp.call <server>.<tool>` | `mcp.server`, `mcp.tool`, `mcp.transport`, `run.id`, `tool.risk_class` |
| Approval | `approval.request` / `approval.decide` | `approval.id`, `approval.risk_tier`, `run.id`, `policy.outcome` |
| Queue claim | `queue.claim <queue>` | `queue.name`, `queue.priority`, `worker.id` |
| Outbox publish | `outbox.publish <event-type>` | `event.type`, `event.schema_version`, `outbox.attempts` |

Existing spans use `execution.id` for the run. New instrumentation should use
`run.id` and keep `execution.id` as a compatibility alias during the
transition. The current HTTP middleware also uses the concrete request path
(capped at 256 characters) for the span name; it should use the matched route
template so span names stay bounded and groupable.

Attribute rules:

- Use OpenTelemetry semantic conventions for HTTP, database, and messaging
  attributes where they exist.
- IDs are strings; do not cast them to numbers.
- Cap every string attribute (for example 256 characters for names and 1024 for
  URLs) to prevent span bloat.
- Never attach request/response bodies, prompts, tool arguments, credentials,
  cookies, or authorization headers.
- `user.id` is personal data. Prefer a stable pseudonymous `actor.id`; do not
  attach email addresses.
- Add `error.type` and `error.code` on failed spans; do not put a stack trace
  in a span attribute.

### 3.4 Sampling

- **Head sampling:** parent-based, ratio-based at the API ingress. A child span
  inherits the parent decision.
- **Tail sampling:** the OTel Collector keeps 100% of error traces, slow traces
  above the p95 threshold, and traces containing approval, policy denial, or
  security events. Everything else follows the head decision.
- **Per-tenant debugging:** use a temporary, audited sampling override for a
  tenant/workspace; do not globally raise the sampling rate to debug one run.
- **Trace retention:** see section 9. Tail sampling does not bypass the
  retention or redaction rules.

The current `init_tracer()` creates a default SDK provider and optionally adds
an OTLP HTTP exporter. It does not deploy a Collector. Production must provide
the Collector endpoint and sampling configuration; the in-memory exporter is
for tests and local flamegraphs, not a production trace store.

---

## 4. Structured logs

### 4.1 Canonical JSON schema

Every operational log record should be one JSON object per line. The fields
below are the target contract. Fields marked **required** must always be
present; context fields are present when the value is known.

| Field | Type | Required | Example | Notes |
|---|---|:---:|---|---|
| `timestamp` | string | Yes | `2026-11-12T10:00:00.123Z` | UTC, ISO 8601 with milliseconds |
| `level` | string | Yes | `info` | `debug`, `info`, `warning`, `error`, `critical` |
| `service` | string | Yes | `flowsmith-api` | `flowsmith-api`, `flowsmith-worker`, `flowsmith-orchestrator`, `flowsmith-agent`, `flowsmith-tool-gateway`, `flowsmith-mcp`, `flowsmith-migrate` |
| `service_version` | string | Yes | `1.6.0` | Product `VERSION` |
| `environment` | string | Yes | `production` | Deployment environment |
| `event` | string | Yes | `run.completed` | Stable event code, not a free-form sentence |
| `message` | string | Yes | `run completed` | Human-readable, bounded |
| `correlation_id` | string | When available | `corr_...` | Ties a request to a run and its events |
| `trace_id` | string | When available | `4bf92f...` | 32 hex characters |
| `span_id` | string | When available | `00f067...` | 16 hex characters |
| `tenant_id` | string | When available | `org_...` | Never a metric label by default |
| `workspace_id` | string | When available | `ws_...` | Never a metric label by default |
| `run_id` | string | When available | `exec_...` | Execution/run identifier |
| `node_id` | string | When available | `agent_1` | Node identifier |
| `agent_id` | string | When available | `agent_...` | Agent profile/session identifier |
| `tool_name` | string | When available | `mcp.github.create_issue` | Namespaced tool name |
| `mcp_server` | string | When available | `github` | MCP server name |
| `approval_id` | string | When available | `apr_...` | Durable approval identifier |
| `idempotency_key` | string | When available | `exec_1:node_2:attempt_1` | Effect key; never a secret |
| `duration_ms` | number | When available | `42.7` | Milliseconds, not seconds |
| `http_method` | string | When available | `POST` | |
| `http_path` | string | When available | `/api/workflows` | Route template, no query string |
| `http_status` | integer | When available | `201` | |
| `error_code` | string | On error | `AUTHENTICATION` | Normalized taxonomy |
| `error_class` | string | On error | `CredentialExpired` | Exception class, not a stack trace |
| `error_message` | string | On error | `credential expired` | Redacted and bounded |
| `schema_version` | integer | When emitting a domain event | `1` | Event schema version |

### 4.2 Example operational log

```json
{
  "timestamp": "2026-11-12T10:00:00.123Z",
  "level": "info",
  "service": "flowsmith-worker",
  "service_version": "1.6.0",
  "environment": "production",
  "event": "tool.completed",
  "message": "tool invocation completed",
  "correlation_id": "corr_01J8Z5",
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
  "span_id": "00f067aa0ba902b7",
  "tenant_id": "org_01",
  "workspace_id": "ws_02",
  "run_id": "exec_01J8Z5",
  "node_id": "agent_1",
  "tool_name": "mcp.github.create_issue",
  "mcp_server": "github",
  "duration_ms": 184.2,
  "error_code": null
}
```

### 4.3 Logging rules

1. **One line per record.** Stack traces go in an `exception` field with
   newlines escaped, not as multi-line text that breaks ingestion.
2. **Log metadata, not payloads.** Request/response bodies belong in
   `api_request_logs` after redaction and truncation; operational logs carry
   status, duration, IDs, and counts.
3. **Redact at the boundary.** Use the existing redaction helpers in
   `backend/app/engine/redact.py` (`redact_headers`, `redact_url`,
   `redact_payload`) before any payload is persisted or logged. The JSON
   formatter must also reject known secret-shaped keys as a defence in depth.
4. **Bound every value.** Truncate strings, cap exception messages, and never
   emit an unbounded list or dictionary.
5. **Do not log credentials, tokens, cookies, passwords, private keys, MFA
   codes, or full prompts.** Log a credential ID/handle and a hash instead.
6. **Use stable event codes.** `event` is for queries and alerts; `message` is
   for humans.
7. **Use UTC.** Convert naive timestamps at the boundary; never log local time
   without an offset.
8. **Correlate.** Every worker and tool log line should include `run_id` and,
   when available, `trace_id` and `correlation_id`.
9. **Log levels mean something.** `error` is an actionable failure; expected
   user validation errors are `info`/`warning`, not `error`.

### 4.4 Current state and migration path

The current `MetricsMiddleware` prepares a request record with
`extra={"fields": {"method", "path", "status", "duration_ms"}}`, but the
application uses the standard text formatter, so those fields are not emitted
as JSON by default. The worker and migration entry points call
`logging.basicConfig` with text formats. Phase 3 should:

1. Add `app/platform/observability.py` with a JSON formatter and a
   context-aware filter that injects `trace_id`, `span_id`, `service`,
   `service_version`, and `environment`.
2. Configure the API, worker, orchestrator, agent, tool gateway, and migration
   entry points through that module instead of ad-hoc `basicConfig` calls.
3. Add a test that a log record containing a token-shaped field is redacted and
   that the output is valid JSON.
4. Keep `event` codes stable and document new codes in this file.

---

## 5. Audit versus operational logs

Audit and operational logs answer different questions and must not share a
retention or access model.

| Dimension | Operational logs | Audit events |
|---|---|---|
| Question | Why is the system slow or failing? | Who did what, to which resource, when, and with what outcome? |
| Primary store | Log store (Loki/ELK/Cloud Logging) | `audit_events` table, then immutable archive/SIEM |
| Mutability | Append-only by policy, but operational retention applies | Append-only; tamper-evident hash chain is the target |
| Access | Engineering and SRE | Security, compliance, and auditors; least privilege |
| Retention | Short (for example 30-90 days) | Long (for example 1-7 years, policy-dependent) |
| Content | Request metadata, errors, queue and worker events | Actor, action, target, decision, reason code, before/after hashes |
| Correlation | `trace_id`, `correlation_id`, `run_id` | Same, plus `event_id` and chain hashes |
| Failure mode | Loss is tolerated within the retention window | Loss or tampering is a security incident |

### 5.1 Current audit implementation

`AuditEvent` currently stores:

- `id` (integer primary key),
- `user_id` (nullable foreign key to `users`),
- `action` (for example `workflow.activate`, `execution.export`),
- `target_type` and `target_id`,
- `detail` (JSON before/after or context),
- `created_at`.

`app/audit.py` writes audit rows and increments `audit_events_total`. The
Phase 3 event catalog reserves `audit.event`, and durable approvals already
write audit records for decisions.

### 5.2 Target audit record

```json
{
  "event_id": "evt_01J8Z5",
  "occurred_at": "2026-11-12T10:00:00Z",
  "action": "approval.decided",
  "actor": {"type": "user", "id": "usr_01"},
  "tenant_id": "org_01",
  "workspace_id": "ws_02",
  "target": {"type": "approval", "id": "apr_01"},
  "outcome": "approved",
  "reason_code": "policy_tier_3",
  "evidence_hash": "sha256:...",
  "before_hash": "sha256:...",
  "after_hash": "sha256:...",
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
  "prev_hash": "sha256:...",
  "event_hash": "sha256:..."
}
```

The hash chain is computed over the canonical record excluding `event_hash`,
with `prev_hash` linking to the previous record for the same tenant/stream.
A verification job checks the chain and exports any break as a security
alert. The current table does not yet have `prev_hash` or `event_hash`; do not
describe it as tamper-evident until it does.

### 5.3 Events that must be audited

- Authentication success/failure, MFA/WebAuthn enrollment and use, session
  revocation, SSO/SAML/LDAP/SCIM changes.
- Role, permission, workspace membership, and organization changes.
- Credential create, read, rotate, revoke, and delete; secret access.
- Workflow create, update, publish, promote, rollback, and delete.
- Execution start, cancel, retry, replay, and export.
- Tool invocation with redacted arguments hash and result hash; policy denial.
- Approval requested, decided, expired, escalated, and cancelled.
- MCP server create/update/enable/disable/allowlist change and discovery schema
  change.
- Configuration changes, feature-flag changes, break-glass actions, and
  deployment approvals.

Operational logs may contain a subset of this context for debugging, but the
audit record is the authoritative evidence. Never use a log search as the only
record of a security-relevant action.

---

## 6. Metrics catalog

### 6.1 Existing metrics

These names are the current compatibility surface. They are rendered by the
hand-rolled registry in `backend/app/metrics.py` at `GET /api/metrics`:

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `http_requests_total` | Counter | `method`, `path`, `status` | HTTP requests handled; `path` is the route template when available |
| `http_request_duration_seconds` | Histogram | `method`, `path` | HTTP request duration |
| `executions_started_total` | Counter | `trigger` | Executions queued |
| `executions_finished_total` | Counter | `status`, `trigger` | Executions reaching a terminal status |
| `executions_running` | Gauge | - | Executions currently running |
| `execution_duration_seconds` | Histogram | - | Execution wall time |
| `webhook_deliveries_total` | Counter | `status` | Webhook delivery outcomes |
| `ratelimit_rejected_total` | Counter | `scope` | Rate-limited requests |
| `audit_events_total` | Counter | - | Audit events recorded |
| `approval_requests_total` | Counter | `risk_tier` | Durable approval requests created |
| `approval_decisions_total` | Counter | `status` | Durable approval decisions |
| `mcp_tool_calls_total` | Counter | `status` | MCP tool invocations by outcome (`success`, `denied`, `approval_required`, `error`) |
| `workflows_total` | Gauge | - | Workflow count resolved at scrape time |
| `process_uptime_seconds` | Gauge | - | Process uptime |

Histogram buckets are `0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60,
+Inf` seconds. Add domain-specific buckets rather than changing these globally.

Some older monitoring documents use `flowsmith_*` metric names that the current
registry does not emit. For the current tree, the table above is authoritative;
the `flowsmith_*` series in section 6.2 are targets, not existing metrics.

`/api/metrics` is authenticated with a bearer token (`get_metrics_user`). The
bundled `deploy/prometheus.yml` reads a static service token from the Compose
secret `METRICS_TOKEN` at `/run/secrets/metrics_token`. Set `METRICS_TOKEN` to a
random value of at least 32 characters before enabling the monitoring profile;
the token grants access to `/api/metrics` only and cannot be used against the
rest of the API. If the variable is unset, the scraper receives `401` and the
`FlowsmithMetricsDown` alert fires.

### 6.2 Target metrics

New metrics use the `flowsmith_` prefix and are added alongside the existing
names. Do not rename the existing series in place; dashboards and alerts may
still depend on them.

| Domain | Metric | Type | Labels | Status |
|---|---|---|---|---|
| Runs | `flowsmith_runs_total` | Counter | `status`, `trigger` | Target (existing `executions_finished_total` remains) |
| Runs | `flowsmith_run_duration_seconds` | Histogram | `status`, `workflow_class` | Target |
| Runs | `flowsmith_run_queue_wait_seconds` | Histogram | `priority` | Target |
| Runs | `flowsmith_runs_active` | Gauge | `status` | Target |
| Queue | `flowsmith_queue_depth` | Gauge | `queue`, `priority` | Target |
| Queue | `flowsmith_queue_oldest_age_seconds` | Gauge | `queue` | Target |
| Queue | `flowsmith_queue_claim_latency_seconds` | Histogram | `queue` | Target |
| Queue | `flowsmith_queue_lease_expired_total` | Counter | `queue` | Target |
| Queue | `flowsmith_queue_dead_letter_total` | Counter | `queue`, `reason` | Target |
| Nodes | `flowsmith_node_duration_seconds` | Histogram | `node_type`, `status` | Target |
| Nodes | `flowsmith_node_retries_total` | Counter | `node_type`, `reason` | Target |
| Nodes | `flowsmith_node_failures_total` | Counter | `node_type`, `error_code` | Target |
| Agents | `flowsmith_agent_iterations_total` | Counter | `status` | Target |
| Agents | `flowsmith_agent_tokens_total` | Counter | `provider`, `model`, `direction` | Target |
| Agents | `flowsmith_agent_cost_usd_total` | Counter | `provider`, `model` | Target |
| Agents | `flowsmith_agent_model_latency_seconds` | Histogram | `provider`, `model` | Target |
| Agents | `flowsmith_agent_loop_detected_total` | Counter | `agent_profile` | Target |
| Tools/MCP | `flowsmith_tool_invocations_total` | Counter | `tool`, `status` | Target |
| Tools/MCP | `flowsmith_tool_duration_seconds` | Histogram | `tool` | Target |
| Tools/MCP | `flowsmith_tool_output_bytes` | Histogram | `tool` | Target |
| Tools/MCP | `flowsmith_mcp_calls_total` | Counter | `server`, `tool`, `status` | Target (existing `mcp_tool_calls_total` remains) |
| Tools/MCP | `flowsmith_mcp_timeouts_total` | Counter | `server` | Target |
| Approvals | `flowsmith_approvals_requested_total` | Counter | `risk_tier` | Target (existing counter remains) |
| Approvals | `flowsmith_approvals_pending` | Gauge | `risk_tier` | Target |
| Approvals | `flowsmith_approval_age_seconds` | Gauge | `risk_tier` | Target |
| Approvals | `flowsmith_approval_decision_latency_seconds` | Histogram | `risk_tier` | Target |
| Approvals | `flowsmith_approvals_expired_total` | Counter | `risk_tier` | Target |
| Approvals | `flowsmith_approvals_escalated_total` | Counter | `risk_tier` | Target |
| Connectors | `flowsmith_connector_requests_total` | Counter | `connector`, `operation`, `status` | Target |
| Connectors | `flowsmith_connector_duration_seconds` | Histogram | `connector`, `operation` | Target |
| Connectors | `flowsmith_connector_auth_failures_total` | Counter | `connector` | Target |
| Connectors | `flowsmith_connector_rate_limited_total` | Counter | `connector` | Target |
| Platform | `flowsmith_db_pool_in_use` | Gauge | `pool` | Target |
| Platform | `flowsmith_db_pool_size` | Gauge | `pool` | Target |
| Platform | `flowsmith_db_statement_timeout_total` | Counter | `service` | Target |
| Platform | `flowsmith_redis_lag_seconds` | Gauge | `stream` | Target |
| Platform | `flowsmith_worker_heartbeat_age_seconds` | Gauge | `worker` | Target |
| Platform | `flowsmith_outbox_pending` | Gauge | - | Target |
| Platform | `flowsmith_outbox_publish_latency_seconds` | Histogram | `event_type` | Target |
| Build | `flowsmith_build_info` | Gauge | `version`, `revision`, `environment` | Target |

### 6.3 Cardinality and naming rules

- Metric names: `<namespace>_<subject>_<unit>`; counters end in `_total`,
  durations in `_seconds`, sizes in `_bytes`.
- Do not label by `run_id`, `node_id`, `user_id`, `tenant_id`, `workspace_id`,
  `approval_id`, raw URL, prompt, or error message. These explode series
  cardinality and can leak data.
- `path` is the route template (`/api/executions/{execution_id}`), not the
  concrete path.
- `tool` and `connector` labels must come from a bounded registry, not
  user-supplied text.
- If per-tenant breakdowns are required, aggregate at the query layer from
  traces/logs or use a controlled recording rule with a tenant allowlist.
- Add exemplars for trace IDs on latency histograms where the backend supports
  them; do not put the trace ID in a label.

---

## 7. SLOs and alerts

### 7.1 Service level objectives

| SLO | SLI definition | Target | Alert condition | Severity |
|---|---|---:|---|---|
| API availability | Non-5xx responses / all API responses | 99.9% / 30 days | 5xx ratio > 1% for 5m (fast burn) | P2 |
| API availability (critical) | Same | 99.9% / 30 days | 5xx ratio > 5% for 5m | P1 |
| Run success | Successful terminal runs / terminal runs, excluding user validation/cancel | > 99% / 7 days | Burn rate > 14.4x for 1h or < 99% for 30m | P2/P1 |
| Run latency | p95 run duration per workflow class | p95 <= 2x baseline | > 2x baseline for 10m | P2 |
| Queue wait | p95 time from enqueue to claim | < 5s interactive | > 30s for 5m | P2 |
| Approval backlog | Pending approvals per workspace and oldest age | < 10 pending; oldest < 1h | Oldest > 1h or backlog > 10 | P2 |
| Tool error rate | Failed tool calls / all tool calls (policy denials tracked separately) | < 1% | > 5% for 5m | P2 |
| MCP availability | Successful MCP calls / all MCP calls | > 99% | > 5% error for 5m or timeout > 5% | P2 |
| DB pool saturation | In-use connections / pool size | < 80% | > 90% for 5m | P1/P2 |
| Outbox freshness | Oldest unpublished event age | < 30s | > 5m or pending > 1,000 | P2 |
| Worker liveness | Workers with heartbeat age < 60s | 100% of expected workers | Any expected worker > 2m | P1/P2 |

User-caused validation errors and explicit cancellations must not count against
the run-success SLO. Make that exclusion explicit in the query; do not hide
real failures by broadening it.

### 7.2 PromQL examples using the current metrics

```promql
# API 5xx ratio over 5 minutes
sum(rate(http_requests_total{status=~"5.."}[5m]))
/
clamp_min(sum(rate(http_requests_total[5m])), 1)

# Request p95 by route
histogram_quantile(
  0.95,
  sum by (le, path) (rate(http_request_duration_seconds_bucket[5m]))
)

# Execution failure ratio over 15 minutes
sum(rate(executions_finished_total{status=~"failed|timeout"}[15m]))
/
clamp_min(sum(rate(executions_finished_total[15m])), 1)

# Currently running executions
executions_running

# MCP error ratio
sum(rate(mcp_tool_calls_total{status="error"}[5m]))
/
clamp_min(sum(rate(mcp_tool_calls_total[5m])), 1)
```

### 7.3 Target PromQL examples

```promql
# Queue wait p95 by priority (target metric)
histogram_quantile(
  0.95,
  sum by (le, priority) (rate(flowsmith_run_queue_wait_seconds_bucket[5m]))
)

# Oldest pending approval in seconds (target metric)
max(flowsmith_approval_age_seconds)

# Outbox pending events (target metric)
max(flowsmith_outbox_pending)

# Worker heartbeat age (target metric)
max by (worker) (flowsmith_worker_heartbeat_age_seconds)
```

### 7.4 Alert policy

| Severity | Response | Routing | Examples |
|---|---|---|---|
| P1 | Page immediately; incident commander; status update within 15m | PagerDuty/Opsgenie primary + on-call | API 5xx > 5%, DB pool exhausted, worker fleet loss, suspected MCP compromise |
| P2 | Page during business hours or next on-call; acknowledge within 30m | On-call + team channel | SLO fast burn, queue wait > 30s, approval backlog, tool error > 5% |
| P3 | Ticket; fix in normal planning | Issue tracker | Single connector auth failure, non-critical dashboard gap |

Alert requirements:

- Every alert links to a runbook section in this document.
- Alerts include the affected service, environment, and a bounded set of
  labels.
- Use `for:` to suppress transient spikes; do not alert on a single scrape.
- Add inhibition: a P1 API outage inhibits downstream P2 latency and queue
  alerts that are symptoms of the same cause.
- Review alert noise monthly; delete or tune alerts that do not lead to action.

### 7.5 Error budget policy

- API availability budget: 0.1% of 30 days (~43 minutes).
- Run success budget: 1% of 7 days.
- A burn rate above 14.4x for one hour freezes non-essential releases until
  the cause is understood.
- A burn rate above 6x for six hours requires an engineering lead review.
- Security incidents bypass the budget; security fixes and rollbacks are always
  allowed.

---

## 8. Dashboards

### 8.1 Existing dashboard

`deploy/grafana/dashboards/flowsmith.json` contains seven panels:

- Request Rate,
- Request Latency (p50/p95/p99),
- Error Rate (4xx/5xx),
- Workflows Total,
- Rate Limited Requests,
- Queue Depth (queued/claimed),
- Executions Running.

`deploy/prometheus.yml` scrapes `app:8000/api/metrics` every 15 seconds using
the `METRICS_TOKEN` Compose secret. `deploy/alerts.yml` contains the shipped
availability, execution-failure, queue-backlog, stalled-worker, and webhook
delivery alerts.

### 8.2 Target dashboards

| Dashboard | Audience | Panels |
|---|---|---|
| Platform health | SRE/on-call | API 5xx ratio and p95, request rate, DB pool, Redis health, worker heartbeat, queue depth, outbox age, pod restarts |
| Execution | Workflow operators | Runs started/finished by status, success rate, queue wait, run duration p50/p95/p99, top error codes, retries, dead-letter count |
| Agent and tools | AI platform team | Iterations, tool calls, model latency, tokens/cost, loop detections, policy denials, MCP error rate, output size |
| Approvals | Operations/security | Pending by risk tier, oldest age, decision latency, expiry, escalation, approver load |
| Connectors | Integration team | Requests by connector, error rate, auth failures, rate limits, latency, per-provider health |
| Deployment/release | Release manager | `flowsmith_build_info`, rollout progress, error rate before/after, canary comparison, rollback markers |
| Audit/security | Security | Audit event volume by action, denied policy decisions, credential access, MCP config changes, hash-chain verification status |

Dashboard rules:

- Keep dashboards in version control next to the deployment assets; review
  changes like code.
- Use a stable dashboard UID and a `version` field so provisioning is
  repeatable.
- Put the SLO and error budget at the top; put raw counters below.
- Use the same metric definitions as the alerts. A dashboard that disagrees
  with an alert is a bug.
- Add deployment annotations for release tag, image digest, and approver where
  the backend supports annotations.

---

## 9. Retention

Retention is driven by operational need, cost, and compliance. The periods
below are starting points; a regulated deployment may require longer audit and
shorter payload retention.

| Signal | Hot | Warm | Cold/archive | Notes |
|---|---|---|---|---|
| Traces | 7 days | 30 days sampled | 90 days error/slow only | Tail sampling; no secrets in attributes |
| Metrics (raw 15s) | 15 days | - | - | Prometheus/local retention |
| Metrics (1m rollup) | 90 days | 1 year | - | Recording rules |
| Operational logs | 30 days | 90 days | - | JSON, redacted, no payloads |
| Audit events | 1 year online | 7 years archive | SIEM/WORM | Separate from operational logs; hash chain target |
| Execution step telemetry | 14 days full payloads | 60 days metadata | 365 days summary | Aligns with `LOGS_MONITORING_OPERATIONS.md`; payloads pruned first |
| API request logs | 14 days full | 60 days metadata | - | 64 KB truncation and redaction at capture |
| SBOM/provenance | 90 days workflow artifact | 1 year release archive | - | Copy the workflow artifact into the release record for long-term retention |
| Backups | Per DR policy | - | - | Encryption and restore drills apply |

Retention rules:

1. **Do not retain raw tool output or request bodies longer than necessary.**
   Keep a hash and bounded summary for debugging.
2. **Audit retention is policy, not a log rotation setting.** A tenant deletion
   request must not delete legally required audit records without a documented
   legal-hold exception.
3. **Tenant/workspace deletion** must remove operational telemetry scoped to
   that tenant within the published window, while preserving aggregated,
   non-identifying metrics.
4. **Backups are not an observability store.** Trace/metric backends and the
   audit archive have their own restore procedures.
5. **PII and data residency.** Keep telemetry in the approved region; do not
   replicate production traces to an unapproved vendor.

---

## 10. Runbooks

Each runbook is intentionally short: first symptoms, first five minutes,
diagnosis, mitigation, and verification. Link the relevant dashboard and alert
when the dashboards exist.

### 10.1 API availability burn (5xx)

**Symptoms:** `http_requests_total{status=~"5.."}` ratio above 1% for 5m or
above 5% for 5m; users report errors.

**First five minutes:**

1. Confirm the alert is not a single route: break down by `path` and `status`.
2. Check `/api/health` and `/api/readyz` on every replica.
3. Check recent deployments and migrations; if a release started the burn,
   follow [DEPLOYMENT_PIPELINE.md](DEPLOYMENT_PIPELINE.md#9-rollback).
4. Check PostgreSQL and Redis connectivity from the application logs and
   `/api/readyz`.
5. If the failure is isolated to one connector, disable that connector or the
   affected workflow rather than taking down the platform.

**Mitigation:** roll back the release, fail over the dependency, or disable the
feature flag. Do not restart all pods blindly; preserve one instance for
diagnosis.

**Verification:** 5xx ratio below 1% for 10m, `/api/readyz` green, error budget
burn stopped.

### 10.2 Run success rate drop

**Symptoms:** `executions_finished_total{status="failed"}` rises; run success
SLO burn alert.

**Diagnosis:**

- Group failures by `trigger`, workflow, node type, and `error_type`.
- Inspect a failed execution's steps and API request logs.
- Compare the failure start time with deployments, vendor incidents, and
  credential rotations.
- Check whether failures are user validation errors; exclude them from the SLO
  only if the classification is correct.

**Mitigation:** fix the connector/credential, roll back the release, or disable
the affected workflow/feature. Re-drive failed runs only after the cause is
fixed, using idempotency keys.

**Verification:** success rate above 99% for 30m; retry/dead-letter queues are
draining.

### 10.3 Queue backlog and worker loss

**Symptoms:** `flowsmith_queue_depth` rising, queue wait p95 > 30s,
`flowsmith_worker_heartbeat_age_seconds` above 60s, or stale workers.

**First five minutes:**

1. Check worker deployment replicas and pod restarts.
2. Check Redis/Postgres queue health and the heartbeat sweep
   (`worker_stale_sweep_s`, default 30s).
3. Check whether a poison job is retrying in a loop; inspect the dead-letter
   queue.
4. Scale workers if the queue is healthy and the backlog is load-driven.
5. If a bad release caused a worker crash loop, roll back the worker
   deployment.

**Verification:** queue depth decreasing, oldest age below target, worker
heartbeats current, no poison job replay storm.

### 10.4 Database saturation

**Symptoms:** `flowsmith_db_pool_in_use` > 90%, statement timeouts, API
latency, `/api/readyz` postgres errors.

**Diagnosis:**

```sql
SELECT state, count(*) FROM pg_stat_activity GROUP BY state;
SELECT pid, now() - query_start AS age, left(query, 120)
FROM pg_stat_activity
WHERE state <> 'idle'
ORDER BY age DESC
LIMIT 20;
```

Check for long-running migrations, backfills, or a missing index. Check the
pool size and the number of app/worker replicas.

**Mitigation:** stop the offending job, scale the database, add the missing
index concurrently, or reduce worker concurrency. Do not kill the migration
Job without checking whether it holds a lock; follow the migration failure
procedure.

**Verification:** pool below 80%, no statement timeouts for 15m, p95 latency
back to baseline.

### 10.5 Approval backlog or deadlock

**Symptoms:** pending approvals > 10 per workspace, oldest age > 1h, runs stuck
in `waiting_approval`.

**Diagnosis:**

- Query pending approvals by risk tier and age.
- Check whether the approver group is empty, the notification failed, or the
  decision nonce expired.
- Check separation-of-duties rules: the requester may not be the sole approver.
- Check expiry/escalation configuration.

**Mitigation:** escalate to the backup approver, fix the notification channel,
or expire the request according to policy. Do not bypass approval for a
high-risk action; use the documented break-glass process with audit.

**Verification:** backlog below 10, oldest below 1h, affected runs resumed or
failed with an audited reason.

### 10.6 Tool or MCP failure

**Symptoms:** `mcp_tool_calls_total{status="error"}` or tool error rate > 5%,
timeouts, output-size errors.

**Diagnosis:**

- Identify the MCP server and tool; check endpoint health, TLS, auth, and rate
  limits.
- Check the discovered tool schema hash against the cached schema. A schema
  change requires review.
- Check output size against the 256,000-byte cap.
- Check whether the policy denied the call (that is not a transport error).

**Mitigation:** disable the MCP server or the specific tool, refresh the
credential, restore the approved schema, or roll back the connector. If
compromise is suspected, follow 10.7.

**Verification:** error rate < 1% for 15m, schema hash matches the approved
version, no policy denials for allowed tools.

### 10.7 Suspected MCP compromise

**Symptoms:** unexpected tool calls, new tools appearing without review,
data exfiltration indicators, policy denials followed by attempts, anomalous
outbound traffic.

**Immediate actions:**

1. Disable the MCP server and revoke its credential.
2. Cancel runs using the server; quarantine the agent profile if applicable.
3. Preserve audit records, traces, tool argument hashes, and network logs.
4. Rotate any credential the server could reach.
5. Escalate to security incident response; do not delete evidence.

**Verification:** server disabled, credential revoked, no further calls,
audit chain intact, incident record opened.

### 10.8 Credential or identity provider outage

**Symptoms:** auth failures, `waiting_auth` runs, connector 401/403 spikes,
SSO/LDAP errors.

**Mitigation:** restore the identity provider or credential, use the documented
fallback auth path if policy allows, and pause workflows that depend on the
credential. Never log the secret while debugging.

**Verification:** auth success rate restored, waiting runs resume, no credential
material in logs or traces.

### 10.9 Observability pipeline outage

**Symptoms:** no new traces/metrics/logs; dashboards stale; the Collector is
down.

**First five minutes:**

1. Check `/api/metrics` directly with a service token; metrics are still
   produced even if the Collector is down.
2. Check application logs locally and the Collector/backend health.
3. Check disk, memory, and network on the Collector.
4. If the Collector is down, restore it; the SDK buffers are finite and old
   spans may be dropped.

**Mitigation:** restart the Collector, scale it, or temporarily reduce sampling
to protect the backend. Do not disable audit logging.

**Verification:** traces, metrics, and logs resume; no gap in audit records;
dashboards recover.

### 10.10 Deployment regression

**Symptoms:** error rate, latency, queue wait, or run success changes sharply
after a release; `flowsmith_build_info` shows a new revision.

**Action:** follow the rollback section in
[DEPLOYMENT_PIPELINE.md](DEPLOYMENT_PIPELINE.md#9-rollback). Compare the
canary/stable windows, preserve the failed digest, and open an incident record.

---

## 11. Instrumentation standards

Use this checklist for every new endpoint, node, tool, worker, or integration.

### 11.1 Trace

- [ ] Extract inbound context; do not start a new trace if a valid parent
      exists.
- [ ] Start a span with a bounded name and the required attributes.
- [ ] Inject context into every outbound HTTP, queue, event, and MCP hop.
- [ ] Record `error.type`/`error.code` and set span status on failure.
- [ ] Do not attach payloads, prompts, secrets, or unbounded strings.
- [ ] Add a test that asserts `traceparent` propagation across the hop.

### 11.2 Logs

- [ ] Use the structured logger, not `print` or ad-hoc `basicConfig`.
- [ ] Include `event`, `service`, `environment`, and correlation IDs.
- [ ] Redact headers, URLs, payloads, and exception messages.
- [ ] Bound string lengths and list sizes.
- [ ] Add a test that the record is valid JSON and contains no secret-shaped
      field.

### 11.3 Metrics

- [ ] Use a bounded label set from a registry or enum.
- [ ] Add `_total` for counters and `_seconds` for durations.
- [ ] Do not label by run, node, user, tenant, workspace, approval, or raw URL.
- [ ] Choose buckets for the expected latency range.
- [ ] Add the metric to a dashboard and an alert (or document why not).

### 11.4 Audit

- [ ] If the action changes security state, writes a credential, invokes a
      side effect, or decides an approval, write an audit event.
- [ ] Include actor, action, target, outcome, reason code, and evidence hash.
- [ ] Correlate with `trace_id`, `run_id`, and `approval_id`.
- [ ] Never rely on an operational log as the only evidence.

### 11.5 Definition of done

A feature is observable when an operator can answer, without reading code:

1. Is it up? (health/readiness, availability SLO)
2. Is it fast enough? (latency histogram, queue wait)
3. Is it succeeding? (success/error counters, error taxonomy)
4. Who or what caused the failure? (trace, correlation ID, audit)
5. What do I do next? (runbook, dashboard, alert)

---

## 12. References

- [Phase 3 target architecture, section 11](PHASE_3_TARGET_ARCHITECTURE.md#11-monitoring-and-logging)
- [Logs and monitoring architecture](LOGS_MONITORING_ARCHITECTURE.md)
- [Logs and monitoring operations](LOGS_MONITORING_OPERATIONS.md)
- [Logs and monitoring security](LOGS_MONITORING_SECURITY.md)
- [Logs and monitoring API](LOGS_MONITORING_API.md)
- [Deployment pipeline](DEPLOYMENT_PIPELINE.md)
- [Deployment guide](DEPLOYMENT.md)
- [Security guide](SECURITY_GUIDE.md)
- [OpenTelemetry tracer](../backend/app/telemetry/tracer.py)
- [OpenTelemetry middleware](../backend/app/telemetry/middleware.py)
- [Metrics registry](../backend/app/metrics.py)
- [Audit model](../backend/app/models/audit.py)
- [Outbox relay](../backend/app/platform/outbox_relay.py)
- [Redis event bus](../backend/app/platform/redis_event_bus.py)
- [MCP stdio transport](../backend/app/tools/mcp/transport_stdio.py)
- [Prometheus scrape config](../deploy/prometheus.yml)
- [Grafana dashboard](../deploy/grafana/dashboards/flowsmith.json)
- [ADR-003: Transactional outbox](adr/ADR-003-transactional-outbox.md)
- [ADR-005: Durable approvals](adr/ADR-005-durable-approvals.md)
- [ADR-006: Untrusted MCP](adr/ADR-006-untrusted-mcp.md)
