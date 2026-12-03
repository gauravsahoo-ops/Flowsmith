# Flowsmith Project Status - 2026-11-17

> **HISTORICAL (2026-11-17).** This report is superseded by the
> [2026-11-23 project status](PROJECT_STATUS_2026-11-23.md). It is retained as
> the baseline for the security and staging hardening work; do not cite its risk
> states as current.

**To:** Project Sponsor, Client Stakeholders, Engineering Leadership, Security, QA, and Operations  
**From:** Flowsmith Engineering - Platform, Security, and Reliability  
**Date:** 2026-11-17  
**Subject:** Current work status, documentation delivery, verification evidence, and remaining launch gates  
**Classification:** Internal / client-shareable after review - no credential or secret material included

---

## 1. Executive summary

Flowsmith is a substantial, working automation platform. The core product -
visual workflow builder, execution engine, connector registry, AI Studio, RAG,
agents, enterprise identity, encrypted credentials, approvals, monitoring, and
deployment assets - is implemented and demonstrable.

The project is **not yet production-certified**. That is a deliberate distinction,
not a hedge. The core platform is review-ready, but live vendor acceptance,
staging/production-mode validation, a clean full-suite backend run on an isolated
database, and several security-hardening items remain open.

### Direct answers

**Is the documentation complete?**

The core documentation package is complete for review as of 2026-11-17. It now
includes:

- a master [Documentation Hub](README.md) with a source-of-truth map;
- an updated [User Manual](../USER_MANUAL.md) covering the current UI and
  administration surfaces;
- a new [Administrator Guide](ADMINISTRATOR_GUIDE.md);
- a generated [API Reference](API_REFERENCE.md) covering all 247 paths and 304
  operations;
- a new [Orchestration Runtime](ORCHESTRATION_RUNTIME.md) document for the
  post-1.6.0 execution architecture;
- this status report, a [Launch Readiness Checklist](LAUNCH_READINESS_CHECKLIST.md),
  a [client reply](CLIENT_REPLY_2026-11-17.md), and a
  [demo plan](DEMO_PLAN_2026-11-17.md).

What remains is evidence and presentation: screenshots/video, live vendor
certification appendices, staging-specific runbook values, and clean-up of
historical documents that still contain superseded counts. The documentation was
**not** complete on the previously promised date; that commitment was missed and
is acknowledged in the client reply.

**How much is left to do?**

The launch gate register contains **69 gates**: 28 done, 19 in progress, 16 open,
3 blocked, and 3 deferred. There is no missing core feature. The remaining work is
concentrated in five areas:

1. live vendor acceptance (Salesforce expired sandbox token; HubSpot custom-schema 403);
2. staging and production-mode deployment validation;
3. security hardening (SSO fragment token, DNS rebinding, SSH/TLS policy, secret
   hygiene);
4. clean full-suite regression on an isolated test database;
5. documentation evidence (screenshots, live certification appendices) and
   historical-document clean-up.

A realistic limited-production launch window is **2-3 weeks**, targeting a
release candidate in the week of 2026-11-30 and sign-off in the week of
2026-12-07. That estimate depends on vendor credentials/scopes and a staging
window; it is not a commitment.

---

## 2. What changed since the 2026-10-28 status

The last consolidated status was dated 2026-10-28 at revision `7e9dbe1`. Since
then, five commits landed:

| Date | Revision | Change |
|---|---|---|
| 2026-11-12 | `f697767` | HubSpot dynamic object discovery, enhanced node configuration panel, per-record log rows, search utilities |
| 2026-11-12 | `f72e885` | Execution-duration normalization, live HubSpot acceptance script, connector manifest update |
| 2026-11-16 | `fba9a17` | Enterprise orchestration architecture, MCP sandbox/tools, durable approvals, transactional outbox, new test suites |
| 2026-11-16 | `4339430` | Third-party connector 401 auth handling, MCP Docker test |
| Working tree | uncommitted | HubSpot numeric ID coercion, queue-wait timezone normalization, portable SQLite queue claim/requeue fix with regression tests, new Salesforce-to-HubSpot workflow test, documentation package |

