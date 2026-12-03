# Flowsmith - Phase 1 Technical Overview

**Repository:** `C:\Flowsmith`  
**Reviewed commit:** `f697767` (`feat: hubspot dynamic discovery, enhanced node configuration panel, logs record rows, and search utilities`)  
**Product version:** `1.6.0` (`VERSION`, Docker label, Helm `appVersion`, `/api/health`)  
**Review date:** 2026-11-12  
**Scope:** Existing application understanding only. This is not a line-by-line audit or a production certification.

---

## 1. Executive Summary

Flowsmith is a self-hosted, source-available Integration Platform as a Service (iPaaS) and workflow orchestration platform. It combines:

- a React single-page visual workflow editor;
- a FastAPI/PostgreSQL execution platform;
- a native connector and provider layer;
- a DAG execution engine with branching, merging, retries, cancellations, approvals, sub-workflows, and per-record tracing;
- an AI assistant/workflow-generation subsystem with credential-based LLM providers, RAG, memory, and MCP;
- enterprise identity features (JWT, MFA, WebAuthn, SAML, OIDC/SSO, LDAP, SCIM, API keys);
- multi-tenant organization/workspace access control;
- Docker Compose and Kubernetes/Helm deployment paths.

The architecture is a modular monolith at the API layer with separate worker processes, two queue backends (PostgreSQL table or Redis), and a shared PostgreSQL database. There is no separate repository layer; FastAPI route modules and service/engine modules use SQLAlchemy sessions directly.

---

## 2. Version and Framework Matrix

| Layer | Technology | Declared / Installed |
|---|---|---|
| Product | Flowsmith | 1.6.0 |
| Backend language | Python | 3.12.10 local; `python:3.12-slim` in Docker |
| API framework | FastAPI | requirements `>=0.111`; installed `0.141.1` |
| ASGI server | Uvicorn | requirements `>=0.30`; installed `0.52.4` |
| ORM | SQLAlchemy | requirements `>=2.0`; installed `2.0.52` |
| Validation/settings | Pydantic / pydantic-settings | Pydantic `2.13.4` |
| Migrations | Alembic | `1.20.0`; 36 migration files; head `e9f0a1b2c3d4` |
| PostgreSQL driver | psycopg | `3.3.6` |
| Queue/cache | Redis | client `8.1.0`; Redis 7 Alpine in Compose |
| Primary database | PostgreSQL 16 + pgvector | `pgvector/pgvector:pg16` |
| Frontend | React | `19.2.8` |
| Build tool | Vite | `8.2.0` |
| Canvas | `@xyflow/react` | `12.11.2` |
| Client state | Zustand | `5.0.14` |
| Routing | React Router DOM | `7.18.2` |
| Code editor | Monaco Editor | `0.56.0` |
| Frontend tests | Vitest / Playwright | `4.1.11` / `1.62.1` |
| Backend tests | pytest / pytest-asyncio / pytest-xdist | `>=8` / `>=0.23` / `>=3.5` |
| Lint/type tools | Ruff, Pyright (CI), Pyrefly installed locally | Ruff clean on changed app modules; Pyrefly 1.4.1 installed |

Notes:

- `frontend/package.json` and `package-lock.json` are now synced to `1.6.0`; the version consistency script and CI gate prevent future drift.
- `CHANGELOG.md` now has `[Unreleased]` and `[1.6.0] - 2026-10-13` entries.

---

## 3. Repository and Folder Structure

