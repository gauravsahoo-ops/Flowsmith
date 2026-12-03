# Flowsmith Documentation Hub

**Documentation baseline:** 2026-11-17  
**Application version:** 1.6.0  
**Source revision:** `4339430` (2026-11-16) plus documented uncommitted work  
**Status:** Current documentation index. Start here.

> This hub is the single entry point for Flowsmith documentation. It tells you
> which document is authoritative, which documents are current, which are
> generated, and which are retained only as historical audit evidence.

---

## 1. Direct answers

### Is the documentation complete?

**The core documentation package is complete for review as of 2026-11-17.**
It covers every current product area, the full user workflow, administration,
deployment, security, API surface, connectors, AI, and operations.

What was **not** complete on the previously promised delivery date was the
consolidated package: the documents existed in fragments, several counts were
stale, there was no master index, the API reference was hand-maintained and
partial, and the user manual did not cover the newer administration and
operations surfaces. Those gaps are now closed in this package.

### What is still missing?

The remaining documentation work is evidence and presentation, not missing
functional coverage:

| Remaining item | Why it is not closed | Effort |
|---|---|---|
| Historical-document clean-up | Older audits still contain superseded counts and conditional-go language | 0.5 day |
| Manual accessibility review | Automated axe/keyboard checks pass; screen-reader and full tab-order review remain | 1-2 days, human review |

### Where is the current work status?

Read [`PROJECT_STATUS_2026-11-23.md`](PROJECT_STATUS_2026-11-23.md). It is the
authoritative status report as of this date. The earlier
[`PROJECT_STATUS_2026-11-17.md`](PROJECT_STATUS_2026-11-17.md) and
[`FLOWSMITH_PROJECT_STATUS_2026-10-28.md`](FLOWSMITH_PROJECT_STATUS_2026-10-28.md)
are retained as history and are superseded.

For the launch gate list, read
[`LAUNCH_READINESS_CHECKLIST.md`](LAUNCH_READINESS_CHECKLIST.md). For the
documentation verification evidence, read
[`DOCUMENTATION_VERIFICATION_2026-11-18.md`](DOCUMENTATION_VERIFICATION_2026-11-18.md).
For the client-ready reply and demo plan, read
[`CLIENT_REPLY_2026-11-17.md`](CLIENT_REPLY_2026-11-17.md) and
[`DEMO_PLAN_2026-11-17.md`](DEMO_PLAN_2026-11-17.md).

---

## 2. Reading paths by role