The current tree is **newer and broader** than the October report, but the
October report's release caveats still apply and have been extended, not
retired.

### 2.1 New orchestration runtime

The execution path is now explicitly split into a run coordinator, legal state
machine, checkpoint/replay planner, durable cancellation, finalizer, retry, and
scheduler. The queue worker calls `app.execution_runtime.run_job`, which creates
the database session and delegates to `RunCoordinator.run()`. This is described
in [Orchestration Runtime](ORCHESTRATION_RUNTIME.md).

### 2.2 Durable approvals

Approvals are now first-class records with quorum, separation of duties, TTL, a
single-use decision nonce, redacted previews, and outbox events. The service is
independent of FastAPI; the API translates typed errors.

### 2.3 Transactional outbox

State changes can record events in the same transaction through
`platform/outbox.py`. A relay (`platform/outbox_relay.py`) publishes to Redis at
least once. **The relay is currently disabled** in the running local stack
(`/api/readyz` reports `outbox_relay: disabled`), so this path is implemented
and tested but not active.

### 2.4 MCP runtime and sandbox

The MCP server registry, tool discovery, policy gateway, stdio transport, Docker
sandbox backend, and orphan reaper are implemented. The default development
backend is a host subprocess; production requires the Docker backend with digest
pinning, `--network none`, non-root execution, and resource limits. The Docker
sandbox is **not deployed in the current local stack**.

### 2.5 HubSpot dynamic discovery and per-record logs

HubSpot can discover live objects, including custom objects when the token has
the required schema scope. Execution traces can emit one row per processed
record, and the Logs panel can search/expand record rows. The live HubSpot
acceptance run currently fails custom-object discovery with a 403 scope error;
standard objects and contact reads work.

### 2.6 SQLite queue compatibility fix

The latest Salesforce acceptance timeout was root-caused to a real portability
defect, not a vendor failure. The database queue's claim path used PostgreSQL-only
`FOR UPDATE SKIP LOCKED` and `UPDATE ... FROM ... RETURNING`; the acceptance
harness runs the full stack on SQLite, so every claim raised
`sqlite3.OperationalError: near "FOR": syntax error` and the run never left
`queued`.

The queue now has a portable SQLite claim path (select the oldest eligible row,
then conditionally update it) and ORM-based stale requeue/terminal-failure
updates that work on both SQLite and PostgreSQL. Three SQLite regression tests
cover FIFO/exclusive claim, stale requeue, and future retry eligibility. The live
acceptance rerun now reaches the worker and Salesforce instead of stalling in
`queued`; it is blocked on an expired Salesforce access/refresh token. This does
not change the production PostgreSQL path; it restores the documented
SQLite/acceptance path.

---

## 3. System at a glance

| Metric | Value on 2026-11-17 |
|---|---|
| Application version | 1.6.0 |
| Source revision | `4339430` (2026-11-16) |
| Total commits | 497 |
| Backend Python files | 672 |
| Frontend JS/JSX files | 219 |
| Backend test files | 357 |
| Backend tests collected | 4,339 |
| Frontend tests | 536 across 61 files, passing |
| API paths / operations | 247 / 304 |
| OpenAPI component schemas | 96 |
| Database tables | 57 |
| Alembic head | `e7f8a9b0c1d2` |
| Connector registered names | 529 |
| Connector discovery entries | 504 |
| Native / generated / catalog-only | 201 / 17 / 311 |
| Declared connector operations | 2,084 |
| Runtime node keys | 78 |
| Built-in templates | 330 total: 322 connector-backed (92 starter + 30 curated + 200 generated) + 8 generic |
| Documentation files under `docs/` | 151 Markdown files (after this package) |
| Local runtime | `mat-app` and `mat-worker` healthy; `/api/health` 200; `/api/readyz` 200 |

---

## 4. Delivered capabilities

### 4.1 Workflow platform

- Visual DAG canvas with branching, merging, loops, sub-workflows, groups,
  sticky notes, comments, auto-layout, minimap, pan/zoom, copy/paste, undo/redo.