```
C:\Flowsmith
  backend/
    app/
      api/            40 FastAPI router modules (290 route decorators)
      ai/             30 modules: assistant, compiler, IR, memory, RAG, tools, MCP, validation
      connectors/    229 modules: definitions, connectors, registry, diagnostics, packs
      providers/      65 modules: vendor HTTP clients (HubSpot, Salesforce, Jira, SQL, etc.)
      engine/          9 modules: graph, executor, expressions, errors, redaction
      models/         33 modules -> 51 database tables
      nodes/          76 modules: native node implementations and registry
      services/       31 modules: recovery, notifications, telemetry, webhooks, LDAP, packs
      security/       11 modules: JWT, sessions, SSRF, Redis, TOTP, WebAuthn, HTTP safety
      queue/           4 modules: queue abstraction, DB queue, Redis queue, worker
      integrations/   18 modules: catalog, discovery, certification, generated connectors
      parameters/      2 modules: schema-driven parameter model/builder
      telemetry/       5 modules: tracing, flamegraph, context, middleware
      templates/       3 modules: built-in template library + generated templates
      schemas/         2 modules: workflow and node schemas
      objectstore/     3 modules: local/S3-compatible object-store abstraction
      rag/             1 module
      vectorstores/    2 modules
      middleware/      1 module: rate limiting
      triggers/        2 modules: trigger registry and path rules
  frontend/
    src/
      pages/          26 page components
      components/    148 components
      stores/          7 Zustand stores
      utils/          32 utility modules
      styles/         15 stylesheets
      layout/          2 shell components
      api.js         636-line API client
  docs/              119 Markdown documents
  scripts/            44 maintenance/acceptance/benchmark scripts
  deploy/             Helm chart, Prometheus, Grafana provisioning
  .github/            3 CI workflows
  docker-compose.yml, docker-compose.staging.yml, Dockerfile, Jenkinsfile
```

Approximate code counts from the working tree:

- 629 Python files under `backend/app`.
- 330 backend test files.
- 56 frontend unit test files.
- 20 Playwright E2E specs.
- 51 SQLAlchemy tables.
- 36 Alembic migration files.

---

## 4. Runtime Architecture

```
Browser SPA (React 19 + Vite)
  |  HTTPS / WebSocket
  v
FastAPI app (Uvicorn)
  - JWT/session auth
  - rate limiting / CSRF / security headers
  - REST API + webhooks + public forms/chat + WS stream
  - embedded consumer (configurable)
  - scheduler / polling / health monitors (runner loop)
        |
        +--> PostgreSQL 16 + pgvector
        |      workflows, versions, executions, traces, credentials,
        |      jobs, audit, data tables, RAG, identity, billing
        |
        +--> Redis 7 (optional queue/cache/rate limits)
        |
        +--> External APIs (connectors/providers)
        |
        +--> Object store (local filesystem or S3-compatible MinIO)
```

Queue modes:

- `QUEUE_BACKEND=db` (default): PostgreSQL `jobs` table, transactional claiming.
- `QUEUE_BACKEND=redis`: Redis lists/zsets/hashes with atomic `LMOVE` claiming, processing set, retry schedule, stale sweep.
- `QUEUE_EMBEDDED_CONSUMER=true` runs a consumer inside the API process; `false` relies on the separate worker service.
- Compose runs the API and a dedicated `worker` container. Staging sets `QUEUE_BACKEND=redis` and disables the embedded consumer.

---

## 5. Backend Architecture

### 5.1 Controllers / API layer

The "controllers" are FastAPI routers in `backend/app/api`. There are 40 router modules and 290 route decorators. Main groups:

| Area | Modules / endpoints |
|---|---|
| Authentication and identity | `auth` (register/login/logout, MFA, WebAuthn, sessions, `/me`, WS ticket), `saml`, `sso`, `scim`, `scim_groups`, `users`, `oauth` |
| Tenancy and access | `organizations`, `workspaces`, `access` helpers |
| Workflows | `workflows` (CRUD, import/export, duplicate, shares, versions, rollback, activation history, auth state), `workflow_tests`, `workflow_api` |
| Executions | `executions` (run, run-node, run-to-node, list, detail, trace, steps, timeline, flamegraph, node output, retry, cancel, resume, export, universal search) |
| Connectors and credentials | `connectors`, `connector_packs`, `credentials`, `salesforce_discovery`, `hubspot_discovery`, `provider_webhooks`, `integrations` |
| Triggers and inbound | `webhooks`, `salesforce_events`, `ws` |
| Data and storage | `data_tables`, `files`, `rag` |
| AI | `ai` (chat, generate, explain, memory, entities, notes, tools, MCP), `llm` |
| Platform | `environments`, `billing`, `monitoring`, `audit`, `notifications`, `branding`, `admin`, `code`, `mcp`, `nodes` |