| Reader | Read in this order |
|---|---|
| **Business sponsor / client** | [Project status](PROJECT_STATUS_2026-11-23.md) -> [Launch checklist](LAUNCH_READINESS_CHECKLIST.md) -> [Demo plan](DEMO_PLAN_2026-11-17.md) -> [User manual](../USER_MANUAL.md) chapters 1-6 |
| **End user / builder** | [User manual](../USER_MANUAL.md) -> [Triggers](TRIGGERS.md) -> [Templates](TEMPLATES.md) -> [Expression and execution sections](EXECUTION_ENGINE.md) |
| **Platform administrator** | [Administrator guide](ADMINISTRATOR_GUIDE.md) -> [Deployment](DEPLOYMENT.md) -> [Security model](SECURITY_MODEL.md) -> [Observability](OBSERVABILITY.md) |
| **Developer** | [Architecture](ARCHITECTURE.md) -> [Orchestration runtime](ORCHESTRATION_RUNTIME.md) -> [Execution engine](EXECUTION_ENGINE.md) -> [API guide](API_GUIDE.md) -> [Generated API reference](API_REFERENCE.md) -> [Database guide](DATABASE_GUIDE.md) |
| **Connector author** | [Connector platform](CONNECTOR_PLATFORM.md) -> [Connector status](CONNECTOR_STATUS.md) -> [Native trigger runtime](TRIGGER_RUNTIME.md) -> [Connector packs](CONNECTOR_PACKS.md) -> [Generated API reference](API_REFERENCE.md) |
| **AI / automation engineer** | [Agents and RAG](AGENTS.md) -> [AI governance](AI_GOVERNANCE.md) -> [MCP sandbox runbook](MCP_SANDBOX_DEPLOYMENT.md) -> [Orchestration runtime](ORCHESTRATION_RUNTIME.md) |
| **Security reviewer** | [Security model](SECURITY_MODEL.md) -> [Security guide](SECURITY_GUIDE.md) -> [Identity docs](#8-identity-and-access-documents) -> [Project status risk register](PROJECT_STATUS_2026-11-23.md#4-remaining-launch-gates) |
| **SRE / on-call** | [Administrator guide](ADMINISTRATOR_GUIDE.md) -> [Deployment](DEPLOYMENT.md) -> [Observability](OBSERVABILITY.md) -> [Logs and monitoring operations](LOGS_MONITORING_OPERATIONS.md) -> [MCP sandbox deployment](MCP_SANDBOX_DEPLOYMENT.md) |

---

## 3. Source-of-truth map

When documents disagree, these sources win.

| Fact | Authoritative source | Value on 2026-11-17 |
|---|---|---|
| Connector populations | [`CONNECTOR_STATUS.md`](CONNECTOR_STATUS.md), produced by `backend/scripts/connector_status.py` | 527 registered names: 309 native, 212 native aliases, 0 generated, 1 internal catalog-only, 5 deprecated; 303 discovery entries; 1,847 declared operations |
| Runtime node keys | Connector status output and connector manifest gate | 188 node keys |
| Built-in templates | [`TEMPLATES.md`](TEMPLATES.md), verified by import | 330 total: 322 connector-backed (92 starter + 30 curated + 200 generated) + 8 generic platform templates |
| API surface | [`API_REFERENCE.md`](API_REFERENCE.md) and [`openapi.json`](openapi.json), generated from `app.main:app` | 245 paths, 302 operations, 96 schemas |
| Database schema | Alembic head and `backend/scripts/check_schema_parity.py` | 58 tables, head `d5e6f7a8b9c0` |
| Application version | `VERSION` and `/api/health` | 1.6.0 |
| Current release status | [`PROJECT_STATUS_2026-11-23.md`](PROJECT_STATUS_2026-11-23.md) | Engineering evidence green; external and commercial gates open |
| Current release evidence | [`RELEASE_EVIDENCE_2026-11-23.md`](RELEASE_EVIDENCE_2026-11-23.md) | Commands and results for this candidate |
| Vendor acceptance reports | [`ACCEPTANCE_LIVE_SALESFORCE.md`](ACCEPTANCE_LIVE_SALESFORCE.md), [`ACCEPTANCE_LIVE_HUBSPOT.md`](ACCEPTANCE_LIVE_HUBSPOT.md), [`ACCEPTANCE_HUBSPOT_OAUTH.md`](ACCEPTANCE_HUBSPOT_OAUTH.md) | 10/10 live tests for both connectors; Salesforce revalidated 2026-12-02; HubSpot OAuth contact sync verified 2026-11-25 |
| Current documentation package | This hub | Core package complete; evidence debt listed in section 7 |

**Rule:** do not cite a connector or template count from a document dated before
2026-11-17 unless this hub marks it as current. Several historical audits still
contain the old 76/435 connector numbers and the old 330-template composition
claim (130 curated + 200 generated). The current total is also 330, but the
composition is 322 connector-backed + 8 generic.

---

## 4. Completeness matrix

State definitions:

- **Current**: reviewed against the 2026-11-17 tree; no known material gap.
- **Current with caveat**: content is accurate, but external evidence or an
  environment-specific validation is still pending.
- **Generated**: produced from code; cannot silently drift from the route or
  connector table.
- **Historical**: retained for audit trail; not current certification.

| Area | Canonical document | State | Evidence | Remaining gap |
|---|---|---|---|---|
| Product overview and quick start | [`README.md`](../README.md) | Current | Counts reconciled; Docker/Helm/dev instructions reviewed | None material |
| End-user manual | [`USER_MANUAL.md`](../USER_MANUAL.md) | Current with caveat | 20 original chapters plus current-release addendum | Screenshots and clips pending |
| Administration guide | [`ADMINISTRATOR_GUIDE.md`](ADMINISTRATOR_GUIDE.md) | Current with caveat | Covers deploy, identity, credentials, connectors, backup, upgrade, runbooks | Staging boot/rollback validated; secret backend and accessibility evidence pending |
| Architecture | [`ARCHITECTURE.md`](ARCHITECTURE.md) | Current | Baseline architecture; linked to ADRs | New orchestration details live in the dedicated runtime document |
| Orchestration runtime | [`ORCHESTRATION_RUNTIME.md`](ORCHESTRATION_RUNTIME.md) | Current | Run coordinator, state machine, checkpoints, approvals, outbox, MCP sandbox | Production soak evidence still a launch gate |
| Execution engine | [`EXECUTION_ENGINE.md`](EXECUTION_ENGINE.md) | Current | DAG, suspension, retry, traces | Per-record trace behavior documented in user manual and status |
| API guide | [`API_GUIDE.md`](API_GUIDE.md) | Current | Auth, envelopes, websockets, pagination | Complete route inventory now generated separately |
| Generated API reference | [`API_REFERENCE.md`](API_REFERENCE.md), [`openapi.json`](openapi.json) | Generated | 245 paths / 302 operations / 96 schemas | OpenAPI does not fully encode dependency-based auth |
| Database guide | [`DATABASE_GUIDE.md`](DATABASE_GUIDE.md) | Current | 58 tables, schema parity passed | None material |
| Connector status | [`CONNECTOR_STATUS.md`](CONNECTOR_STATUS.md) | Current | Script output on 2026-11-17: 201/17/311 | Live certification is partial; catalog-only entries require `endpoint_url` |
| Connector platform and SDK | [`CONNECTOR_PLATFORM.md`](CONNECTOR_PLATFORM.md) | Current | Framework v2, operations, auth, certification tiers | Live vendor evidence pending |
| Connector packs | [`CONNECTOR_PACKS.md`](CONNECTOR_PACKS.md) | Current | Signed manifests, dependencies, upgrade/uninstall | Hosted registry and external pack catalog are roadmap items |
| Triggers | [`TRIGGERS.md`](TRIGGERS.md) | Current | Webhook, schedule, provider presets, polling, forms, chat | Remaining top-20 polling subscriptions and live tenant verification |
| Templates | [`TEMPLATES.md`](TEMPLATES.md) | Current | 330 templates verified by import: 322 connector-backed + 8 generic | More curated industry depth is roadmap work |
| AI agents and RAG | [`AGENTS.md`](AGENTS.md) | Current | Providers, ReAct loop, six-tier memory, RAG, MCP | Live provider testing depends on customer credentials |
| AI governance | [`AI_GOVERNANCE.md`](AI_GOVERNANCE.md) | Current | Data handling, tool policy, human approval, audit | No third-party attestation claimed |
| Security model | [`SECURITY_MODEL.md`](SECURITY_MODEL.md) | Current | Threat model, vault, SSRF, sandbox, tenancy, audit | Residual risks tracked in status report |
| Per-user hardening and global-readiness | [`SECURITY_HARDENING_2026-11-26.md`](SECURITY_HARDENING_2026-11-26.md) | Current | Account isolation, quotas, encrypted exports, operator safeguards, residual risks | Database-level isolation and external certification remain |
| Data map and retention | [`COMPLIANCE_DATA_MAP.md`](COMPLIANCE_DATA_MAP.md) | Draft | Data categories, storage, retention defaults, subprocessors, subject-rights gaps | Counsel/DPA/privacy sign-off pending |
| Release gap register | [`RELEASE_GAP_REGISTER_2026-11-27.md`](RELEASE_GAP_REGISTER_2026-11-27.md) | Current | Completed internal gaps vs dedicated-phase and external items | RLS, erasure, long soak, off-host DR, certifications |
| Cloud storage handoff | [`CLOUD_STORAGE_CONFIGURATION.md`](CLOUD_STORAGE_CONFIGURATION.md) | Current | Block volumes, S3 backup bucket, IAM/lifecycle, connector credentials, IT checklist | S3 app backend is not implemented; workflow S3 connector is |
| Global production deployment | [`GLOBAL_DEPLOYMENT.md`](GLOBAL_DEPLOYMENT.md) and [`values-production-global.yaml`](../deploy/helm/flowsmith/values-production-global.yaml) | Current | Multi-AZ Kubernetes, 3 API / 8 workers, managed PostgreSQL/Redis, RWX data, CDN/WAF | Single primary region; 10k simultaneous needs a different architecture |
| IT handoff mail | [`IT_CONFIGURATION_MAIL.md`](IT_CONFIGURATION_MAIL.md) | Current | Ready-to-send configuration mail: storage, AI gateway, capacity, validation | Replace placeholders and attachments' secret values |
| Local setup | [`LOCAL_SETUP.md`](LOCAL_SETUP.md) | Current | Full Windows `.bat` and Docker setup, env, AI, troubleshooting | Do not share `.env`, `.venv`, or `node_modules` |
| 502 troubleshooting | [`HTTP_502_TROUBLESHOOTING.md`](HTTP_502_TROUBLESHOOTING.md) | Current | Diagnose nginx vs app restarts, OOM, reload mode, upstream/network | Needs server nginx/app logs for exact event |
| Security guide | [`SECURITY_GUIDE.md`](SECURITY_GUIDE.md) | Current | Operational security guidance | Must be read with current risk register |
| Identity and access | [`SAML.md`](SAML.md), [`LDAP.md`](LDAP.md), [`SCIM.md`](SCIM.md), [`MFA.md`](MFA.md), [`WEBAUTHN.md`](WEBAUTHN.md) | Current | Feature-specific setup and validation behavior | SSO/SAML uses browser-bound exchange; Redis required |
| Deployment | [`DEPLOYMENT.md`](DEPLOYMENT.md) | Current with caveat | Compose, TLS, hardening, key rotation, backup, incident playbook | Production-mode boot and rollback passed; staging acceptance still pending |
| Deployment pipeline | [`DEPLOYMENT_PIPELINE.md`](DEPLOYMENT_PIPELINE.md) | Current | CI/CD, environments, release flow | Helm lint/render/kubeconform passed; in-cluster deploy pending |
| Observability | [`OBSERVABILITY.md`](OBSERVABILITY.md) | Current | Metrics, traces, logs, health, alerting; `METRICS_TOKEN` scraper auth and 5 alert rules | Live Prometheus/Grafana scrape validation still running |
| Accessibility | [`ACCESSIBILITY_2026-11-23.md`](ACCESSIBILITY_2026-11-23.md) | In progress | Axe and keyboard-focus checks; 0 critical/serious violations | Manual screen-reader/tab-order review pending |
| Logs and monitoring | [`LOGS_MONITORING_API.md`](LOGS_MONITORING_API.md), [`LOGS_MONITORING_ARCHITECTURE.md`](LOGS_MONITORING_ARCHITECTURE.md), [`LOGS_MONITORING_OPERATIONS.md`](LOGS_MONITORING_OPERATIONS.md), [`LOGS_MONITORING_SECURITY.md`](LOGS_MONITORING_SECURITY.md), [`LOGS_MONITORING_TESTING.md`](LOGS_MONITORING_TESTING.md) | Current | Full five-part documentation set | None material |
| MCP sandbox | [`MCP_SANDBOX_DEPLOYMENT.md`](MCP_SANDBOX_DEPLOYMENT.md) | Current | Defaults, Docker posture, orphan reaper, preflight | Docker-mode deployment evidence pending |
| Release status | [`PROJECT_STATUS_2026-11-23.md`](PROJECT_STATUS_2026-11-23.md) | Current | Security/deployment gates closed; evidence register | Updated as gates close |
| Release evidence | [`RELEASE_EVIDENCE_2026-11-23.md`](RELEASE_EVIDENCE_2026-11-23.md) | Current | Commands and results for this candidate | Backend/E2E and image rows pending |
| Capacity sizing | [`CAPACITY_SIZING_2026-11-23.md`](CAPACITY_SIZING_2026-11-23.md) | Current | Single-host topology, launch assumption, scale triggers | Client volume confirmation pending |
| Secret management | [`SECRET_MANAGER.md`](SECRET_MANAGER.md) | Current guidance | Required secrets, rotation, Compose/Kubernetes patterns, `<NAME>_FILE` loading | External manager deployment remains D10 |
| HubSpot token rotation | [`HUBSPOT_TOKEN_ROTATION.md`](HUBSPOT_TOKEN_ROTATION.md) | Action required | Replacement credential, verification, revocation, evidence | Portal access required |
| HubSpot setup guide | [`HUBSPOT_SETUP.md`](HUBSPOT_SETUP.md) | Current | OAuth 2.0 and service-key steps, required/optional scopes, official HubSpot links | Verified 2026-12-01 |
| Credential setup coverage | [`CREDENTIAL_SETUP_GUIDES.md`](CREDENTIAL_SETUP_GUIDES.md) | Current | 305 types: 8 provider-specific guides + 297 generic auth/field checklists | Generic checklists are not labelled as vendor-verified |
| Connector credential requirements | [`CONNECTORS_REQUIRING_CREDENTIALS.md`](CONNECTORS_REQUIRING_CREDENTIALS.md) | Current | 303 visible connectors: 285 require a credential, 18 are public/no-auth; per-connector CSV | Authentication is shown at the top of Parameters |
| Connector/credential sync audit | [`CONNECTOR_CREDENTIAL_SYNC_AUDIT_2026-12-02.md`](CONNECTOR_CREDENTIAL_SYNC_AUDIT_2026-12-02.md) | Current | 527 definitions / 303 visible / 305 credential types; 0 orphans or missing; 3/5 stored credentials valid; 15/16 public live | Two Salesforce grants and CoinGecko key remain |
| Connector/credential test report | [`CONNECTOR_CREDENTIAL_TEST_REPORT_2026-12-01.md`](CONNECTOR_CREDENTIAL_TEST_REPORT_2026-12-01.md) | Current | 93 mock/contract passed; 15 public live PASS; HubSpot, Salesforce, and local Ollama live PASS; Salesforce full harness 10/10 + read-only 6/6 + write 7/7; two older Salesforce credentials need reauthorization | Live enterprise failures are credential/reconnect issues, not hidden |
| Soak / load test | [`SOAK_TEST_2026-12-02.md`](SOAK_TEST_2026-12-02.md) | Current | 1,800 runs at 1/s for 30 min; 0 errors; p95 2,225 ms; no restarts/OOM | Local single-host topology only |
| Full backend regression | [`FULL_REGRESSION_2026-12-03.md`](FULL_REGRESSION_2026-12-03.md) | Current | **5,654 passed / 8 skipped / 0 failed** (1:21:59); timing 251; DR/docker 6; targeted 93+22+47 | Fast suite excludes timing/live/docker by design |
| Support model | [`SUPPORT_MODEL.md`](SUPPORT_MODEL.md) | Proposed | Channels, P1–P4 severities, response/restore targets, escalation, exclusions | Client approval and contact details pending |
| Privacy / DPA checklist | [`PRIVACY_DPA_CHECKLIST.md`](PRIVACY_DPA_CHECKLIST.md) | Proposed | Data categories, residency, retention, subprocessors, AI terms, deletion | Legal review and signed DPA pending |
| Documentation verification | [`DOCUMENTATION_VERIFICATION_2026-11-18.md`](DOCUMENTATION_VERIFICATION_2026-11-18.md) | Historical | Coverage, link, anchor, count, and file-reference checks | Superseded by the 2026-11-23 status/evidence |
| Launch gates | [`LAUNCH_READINESS_CHECKLIST.md`](LAUNCH_READINESS_CHECKLIST.md) | Current | Gate-by-gate acceptance criteria | Live vendor, accessibility, and commercial gates open |
| Demo | [`DEMO_PLAN_2026-11-17.md`](DEMO_PLAN_2026-11-17.md) | Current | Agenda, script, preflight, fallback | Demo tenant data must be prepared before the session |
| Historical audits | [`docs/audit/`](audit/), [`FLOWSMITH_PROJECT_STATUS_2026-10-28.md`](FLOWSMITH_PROJECT_STATUS_2026-10-28.md), [`FLOWSMITH_GAP_ANALYSIS.md`](archive/FLOWSMITH_GAP_ANALYSIS.md) | Historical | Retained for traceability | Do not cite as current certification |

---

## 5. Documentation inventory

### 5.1 Product, status, and delivery

| Document | Purpose |
|---|---|
| [`../README.md`](../README.md) | Product overview, quick start, project structure |
| [`PROJECT_STATUS_2026-11-23.md`](PROJECT_STATUS_2026-11-23.md) | Authoritative technical status, evidence, remaining gates |
| [`PROJECT_STATUS_DIRECTOR_2026-11-18.md`](PROJECT_STATUS_DIRECTOR_2026-11-18.md) | Plain-language executive status for director review |
| [`DOCUMENTATION_VERIFICATION_2026-11-18.md`](DOCUMENTATION_VERIFICATION_2026-11-18.md) | End-to-end documentation verification: coverage, links, counts, residual unverified claims |
| [`LAUNCH_READINESS_CHECKLIST.md`](LAUNCH_READINESS_CHECKLIST.md) | Launch gate register with acceptance criteria and estimates |
| [`CLIENT_REPLY_2026-11-17.md`](CLIENT_REPLY_2026-11-17.md) | Client-ready status reply and meeting request |
| [`DEMO_PLAN_2026-11-17.md`](DEMO_PLAN_2026-11-17.md) | Demo agenda, click path, fallback plan |
| [`../CHANGELOG.md`](../CHANGELOG.md) | Release history and unreleased changes |
| [`ROADMAP.md`](ROADMAP.md) | Forward-looking product initiatives |
| [`PRODUCT_REQUIREMENTS_DOCUMENT.md`](PRODUCT_REQUIREMENTS_DOCUMENT.md) | Product requirements and scope (historical snapshot; current status in the status report) |
| [`COMPETITIVE_CAPABILITY_MATRIX.md`](COMPETITIVE_CAPABILITY_MATRIX.md) | Competitive positioning; read with the connector status caveat |

### 5.2 User and administrator

| Document | Purpose |
|---|---|
| [`../USER_MANUAL.md`](../USER_MANUAL.md) | End-to-end user manual for builders and operators |
| [`ADMINISTRATOR_GUIDE.md`](ADMINISTRATOR_GUIDE.md) | Deployment, identity, credentials, connectors, backup, upgrades, runbooks |
| [`TRIGGERS.md`](TRIGGERS.md) | Trigger catalog and behavior |
| [`TEMPLATES.md`](TEMPLATES.md) | Template catalog and validation |
| [`CONNECTOR_PACKS.md`](CONNECTOR_PACKS.md) | Installing and managing connector packs |
| [`SAML.md`](SAML.md), [`LDAP.md`](LDAP.md), [`SCIM.md`](SCIM.md), [`MFA.md`](MFA.md), [`WEBAUTHN.md`](WEBAUTHN.md) | Identity setup and behavior |

### 5.3 Architecture and engineering

| Document | Purpose |
|---|---|
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | System architecture |
| [`ORCHESTRATION_RUNTIME.md`](ORCHESTRATION_RUNTIME.md) | Current run coordinator, state machine, approvals, outbox, MCP runtime |
| [`EXECUTION_ENGINE.md`](EXECUTION_ENGINE.md) | DAG execution, suspension, retries, expressions |
| [`DATABASE_GUIDE.md`](DATABASE_GUIDE.md) | Schema, migrations, indexes, retention |
| [`API_GUIDE.md`](API_GUIDE.md) | API conventions, auth, websockets, pagination |
| [`API_REFERENCE.md`](API_REFERENCE.md) | Generated route inventory for all 302 operations |
| [`openapi.json`](openapi.json) | Machine-readable OpenAPI schema |
| [`CODE_STYLE_GUIDE.md`](CODE_STYLE_GUIDE.md) | Engineering conventions |
| [`DESIGN_SYSTEM.md`](DESIGN_SYSTEM.md) | UI design system |
| [`adr/README.md`](adr/README.md) | Architecture decision records |
| [`TECHNOLOGY_STACK.md`](TECHNOLOGY_STACK.md) | Technology and dependency overview |
| [`REPOSITORY_LAYER_PLAN.md`](REPOSITORY_LAYER_PLAN.md) | Repository-layer migration plan |
| [`PHASE_3_TARGET_ARCHITECTURE.md`](PHASE_3_TARGET_ARCHITECTURE.md) | Target architecture and migration design |

### 5.4 Connectors, AI, security, and operations

| Document | Purpose |
|---|---|
| [`CONNECTOR_STATUS.md`](CONNECTOR_STATUS.md) | Authoritative connector counts and scope |
| [`CONNECTOR_PLATFORM.md`](CONNECTOR_PLATFORM.md) | Connector framework and SDK |
| [`CONNECTOR_ECOSYSTEM_AUDIT.md`](CONNECTOR_ECOSYSTEM_AUDIT.md) | Ecosystem capability inventory |
| [`CONNECTOR_ECOSYSTEM_PLAN.md`](CONNECTOR_ECOSYSTEM_PLAN.md) | Expansion plan |
| [`AGENTS.md`](AGENTS.md) | Agent runtime, memory, RAG, MCP |
| [`AI_GOVERNANCE.md`](AI_GOVERNANCE.md) | AI safety and governance |
| [`SECURITY_MODEL.md`](SECURITY_MODEL.md) | Threat model and controls |
| [`SECURITY_GUIDE.md`](SECURITY_GUIDE.md) | Operational security guide |
| [`DEPLOYMENT.md`](DEPLOYMENT.md) | Production deployment and hardening |
| [`DEPLOYMENT_REQUIREMENTS.md`](DEPLOYMENT_REQUIREMENTS.md) | Sizing, prerequisites, requirements |
| [`DEPLOYMENT_PIPELINE.md`](DEPLOYMENT_PIPELINE.md) | CI/CD and release pipeline |
| [`OBSERVABILITY.md`](OBSERVABILITY.md) | Metrics, traces, logs, alerting |
| [`LOGS_MONITORING_API.md`](LOGS_MONITORING_API.md) | Logs and monitoring API |
| [`LOGS_MONITORING_ARCHITECTURE.md`](LOGS_MONITORING_ARCHITECTURE.md) | Telemetry architecture |
| [`LOGS_MONITORING_OPERATIONS.md`](LOGS_MONITORING_OPERATIONS.md) | Operations guide |
| [`LOGS_MONITORING_SECURITY.md`](LOGS_MONITORING_SECURITY.md) | Telemetry security |
| [`LOGS_MONITORING_TESTING.md`](LOGS_MONITORING_TESTING.md) | Telemetry verification |
| [`MCP_SANDBOX_DEPLOYMENT.md`](MCP_SANDBOX_DEPLOYMENT.md) | MCP sandbox deployment runbook |
| [`BENCHMARK.md`](BENCHMARK.md) | Execution benchmark methodology and results |

### 5.5 Worked examples

| Document | Purpose |
|---|---|
| [`SALESFORCE_TO_HUBSPOT_WORKFLOW.md`](SALESFORCE_TO_HUBSPOT_WORKFLOW.md) | End-to-end CRM sync example |
| [`examples/README.md`](examples/README.md) | Importable example workflows |

### 5.6 Historical and audit documents

The following are retained for traceability. They are **not** current release
certification and must not be quoted as such:

- [`docs/audit/`](audit/) - all files in this directory are dated audit
  artifacts from October 2026.
- [`FLOWSMITH_PROJECT_STATUS_2026-10-28.md`](FLOWSMITH_PROJECT_STATUS_2026-10-28.md)
  and its email version.
- [`archive/FLOWSMITH_GAP_ANALYSIS.md`](archive/FLOWSMITH_GAP_ANALYSIS.md)
- [`archive/AUDIT_REPORT_2026-10-22.md`](archive/AUDIT_REPORT_2026-10-22.md)
- [`PRODUCTION_READINESS.md`](PRODUCTION_READINESS.md)
- [`PRODUCTION_READINESS_AUDIT_REPORT.md`](PRODUCTION_READINESS_AUDIT_REPORT.md)
- [`PRODUCT_REQUIREMENTS_DOCUMENT.md`](PRODUCT_REQUIREMENTS_DOCUMENT.md)
- [`CONNECTOR_FINAL_REPORT.md`](CONNECTOR_FINAL_REPORT.md)
- [`CONNECTOR_LICENSE_RISK_REPORT.md`](CONNECTOR_LICENSE_RISK_REPORT.md)
- [`PHASE_1_TECHNICAL_OVERVIEW.md`](PHASE_1_TECHNICAL_OVERVIEW.md),
  [`PHASE_2_TECHNICAL_ASSESSMENT.md`](PHASE_2_TECHNICAL_ASSESSMENT.md), and
  [`PHASE_2_REMEDIATION.md`](PHASE_2_REMEDIATION.md)

> Several historical audits contain "CONDITIONAL GO" or "zero blockers"
> language. The current status is in
> [`PROJECT_STATUS_2026-11-23.md`](PROJECT_STATUS_2026-11-23.md) and includes
> open live-vendor, accessibility, secret-manager, and commercial gates. Do not
> present the historical verdict as the current release decision.

---

## 6. Documentation quality checks performed on 2026-11-17

| Check | Result |
|---|---|
| Markdown inventory under `docs/` | 151 files, approximately 239,000 words |
| Root-level product documents | 14 Markdown files |
| Relative-link check | 0 broken links/anchors in product docs; 1 known unrelated exception in `GSD-STYLE.md` |
| API route coverage | 245 paths / 302 operations generated from code |
| Connector count reconciliation | 527 registered / 303 discovery / 309 native / 212 native aliases / 0 generated / 1 internal catalog-only / 5 deprecated |
| Template count reconciliation | 330 total / 322 connector-backed / 8 generic |
| Schema parity | Passed: 58 tables, head `d5e6f7a8b9c0` |
| Frontend verification | 536 tests across 61 files passed; lint and production build passed |
| Backend lint | Ruff passed |
| SQLite queue portability | 3 passed: FIFO/exclusive claim, stale requeue, future-retry eligibility |
| Architecture boundaries | Passed: no domain module imports `app.api` |
| Runtime health | `/api/health` 200 (1.6.0); `/api/readyz` 200 with PostgreSQL, schema head, and Redis OK |

Recheck on 2026-11-23:

| Check | Result |
|---|---|
| Frontend unit tests, lint, build | 535 tests / 61 files passed; lint and production build passed |
| Backend static checks | Ruff passed; Pyright 0 errors |
| Dependency audits | `pip-audit` 0 vulnerabilities; `npm audit` 0 vulnerabilities |
| Focused security suites | 60 passed (SSO, SAML, safe-HTTP DNS pinning, SSH host keys) |
| Backend fast pass | 4,113 passed / 8 skipped / 0 failed on the isolated test DB |
| Backend timing pass | 246 passed / 0 failed |
| Browser E2E | 66 passed / 0 failed with one worker |
| Production-mode staging boot | App and worker healthy; schema head, Redis, and outbox relay OK on `127.0.0.1:18000` |
| Migration rollback | Downgrade one revision and upgrade back to head passed |

This establishes that the documentation set is internally referenced and that
the key counts are reproducible. It does not replace live vendor evidence or a
line-by-line product audit.

---

## 7. Known documentation debt

1. **Screenshots and video walkthroughs** - the user manual is text-first. A
   screenshot pass for the canvas, node editor, executions, approvals,
   credentials, AI Studio, and monitoring is still pending.
2. **Live vendor evidence** - the Salesforce acceptance rerun reaches Salesforce
   but is blocked on an expired sandbox token, and the HubSpot acceptance run
   reports a 403 for custom schema discovery. Those results are deliberately kept
   visible; they must be replaced with passing evidence before launch claims.
3. **Historical-document banners** - old audits contain superseded counts. This
   hub marks them historical, but a mechanical clean-up pass is still advisable.
4. **In-app Help** - `frontend/src/pages/HelpPage.jsx` links to product screens
   and keyboard shortcuts but does not render the full user manual. A docs
   drawer or documentation URL should be wired before launch.
5. **Accessibility and localisation** - the current manual is English-only and
   has not been audited against WCAG 2.2 AA. The gap analysis lists accessibility
   remediation as an open P1 item.
6. **Environment-specific runbooks** - staging and production values, DNS, TLS,
   and secret-manager mappings must be filled in for the target deployment.

---

## 8. Identity and access documents

| Document | Scope |
|---|---|
| [`SAML.md`](SAML.md) | SAML 2.0 service-provider configuration and validation |
| [`LDAP.md`](LDAP.md) | LDAP/Active Directory authentication and group mapping |
| [`SCIM.md`](SCIM.md) | SCIM 2.0 user and group provisioning |
| [`MFA.md`](MFA.md) | TOTP MFA, recovery codes, organization policy |
| [`WEBAUTHN.md`](WEBAUTHN.md) | Passkey registration and login |

Identity exchange: SSO and SAML callbacks use a short-lived, single-use,
browser-bound exchange code; the session JWT is never placed in a URL. Redis is
required for the exchange store.

---

## 9. Maintenance rules

1. **Update the source of truth first.** Connector counts come from
   `backend/scripts/connector_status.py`; templates from `TEMPLATES.md` and the
   import check; API from `scripts/generate_api_reference.py`; schema from
   Alembic and `check_schema_parity.py`.
2. **Never hand-edit generated files.** Regenerate them:
   ```powershell
   .\.venv\Scripts\python.exe scripts\generate_api_reference.py
   .\.venv\Scripts\python.exe backend\scripts\connector_status.py
   .\.venv\Scripts\python.exe scripts\check_docs.py
   ```
3. **Mark superseded documents.** Add a status banner with a date and link to
   the current status instead of deleting audit history.
4. **Review cadence.** Update the project status on every release candidate and
   at least monthly. Update the user manual when navigation, permissions, or
   workflow behavior changes.
5. **Evidence rule.** A passing test suite is not a line-by-line audit. A
   catalog entry is not a live-certified connector. A diagnostic probe is not a
   vendor certification. The status report must keep those distinctions.

---

## 10. Document ownership

| Area | Owner |
|---|---|
| Product status and client communication | Engineering lead / delivery owner |
| User manual and administrator guide | Product and platform engineering |
| Architecture, orchestration, API, database | Backend engineering |
| Frontend design and accessibility | Frontend engineering |
| Security model and identity | Security engineering |
| Deployment, observability, runbooks | SRE / platform operations |
| Connector status and certification | Connector platform team |

For corrections, open an issue or update the canonical document directly and
note the date in this hub.