- Node editor with upstream input inspection, parameter configuration, live
  single-step testing, output preview, pinning, expression helper, and AI
  auto-repair.
- Version history and rollback, import/export, clone, workflow tests, and
  documentation modal.
- Expressions over `$json`, `$node`, `$env`, and credentials.
- Manual, webhook, schedule, form, chat, Salesforce, SFTP, error, sub-workflow,
  provider-preset, and HTTP-polling triggers.

### 4.2 Execution and reliability

- Asynchronous topological execution with parallel branches.
- Retries with exponential backoff and jitter; node-level retry from checkpoint.
- Long-running wait and approval suspension in PostgreSQL.
- Cooperative cancellation across processes and restarts.
- Error workflows at workflow/workspace level, dead-letter handling.
- Durable execution events, WebSocket streaming, per-step traces, per-record
  logs, telemetry, and metrics.
- Secret-redacted traces and editor-gated raw payloads.

### 4.3 Connectors

- Connector Framework v2 with native, generated, and catalog-only populations.
- 201 native connectors and 2,084 declared operations; 17 OpenAPI-generated
  connectors; 311 catalog-only entries requiring an explicit `endpoint_url`.
- OpenAPI 3.0/Swagger importer and cURL importer.
- Provider OAuth flows for Salesforce, HubSpot, Google, and Dynamics 365, plus
  service-principal support for Dynamics.
- Connector packs with signed manifests, trusted/revoked keys, dependency
  checks, upgrade/uninstall, and cross-process reconciliation.
- Certification tiers and honest diagnostics: a successful probe is
  `LIVE_PROBE_SUCCEEDED`, not `PRODUCTION_CERTIFIED`.

### 4.4 AI, agents, and RAG

- Multi-provider LLM gateway (OpenAI, Anthropic, Gemini, DeepSeek, Groq, Ollama,
  built-in zero-LLM provider).
- AI Studio for greenfield workflow generation; in-canvas copilot for surgical
  modifications with diff/undo.
- ReAct agent loop with tool registry, policy gateway, human approval, MCP tools,
  and per-run credential scoping.
- Six-tier cognitive memory: working, summary buffer, episodic vector/lexical,
  entity, scratchpad, full buffer, with disk-backed session persistence.
- pgvector RAG with workspace-scoped collections, chunking, embeddings, hybrid
  retrieval, and citations.
- MCP server registry, discovery, stdio transport, Docker sandbox backend, and
  orphan reaper.

### 4.5 Enterprise platform

- Organizations, workspaces, memberships, workflow shares, and RBAC.
- SAML 2.0, OIDC, LDAP, SCIM 2.0 users/groups, TOTP MFA, WebAuthn/passkeys,
  organization MFA policy, sessions, and API keys.
- Encrypted credential vault with key rotation, metadata-only APIs, and
  view-only redaction.
- Audit trail, rate limiting, CSRF/security headers, SSRF-safe HTTP, request-size
  limits, archive extraction bounds, and file authorization.
- Branding/white-label settings, billing/usage hooks, data tables, variables,
  files, notifications, and environments/promotion.

### 4.6 Deployment and operations

- Multi-stage Docker image; Compose and staging Compose; Helm chart with
  migration hook, HPA, PDB, and optional bundled PostgreSQL/Redis.
- GitHub Actions CI and Jenkinsfile; Prometheus/Grafana provisioning; health,
  readiness, and metrics endpoints.
- Backup/restore utility, DR drill, key rotation utility, and production
  configuration validation.
- Documentation for deployment, observability, logs/monitoring, MCP sandbox, and
  incident response.

---

## 5. Verification evidence

### 5.1 Checks run on 2026-11-17