The routers are mounted in `backend/app/main.py`. There is also a compatibility API router for public workflow execution.

### 5.2 Services

`backend/app/services` contains cross-cutting and domain services rather than a strict service-per-router layer. Examples:

- credential/authentication recovery: `credential_recovery_service`, `auth_error_classifier`, `recovery_state_machine`, `recovery_notifications`;
- identity: `ldap_auth`, `ldap_sync`, `ldap_org_access`, `ldap_workspace_access`, `user_provisioning`, `webauthn`;
- triggers and inbound: `polling_triggers`, `provider_webhooks`, `provider_webhook_reaper`;
- platform reliability: `connection_health_monitor`, `connector_pack_reconciler`, `connector_pack_registry`, `connector_pack_runtime`, `connector_pack_signing`;
- data and telemetry: `telemetry_service`, `csv_service`, `file_access`, `error_monitoring`, `error_classification`, `email_notifications`.

The execution engine, connector registry, AI subsystem, and queue are separate top-level packages, not `services` modules.

### 5.3 Models and repositories

There is **no repository abstraction layer**. The application uses SQLAlchemy 2.0 ORM models plus `Session` objects created through `get_db()` / `get_session()`. Routers and services query models directly. A safe, vertical-slice migration plan is in [`docs/REPOSITORY_LAYER_PLAN.md`](REPOSITORY_LAYER_PLAN.md); it is not yet implemented.

- 33 model modules, 51 tables.
- Key entities: `User`, `Organization`, `OrganizationMember`, `Workspace`, `WorkspaceMember`, `WorkflowRecord`, `WorkflowVersionRecord`, `WorkflowShare`, `Execution`, `ExecutionStep`, `ApiRequestTelemetry`, `ExecutionRetryHistory`, `Credential`, `CredentialRecoveryJob`, `Job`, `WebhookTrigger`, `ScheduleTrigger`, `PollingTrigger`, `WebhookDelivery`, `DataTable`/`Column`/`Row`, `FileRecord`, `WorkflowTemplate`, `WorkflowTest`, `RagCollection`, `ScimGroup`, `WebAuthnCredential`, `AuditEvent`, `Subscription`.
- JSON/JSONB is used for workflow definitions, execution results, traces, node statuses, payloads, and trigger snapshots.
- Execution search uses a generated `search_text` column and a dedicated migration/index.

### 5.4 Workflow execution engine

`backend/app/engine`:

- `graph.py`: validates the DAG, detects cycles (Kahn), builds adjacency and topological order.
- `executor.py`: asynchronous node scheduler; parallel branches; branch skipping; merge modes (`wait_for_all`, `wait_for_one`, `combine`); per-item execution; retries/backoff; timeouts; cancellation; idempotency cache; sub-workflow depth guard; trace/event emission.
- `expressions.py`: resolves `{{ $json... }}`, `$node`, `$env`, `$now`, and node-name references.
- `errors.py`, `redact.py`, `canonical_contract.py`, `binary_data.py`.

Execution characteristics:

- Node states: pending/running/success/error/skipped/waiting_approval/cancelled.
- Per-record tracing: multi-item inputs produce an individual trace row per record with `item_index`, `item_total`, bounded inputs/outputs, and a `Record i/N` note. A 2,500-row-per-node safety bound and a 5,000-row trace-preview cap prevent unbounded responses.
- Trace payloads are capped, secret-redacted, and preview-sanitized.
- Durable execution records are stored in `executions`; node/call telemetry is stored in `execution_steps` and `api_request_logs`.
- Live events are streamed over WebSocket; polling is the fallback.

### 5.5 Connector and provider layer

Runtime registry (verified via `scripts/connector_status.py`):

- **527 registered connector names**
  - **309 native** (hand-written vendor connectors and native REST/SigV4/OAuth2/protocol batches)
  - **212 native aliases** (compatibility aliases backed by native nodes/connectors/triggers)
  - **0 OpenAPI-generated**
  - **1 catalog-only** (internal test fixture)
  - **5 deprecated** (hidden retired/unsafe/non-applicable compatibility entries)
    - 0 vendor action connectors remain
    - 0 unsupported trigger aliases remain