| Check | Command / source | Result |
|---|---|---|
| Frontend unit tests | `npx vitest run` | **536 passed across 61 files** |
| Frontend lint | `npm run lint` (oxlint) | **Passed** |
| Frontend production build | `npm run build` | **Passed** (chunk-size warning for Monaco; not a failure) |
| Backend lint | `ruff check backend/app` | **Passed** |
| Architecture boundaries | `scripts/check_architecture.py` | **Passed**: no domain module imports `app.api` |
| Schema parity | `backend/scripts/check_schema_parity.py` | **Passed: 57 tables**, head `e7f8a9b0c1d2` |
| Connector status | `backend/scripts/connector_status.py` | **529 registered / 504 discovery / 201 native / 17 generated / 311 catalog-only / 2,084 operations** |
| Template inventory | import `DEFAULT_TEMPLATES` / `CONNECTOR_TEMPLATES` | **330 total: 322 connector-backed (92 starter + 30 curated + 200 generated) + 8 generic** |
| API surface | import `app.main:app`, `app.openapi()` | **247 paths / 304 operations / 96 schemas** |
| Runtime health | `GET /api/health` | **200**, version 1.6.0 |
| Runtime readiness | `GET /api/readyz` | **200**: PostgreSQL ok, schema ok (`e7f8a9b0c1d2`), Redis ok, outbox relay disabled |
| Docker images | `docker image ls` | App/worker images rebuilt 2026-11-17 |
| SQLite queue portability | `pytest backend/tests/test_queue/test_db_queue_sqlite.py` | **3 passed** (FIFO/exclusive claim, stale requeue, future retry) |
| Documentation links | relative-link scan | 1 broken link in `GSD-STYLE.md` (unrelated to product docs) |

### 5.2 Backend test status - important caveat

The last recorded **full backend regression** was on 2026-10-28:
**3,880 passed, 21 skipped, 0 failed** in 1:43:35. Since then, the tree has
changed significantly (orchestration, approvals, outbox, MCP, HubSpot).

On 2026-11-17:

- **4,339 tests were collected** successfully.
- A focused orchestration/MCP/approval run produced **232 passed** and **34
  setup/teardown errors**.
- The 34 errors are not 34 product failures. They occur when the test fixtures
  truncate tables in the **live development PostgreSQL** while the `mat-app` and
  `mat-worker` containers are connected. The database terminates the connections
  and the fixture errors out. This is a **test-harness isolation defect**: the
  suite must run against a dedicated test database, not the running dev stack.
- One legacy API audit test,
  `test_backend_and_apis_audit.py::test_api_endpoints_methods_and_response_schemas`,
  fails in isolation with a **401** on workflow creation. It needs triage to
  determine whether the auth fixture is stale or a real regression exists.

Therefore: **do not claim a green full backend suite on the current HEAD.** The
honest statement is "the prior full suite passed; the current suite collects
4,339 tests, focused tests pass, and the clean full-suite run is an open gate."

### 5.3 Live vendor acceptance - blocked on credentials

These are the most important open evidence items.

**Salesforce** (`docs/LAUNCH_READINESS_CHECKLIST.md`, gate C9; rerun 2026-11-17 14:18 UTC):

- Environment: real Salesforce org, OAuth2, API v60.0.
- Result: **0/2 PASS**.
- The earlier timeout root cause is fixed: the acceptance harness now reaches the
  queue, executes the workflow, and reaches the Salesforce provider. The worker
  log no longer shows the SQLite `FOR UPDATE` error.
- New blocker: `CONNECTOR_AUTH_FAILED` - Salesforce returned HTTP 400,
  "expired access/refresh token". Test 1 entered `waiting_auth`; the harness
  stopped before the remaining tests.
- Impact: live Salesforce writes through the full API -> queue -> worker ->
  provider stack are **still not proven**, but the remaining blocker is now a
  credential refresh, not a queue or engine defect. A fresh Salesforce sandbox
  access/refresh token is required to complete the 10-test acceptance.

**HubSpot** (read-only live acceptance, run 2026-11-17):

- `PASS` credential + contacts read: 1 record returned.
- `FAIL` object discovery: HubSpot returned **403** for custom schema scope.
  Standard objects remain selectable; custom-object discovery is unavailable for
  this connection.
- `SKIPPED` custom object read: no `HUBSPOT_ACCEPTANCE_OBJECT` configured.
- Impact: the new dynamic discovery feature works for standard objects but
  cannot be demonstrated for custom objects until the token has the schema scope.