- **1,847 declared operations**
- **19 connector-declared triggers** (plus the native trigger nodes)
- **305 distinct credential types**
- **188 native node classes**

The README, competitive matrix, and `CONNECTOR_STATUS.md` now use the runtime registry split below. Earlier product narratives used 76/17/435; that count is historical and must not be used for engineering or claims.

Provider modules (`backend/app/providers`) include Salesforce, HubSpot, Dynamics CRM, Jira, GitHub, GitLab, Slack, Stripe, Shopify, Google Sheets/Drive/Calendar/Docs, Gmail, Microsoft Graph, Notion, Airtable, Asana, ClickUp, Monday, Trello, Zendesk, Freshdesk, Intercom, PagerDuty, Twilio, SendGrid, Mailchimp, QuickBooks, Xero, NetSuite, Workday, SAP S/4HANA, ServiceNow, Snowflake, BigQuery, PostgreSQL, MySQL, MongoDB, Redis, FTP, SSH, OpenAI, Anthropic, Gemini, and more.

All outbound HTTP goes through `safe_http_client` / SSRF policy (`app/security/ssrf.py`). Connector operations are declared in versioned `ConnectorDefinitionV1` objects with input/output schemas, retryability, idempotency, credential requirements, and node-type bindings.

### 5.6 Database and storage

- Primary: PostgreSQL 16 + pgvector (`pgvector/pgvector:pg16`).
- ORM driver: psycopg 3.
- 51 tables; 36 Alembic migrations; current head `e9f0a1b2c3d4`.
- SQLite is supported for tests and isolated acceptance scripts, but production configuration rejects SQLite.
- Object storage abstraction: local filesystem (`object_store_local_path`, default `./data/objects`) or S3-compatible storage/MinIO (`OBJECT_STORE_BACKEND`, endpoint/bucket/keys).
- Redis is optional for the DB queue mode; used for rate limiting, Redis queue, Pub/Sub/event fan-out, and shared state when configured.
- File metadata lives in `files`; binary data lives in the object store. File access is authorized against workspace/user ownership and path containment.
- Credentials are encrypted at rest with `CREDENTIALS_ENCRYPTION_KEY` (Fernet); secret fields are redacted from API responses and execution traces.

### 5.7 Authentication and authorization

Authentication:

- JWT (default HS256, configurable expiry; default 24 hours) with `jti` revocation and `tokens_valid_from` user cutoff.
- Password hashing (`hash_password` / `verify_password`).
- Server-side `auth_sessions` with list/renew/revoke/revoke-all and per-user session settings.
- TOTP MFA (`mfa_enabled`, encrypted secret, replay step guard, recovery-code hashes), organization `require_mfa`.
- WebAuthn/passkeys: registration, authentication, conditional UI, credential deletion, attestation/UV configuration.
- SAML 2.0 with JIT provisioning, role/group mapping, metadata caching, clock skew, optional IdP-initiated flow.
- OIDC/SSO (generic OIDC, Google, GitHub) and LDAP (bind/search, group mapping, JIT provisioning, periodic sync).
- SCIM 2.0 users/groups with bearer token protection.
- User API keys (`key_hash`, prefix, expiry, active flag) for programmatic access.
- Password reset tokens.
- WebSocket ticket endpoint (`/api/auth/ws-ticket`) instead of putting the JWT in WS query strings.

Authorization:

- Roles on users/memberships (`role`), plus explicit `permission` on organization/workspace memberships (`view`/`edit`).
- `app/api/access.py`: workspace view/edit checks, workflow permission resolution, accessible/editable ID sets, batch permission lookup.
- Workflow sharing via `workflow_shares` (owner/viewer/editor semantics).
- Organization/workspace scoping is enforced in routers and access helpers; tenant IDs are carried on credentials, executions, data tables, files, versions, etc.
- View-only collaborators get redacted workflow secrets and trace/result data.

Transport/security controls:

- CORS validation (wildcard rejected in production with credentials).
- CSRF middleware for cookie-authenticated browser flows.
- Security headers middleware.
- Request body size limit (50 MB).
- Rate limiting (Redis sliding window; per-user and per-API-key limits).
- SSRF-safe HTTP client with allowlists/ports and private-address blocking.
- Audit events for sensitive operations.