These failures are deliberately kept in the documentation. They must be replaced
with passing evidence or explicitly accepted as limitations before launch.

### 5.4 Deployment verification

- Local Docker stack is healthy under the **development** profile.
- App and worker images were rebuilt on 2026-11-17.
- `/api/health` and `/api/readyz` return 200.
- Staging Compose has not been rebuilt in this cycle.
- Production-mode startup/configuration gates have not been exercised in this
  cycle.
- Helm and CI workflows are reviewed structurally, not executed end to end.

### 5.5 Security verification

Previously completed and still relevant:

- credential vault audit: 155 records, 153 users, 0 decryption failures, 0 empty
  payloads, 0 unknown types, 0 ownership mismatches;
- OAuth CSRF state cookie, tenant-scoped Connected App resolution, blank-secret
  preservation, validation-error input suppression, bound OAuth refresh
  credentials, view-only secret redaction;
- file ingestion SSRF/containment, object-store exact-key lookup, file-record
  authorization, workspace/billing authorization, OAuth login-host validation,
  archive bounds, Ollama/embedding SSRF guards;
- focused suites for OAuth (27), workflow security (14), workflow CRUD (31),
  credential recovery/audit (31), provider refresh (3), provider OAuth (17).

Open security items are in section 8.

---

## 6. Documentation status

### 6.1 What is complete

- **Documentation Hub** (`docs/README.md`) - entry point, role paths,
  source-of-truth map, completeness matrix, historical-document policy.
- **User Manual** (`USER_MANUAL.md`) - 27 chapters covering the current UI,
  workflow building, connectors, AI, credentials, data tables, approvals,
  knowledge, templates, testing, integrations, branding, shortcuts, glossary,
  FAQ, marketplace, executions/monitoring, sharing, environments, settings,
  identity, chat/forms, and known limitations.
- **Administrator Guide** (`docs/ADMINISTRATOR_GUIDE.md`) - deployment, secrets,
  migrations, identity, credentials, connectors, environments, monitoring,
  backup/restore, upgrades, hardening, and troubleshooting.
- **API Reference** (`docs/API_REFERENCE.md`) - generated from code: 247 paths,
  304 operations, 96 schemas; machine-readable `docs/openapi.json`.
- **Orchestration Runtime** (`docs/ORCHESTRATION_RUNTIME.md`) - current runtime
  architecture, states, checkpoints, approvals, outbox, MCP, configuration, and
  failure modes.
- **Launch Readiness Checklist** (`docs/LAUNCH_READINESS_CHECKLIST.md`) - 69
  gates with status, evidence, owner, and effort.
- **Client Reply** (`docs/CLIENT_REPLY_2026-11-17.md`) - ready-to-send response.
- **Demo Plan** (`docs/DEMO_PLAN_2026-11-17.md`) - agenda, click path, fallback.
- **Documentation Verification** (`docs/DOCUMENTATION_VERIFICATION_2026-11-18.md`) - coverage, link, anchor, count, and file-reference checks; separates documentation completeness from product certification.

### 6.2 What remains

| Item | Status | Effort |
|---|---|---|
| Screenshots and short walkthrough clips | Not started | 1-2 days |
| Live vendor certification appendices | Blocked by credentials/scopes | 3-5 days |
| Staging-specific runbook values and evidence | Pending environment | 1-2 days |
| In-app Help rendering/linking the full manual | Not started | 1-2 days |
| Historical-document banners and count clean-up | In progress | 0.5 day |
| Accessibility/localisation review | Not started | 2-3 days |

### 6.3 Documentation quality checks

- 151 Markdown files under `docs/` after this package; approximately 239,000
  words.
- Relative-link scan found one broken link (`GSD-STYLE.md`), unrelated to product
  documentation.
- Key counts were reconciled against code: connectors 529/504/201/17/311;
  templates 330 total (322 connector-backed + 8 generic); API 247/304; schema 57
  tables.
- Generated API reference cannot silently drift from the route table; regenerate
  with `scripts/generate_api_reference.py`.

---

## 7. What remains to launch

### 7.1 Gate summary

| Category | Done | In progress | Open | Blocked | Deferred |
|---|---:|---:|---:|---:|---:|
| Product and architecture | 7 | 2 | 0 | 1 | 2 |
| Security and compliance | 4 | 2 | 4 | 0 | 0 |
| Quality and reliability | 4 | 3 | 2 | 2 | 1 |
| Deployment and operations | 2 | 5 | 3 | 0 | 0 |
| Connectors and vendors | 2 | 3 | 1 | 0 | 0 |
| Documentation and enablement | 7 | 1 | 2 | 0 | 0 |
| Commercial and legal | 1 | 2 | 2 | 0 | 0 |
| Demo and client communication | 1 | 1 | 2 | 0 | 0 |
| **Total** | **28** | **19** | **16** | **3** | **3** |

### 7.2 Critical path

| Workstream | Remaining work | Effort | Dependency |
|---|---|---|---|
| Live acceptance | Obtain a fresh Salesforce sandbox token and complete the 10-test rerun; obtain HubSpot custom-schema scope and rerun | 3-5 days | Vendor sandbox credentials/scopes |
| Test isolation | Dedicated test database, fixtures that do not touch the dev stack, clean full suite | 1-2 days | None |
| Staging/production | Rebuild staging Compose, run `APP_ENV=production` boot, health/readiness, rollback | 2-3 days | Staging host/credentials |
| Security hardening | SSO browser-bound exchange, DNS pinning, SSH host keys, SMTP/IMAP CA, secret rotation/scanning | 3-5 days | Security review |
| Deployment evidence | Helm/CI execution, backup/restore drill, monitoring alerts | 2-3 days | Staging cluster |
| Documentation evidence | Screenshots, certification appendices, in-app help, historical cleanup | 2-3 days | Demo tenant |
| Release sign-off | Client acceptance of scope and known limitations | 1 day | Client |

### 7.3 Suggested release path

| Window | Milestone |
|---|---|
| Week of 2026-11-17 | Send client reply, hold demo, rotate/remove exposed token, fix test isolation, rebuild staging |
| Week of 2026-11-23 | Fix live acceptance, full suite green on isolated DB, production-mode boot, screenshots |
| Week of 2026-11-30 | Security hardening, E2E, backup/restore, release candidate |
| Week of 2026-12-07 | Staging acceptance, client sign-off, limited production launch |

This is a planning estimate. The two external dependencies are vendor
credentials/scopes and the staging environment.

---

## 8. Risk register

| ID | Severity | Risk | Current state | Mitigation |
|---|---|---|---|---|
| R1 | **High** | Live HubSpot token material was present in tracked `hubspot.config.yml` | Removed from the tracked file; `.gitignore` and `hubspot.config.example.yml` added; no live copy retained; token rotation pending | Rotate the token, keep real values in an ignored local file/secret manager, add pre-commit secret scanning |
| R2 | **High** | Salesforce live acceptance blocked on expired credentials | SQLite queue timeout root cause fixed and verified; rerun reaches Salesforce but gets HTTP 400 "expired access/refresh token" | Obtain a fresh Salesforce sandbox access/refresh token, rerun the 10 tests, attach passing evidence |
| R3 | **High** | HubSpot custom-object discovery returns 403 | Open | Grant the schema scope; rerun; standard objects remain usable |
| R4 | **High** | SSO/SAML session JWT in URL fragment | Open | Browser-bound exchange cookie + CSRF tests |
| R5 | **High** | Staging/production-mode deployment not validated | Open | Rebuild staging, production config validation, rollback drill |
| R6 | **High** | Full backend suite not green on current HEAD; test harness truncates live dev DB | Open | Dedicated test database; fixture isolation; clean run |
| R7 | **Medium** | DNS-rebinding TOCTOU in SafeHTTPClient | Open | Resolve-and-pin connection; regression test |
| R8 | **Medium** | SSH `AutoAddPolicy`; SMTP/IMAP default TLS contexts | Open | Explicit host-key/CA policy |
| R9 | **Medium** | One legacy API schema test returns 401 | Open | Triage auth fixture vs real regression |
| R10 | **Medium** | Outbox relay disabled in local runtime | Known | Enable after Redis consumer/monitoring ready; verify `/api/readyz` |
| R11 | **Medium** | MCP Docker sandbox not validated in local stack | Known | Follow `MCP_SANDBOX_DEPLOYMENT.md`; validate in staging |
| R12 | **Medium** | Connector live certification is partial; 311 catalog-only entries | Known | Publish the boundary; certify priority vendors; do not overclaim |
| R13 | **Medium** | Accessibility not audited to WCAG 2.2 AA | Open | Axe-core, keyboard, contrast, screen-reader pass |
| R14 | **Low** | Historical audits contain superseded counts and conditional-go language | Known | Banners, hub policy, clean-up pass |
| R15 | **Low** | No multi-host failover proof | Deferred | Single-host launch; roadmap |
| R16 | **Low** | No public connector marketplace/moderation service | Deferred | Admin packs for launch; roadmap |