### 5.8 Background jobs and scheduled tasks

- **QueueWorker** (`app/queue/worker.py`): claims jobs, executes `run_job`, emits events, heartbeats, handles retries/dead-letter/stale claims.
- **DB queue** (`DbJobQueue`): `jobs` table, transactional atomic claim, retry backoff (`next_retry_at`), per-execution uniqueness.
- **Redis queue** (`RedisJobQueue`): atomic `LMOVE`, processing set, meta hashes, scheduled retry zset, idempotency set, stale sweep, eviction-policy verification.
- **Embedded consumer**: starts inside the API process when `QUEUE_EMBEDDED_CONSUMER=true`.
- **External worker**: `python -m app.queue.worker` in the Compose `worker` service / Helm worker deployment.
- **Scheduler** (`app/scheduler.py`): scans active `schedule_triggers` every 30 s, cron/seconds schedules, timezone-aware occurrence resolution, no catch-up beyond 5 minutes, one run per workflow, PostgreSQL advisory lock for multi-replica coordination, execution quota checks.
- **Polling triggers** (`app/services/polling_triggers.py`): HTTP polling with dedupe keys and `next_poll_at`.
- **Other runner tasks**: connection health monitor, LDAP sync, connector-pack reconciler, provider webhook reaper, polling daemon.
- **Approvals**: `waiting_approval` executions persist `pause_state`; `/api/executions/{id}/resume` continues from persisted upstream results without re-running completed side effects.
- **Retries and recovery**: exponential backoff with bounded delay, provider `Retry-After` support, credential recovery jobs, auth-error pause (`waiting_auth`), stale job recovery.

---

## 6. Frontend Architecture

- React 19 SPA, Vite 8, React Router 7.
- Zustand stores: `workflowStore` (canvas, nodes/edges, history, save/load), `executionStore` (live trace, node statuses, execution load/poll/WS), `uiStore` (selected node, panels, sidebar), `credentialStore`, `brandingStore`.
- Canvas: `@xyflow/react`, custom nodes/edges, drag/drop, comments/groups, minimap, fit view, command palette, node editor modal.
- API client: `frontend/src/api.js` (636 lines) wraps the REST API, token handling, 401 behavior, OAuth provider calls, Salesforce/HubSpot discovery, executions, files, data tables, AI.
- Main routes:
  - `/overview`, `/workflows`, `/workflows/:id`
  - `/integrations`, `/credentials`
  - `/executions`, `/executions/:id`
  - `/templates`, `/variables`, `/data-tables`, `/data-tables/:tableId`
  - `/knowledge`, `/approvals`, `/shared`, `/monitoring`
  - `/ai`, `/settings`, `/help`
  - public `/forms/:slug`, `/chat/:slug`, `/oauth/callback/:provider`
- Key pages: WorkflowEditorPage, ExecutionDetailPage, ExecutionsPage, CredentialsPage, IntegrationsPage, DataTablesPage/Editor, KnowledgePage (RAG), MonitoringPage, SettingsPage, AIPage.
- LogsPanel: docked live log stream, per-node rows, per-record child rows, search across nodes/messages/errors/payloads, Input/Output data inspector, schema/table/JSON views.
- Node editor: schema-driven `DynamicNodeConfigPanel`, dedicated editors for complex nodes (Salesforce, Dynamics, HTTP, code, CSV, wait, switch, filter, etc.).

---

## 7. Important Business Workflows

1. **Design -> save -> activate -> execute a workflow**
   - Visual editor updates `WorkflowRecord`; saves create `WorkflowVersionRecord` snapshots.
   - Activation reconciles trigger rows (webhook/schedule/polling) from active workflows.
   - Manual run creates an `Execution`, enqueues a job, worker executes the DAG, events stream to the UI, results/trace persist.

2. **Inbound trigger -> execution**
   - Webhooks (generic plus signed GitHub/Stripe/Shopify/Slack/Typeform presets), Salesforce Outbound Messages, public forms, public chat, schedules, polling, sub-workflow/error triggers.
   - Trigger snapshots store workflow version at activation; inbound request creates a delivery record and enqueues execution.