---

## 9. Demo readiness

### 9.1 What is safe to demo live

- Overview, workflows list, templates, and the visual canvas.
- Building/opening a workflow, node configuration, expressions, pinning.
- Running a workflow with local/pinned data; execution timeline; per-record logs;
  retry; cancellation.
- Approvals: pause, review, approve/reject, resume.
- Credentials: metadata view, OAuth connection flow (if provider credentials are
  pre-validated), credential status.
- Integrations: catalog, search, OpenAPI/cURL import, connector packs (admin).
- AI Studio, in-canvas copilot, RAG knowledge, agent tool policy.
- Settings: workspace, MFA, passkeys, API keys, sessions, audit trail, branding.
- Monitoring: health, queue/worker metrics, error alerts.

### 9.2 What is not demo-safe

- A live Salesforce write acceptance run. The queue timeout is fixed, but the
  acceptance rerun is blocked by an expired Salesforce sandbox token.
- HubSpot custom-object discovery. The current token lacks the schema scope.
- Claims that every connector is live-certified. It is not true.
- Claims that the local development stack proves production-mode startup. It
  does not.
- Any demo that writes to a customer's production CRM without a written test-data
  agreement.

### 9.3 Recommended demo shape

Use a **pre-seeded CRM sync workflow** with pinned/recorded data for the live
execution, then show the real UI, trace, approval, and monitoring surfaces. Show
the actual acceptance status slide and explain the two open vendor gates. This
protects momentum without misrepresenting certification. The full agenda and
fallback are in [DEMO_PLAN_2026-11-17.md](DEMO_PLAN_2026-11-17.md).

---

## 10. Decisions and inputs needed

1. **Demo slot.** Pick one of the proposed slots in the client reply, or propose
   another time this week.
2. **Launch scope.** Confirm limited self-hosted production (not hosted SaaS,
   not multi-region) as the target for the next release.
3. **Vendor credentials and scopes.** Provide or confirm:
   - Salesforce sandbox credentials for the acceptance harness;
   - HubSpot custom-schema scope (`crm.schemas.custom.read` or equivalent);
   - Dynamics/Google credentials if those connectors are in launch scope.
4. **Staging window.** Confirm access to a staging host/cluster for the
   production-mode build and rollback drill.
5. **Connector boundary.** Accept in writing that 201 native + 17 generated are
   contract-tested, 311 catalog-only entries require `endpoint_url`, and live
   certification is a separate evidence track.
6. **Support model.** Confirm the support channel and response targets for launch.

---

## 11. Bottom line

- **Implementation:** substantial and working; core platform is review-ready.
- **Documentation:** core package complete; evidence/screenshots and live vendor
  appendices remain.
- **Verification:** strong on frontend, lint, architecture, schema, and runtime
  health; not green on the full backend suite on current HEAD; live Salesforce
  and HubSpot acceptance are blocked on credentials/scopes.
- **Security:** strong credential/OAuth/file-access work is in place; four
  hardening items and one secret-hygiene incident remain open.