3. **Connector operation execution**
   - Router/engine resolves credentials, evaluates expressions, dispatches to a native connector/provider or generated/catalog connector, applies retries/idempotency, records trace and API telemetry.

4. **Human-in-the-loop approval**
   - Approval/wait node pauses execution with `pause_state`; approval UI resumes/rejects; persisted completed results are reused.

5. **AI workflow generation and agent execution**
   - AI assistant generates a candidate workflow (IR/validation/simulation/repair), preview gate before persistence.
   - Agent runtime: ReAct tool loop, multi-provider LLM gateway, MCP tools, memory tiers, and RAG over pgvector.

6. **Data pipeline and reusable templates**
   - Data tables, file/object storage, CSV/data-load nodes, templates gallery (330 seeded: 322 connector templates + 8 curated defaults), environments/promotion, workflow tests/simulator.

---

## 8. Testing and Quality Gates

Current evidence:

- Backend full suite (isolated PostgreSQL/Redis): **3,893 passed, 21 skipped, 1 deselected, 0 failed**.
  - The deselected test is the Docker-transport backup lifecycle test; it passed separately against the main PostgreSQL container because the isolated test DB is mapped to a non-5432 host port.
- Frontend unit suite: **501 passed** across 56 files.
- Playwright regressions: **3 passed** (first-load editor, HubSpot selector search, per-record logs/search).
- Ruff: clean on changed application modules.
- Pyrefly 1.4.1 installed; **0 errors** on the changed backend modules and acceptance script (8 defensive `str()` warnings in the HubSpot provider).
- Docker `app`/`worker` healthy; `/api/health` and `/api/readyz` both 200.

Test layout:

- 330 backend test files (`backend/tests`), including API, engine, connectors, reliability, deployment, security, performance.
- 56 frontend unit test files under `frontend/src`.
- 20 Playwright specs under `frontend/tests/e2e`.
- CI workflows: backend (Ruff, Pyright, pip-audit, pytest fast/timing, schema parity), frontend (npm audit, oxlint, Vitest coverage, build), E2E, PostgreSQL-specific CI, load test.

---

## 9. Deployment Process

### Docker Compose (local/single host)

- Root `docker-compose.yml`: `postgres` (pgvector), `redis`, `migrate`, `app`, `worker`; optional `minio`, `prometheus`, `grafana`.
- Staging `docker-compose.staging.yml`: same topology with production `APP_ENV`, Redis queue, external worker, loopback-only app binding, migration job, resource limits, JSON log rotation.
- `migrate` runs `python -m app.scripts.migrate`; app/worker wait for migration completion.
- App port is loopback-bound by default: `127.0.0.1:${APP_PORT:-8000}:8000`.
- Startup lifecycle: config validation -> DB connectivity -> schema revision verification -> connector registry -> Redis check -> services/runner/workers -> readiness.
- `/api/health` is liveness; `/api/readyz` checks PostgreSQL, schema revision, and Redis.

### Single image

- Multi-stage Dockerfile builds the frontend with Node 22 Alpine, then packages it with Python 3.12 slim.
- One image serves API, built UI, webhooks, WebSocket, scheduler and optional embedded consumer.
- Runs as non-root `appuser`; includes `postgresql-client` for backup/restore; healthcheck hits `/api/health`.

### Kubernetes / Helm

- `deploy/helm/flowsmith` chart: app deployment, worker deployment, migration job, service, ingress, HPA, PDB, service account, PVC, optional bundled PostgreSQL/Redis, secret/configmap templates.
- `appVersion: 1.6.0`; chart version `0.1.0`.
- Supports external PostgreSQL/Redis or bundled services; secrets can be created by Helm or supplied via an existing Secret.

### CI/CD

- GitHub Actions `ci.yml`: backend Ruff, pip-audit, Pyright, pytest fast/timing, schema parity; frontend npm audit, oxlint, Vitest coverage, build; E2E job.
- `ci-postgres.yml`: full backend tests against a PostgreSQL service plus frontend checks.
- `loadtest.yml`: load testing workflow.
- `Jenkinsfile`: staging branch rsync to remote host, swap staging compose file, rebuild app/worker, run Ruff in the container, clean images.