- **Release:** not production-certified. A limited launch is credible in 2-3
  weeks if the vendor and staging gates close.
- **Recommendation:** hold the demo this week, send the documentation package,
  fix the secret and test-isolation issues immediately, and treat live vendor
  acceptance and staging validation as the gating path.

The next responsible step is not another broad feature push. It is to close the
evidence and hardening gates, then ask the client for a scoped launch decision.

**Repository state:** the documentation package and the SQLite queue fix are in
the working tree. No commit or push was performed in this pass. The tracked
`hubspot.config.yml` has been reduced to a credential-free placeholder; the live
token must be rotated.

---

## Appendix A - Repository metrics

| Metric | Value |
|---|---|
| Commits | 497 |
| Application version | 1.6.0 |
| Current HEAD | `4339430` (2026-11-16) |
| Backend Python files | 672 |
| Frontend JS/JSX files | 219 |
| Backend test files | 357 |
| Alembic migrations | 42 |
| Database tables | 57 |
| API modules | 42 |
| API paths / operations | 247 / 304 |
| Documentation Markdown files under `docs/` | 151 |
| Documentation words under `docs/` | approximately 239,000 |

## Appendix B - Connector breakdown

| Kind | Count | Notes |
|---|---:|---|
| Native | 201 | Vendor-specific code; contract-tested; live certification partial |
| Generated | 17 | OpenAPI-derived |
| Catalog-only | 311 | Generic; require explicit `endpoint_url`; 143 vendor conversion candidates, 95 trigger aliases, 73 node shadows |
| Registered names | 529 | Includes hidden aliases/internal entries |
| Discovery entries | 504 | User-facing canonical entries |
| Runtime node keys | 78 | Includes provider-trigger and polling nodes |
| Declared operations | 2,084 | Native + generated + catalog operations |

## Appendix C - Template breakdown

| Kind | Count |
|---|---:|
| Connector starter templates | 92 |
| Curated multi-step business scenarios | 30 |
| Schema-derived starters | 200 |
| Connector-backed subtotal | 322 |
| Generic platform templates | 8 |
| **Total gallery** | **330** |

## Appendix D - Current known failures and anomalies

1. Salesforce live acceptance: queue timeout root cause fixed and verified; the
   rerun reaches Salesforce but fails authentication with HTTP 400 "expired
   access/refresh token". A fresh sandbox token is required.
2. HubSpot live acceptance: 403 on custom schema discovery; contact read passes;
   custom object read skipped.
3. Full backend suite: not run clean on current HEAD; focused run 232 passed, 34
   DB-teardown errors caused by the live dev database; one legacy API test 401.
4. Outbox relay disabled in the current runtime.
5. MCP Docker sandbox not deployed in the local stack.
6. Live HubSpot token material was removed from the tracked `hubspot.config.yml`;
   the token still requires rotation, and pre-commit secret scanning is not yet in
   place.
7. Staging/production-mode deployment not validated in this cycle.

## Appendix E - Source references

- [Documentation Hub](README.md)
- [Launch Readiness Checklist](LAUNCH_READINESS_CHECKLIST.md)
- [User Manual](../USER_MANUAL.md)
- [Administrator Guide](ADMINISTRATOR_GUIDE.md)
- [API Reference](API_REFERENCE.md)
- [Orchestration Runtime](ORCHESTRATION_RUNTIME.md)
- [Connector Status](CONNECTOR_STATUS.md)
- [Current Salesforce launch gate](LAUNCH_READINESS_CHECKLIST.md) (gate C9)
- [Salesforce-to-HubSpot Example](SALESFORCE_TO_HUBSPOT_WORKFLOW.md)
- [MCP Sandbox Deployment](MCP_SANDBOX_DEPLOYMENT.md)
- [Security Model](SECURITY_MODEL.md)
- [Deployment Guide](DEPLOYMENT.md)
- [Observability](OBSERVABILITY.md)

---

*Prepared 2026-11-17. No credentials, tokens, or customer data are included in
this report. Historical audit documents are not current certification; see the
Documentation Hub for the authoritative document map.*