---

## 10. Configuration and Secrets

Important configuration groups (all in `backend/app/config.py`):

- `DATABASE_URL`, `REDIS_URL`, `QUEUE_BACKEND`, `QUEUE_EMBEDDED_CONSUMER`, worker poll/claim/heartbeat/retry settings.
- `JWT_SECRET`, `JWT_ALGORITHM`, `JWT_EXPIRES_MINUTES`, `CREDENTIALS_ENCRYPTION_KEY`.
- `APP_ENV`, `HOST`, `PORT`, `SERVE_FRONTEND`, `FRONTEND_DIST`, `PUBLIC_URL`, `CORS_ORIGINS`, `TRUSTED_PROXIES`, `REGISTRATION_MODE`.
- OAuth app credentials for Salesforce, HubSpot, Google, Dynamics; SSO/OIDC/SAML/LDAP/SCIM/WebAuthn settings.
- `OBJECT_STORE_*` for local/S3 storage; SMTP settings; Stripe billing; backup/pg client settings; rate limits.
- `CONNECTOR_PACK_*` signature/trust settings.

Secrets are never intended to be committed. Production boot validates required secrets and rejects insecure defaults/SQLite/wildcard CORS.

---

## 11. Discrepancy Remediation Status

The concrete documentation/version discrepancies were resolved on 2026-11-12:

1. **Connector counts harmonized.** README, the competitive matrix, and `CONNECTOR_STATUS.md` now use the runtime registry split: 309 native, 212 native aliases, 0 generated, 1 internal catalog-only, 5 deprecated, 527 registered names, 303 canonical discovery entries, 1,847 declared operations. The audit manifest was regenerated with the new HubSpot operation and schema hash.
2. **Changelog caught up.** `CHANGELOG.md` now has an `[Unreleased]` section and a `[1.6.0] - 2026-10-13` entry.
3. **Frontend version propagated.** `frontend/package.json` and `package-lock.json` are `1.6.0`. `scripts/check_version_consistency.py` validates `VERSION`, package metadata, the Docker label, Helm `appVersion`, and the API health version; it is wired into CI.
4. **Repository layer has a plan.** `docs/REPOSITORY_LAYER_PLAN.md` defines a safe, vertical-slice migration. It is intentionally not a risky blanket refactor.
5. **Docker backup transport fixed.** `PG_CLIENT_MODE=docker` now uses `PG_DOCKER_PORT` (default 5432) for the container-side port, so backups work against host-mapped test databases. A regression test covers the command construction, and the backup lifecycle test passes against an isolated mapped PostgreSQL container when `PG_CLIENT_MODE=docker` is set.
6. **Live certification path is explicit.** `CONNECTOR_STATUS.md` and README now distinguish registry presence/contract tests from live vendor certification. `scripts/live_hubspot_acceptance.py` and its credential template are ready; running it still requires a real HubSpot token with `crm.schemas.read`.
7. **Remaining architectural risks.** The connector surface is large (527 names, 1,847 operations), the repository abstraction is still planned rather than implemented, and the DB/Redis queue modes still add environment complexity. These are deliberate Phase 2 candidates, not hidden issues.
8. **Test evidence.** Full backend suite: 3,893 passed, 21 skipped, 0 failed with the environment-specific backup test handled separately; frontend 501 passed; three browser regressions passed.

---

## 12. Phase 1 Conclusion

Flowsmith is a substantial, production-oriented iPaaS codebase with:

- a clear modular-monolith backend and separated worker deployment;
- a real DAG engine with retries, branching, per-record traces, approvals, and versioned workflows;
- a broad connector/provider ecosystem;
- deep enterprise identity and tenancy controls;
- a full React visual editor and execution observability UI;
- Docker Compose and Helm deployment paths;
- strong automated test coverage and CI gates.

The main architectural risks are the breadth of the connector surface, the still-planned repository abstraction, the dual queue/DB/SQLite execution modes, and the credential-dependent live certification path. The documentation/version count drift identified during Phase 1 has been corrected.

This document is the Phase 1 deliverable: a technical overview of the existing application as it stands at commit `f697767`, version `1.6.0`.
