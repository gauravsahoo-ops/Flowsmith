# Flowsmith Launch Readiness Checklist

**Baseline:** 2026-11-17  
**Application:** 1.6.0 plus post-release work (HEAD `4339430` plus documented working-tree changes)  
**Purpose:** The single gate register for a limited, self-hosted production launch.  
**Companion:** [Project status](PROJECT_STATUS_2026-11-17.md) · [Documentation hub](README.md)

---

## 1. Launch definition

This checklist targets a **limited self-hosted production launch** of the core
platform:

- visual workflow builder and execution engine;
- native/generated connectors with contract tests;
- AI Studio, agents, RAG, and MCP tool runtime;
- enterprise identity, RBAC, audit, and encrypted credentials;
- Docker Compose and Helm deployment paths;
- monitoring, backup, and documented operations.

It does **not** certify:

- a hosted multi-tenant SaaS;
- a public connector marketplace;
- multi-region active-active failover;
- live vendor certification for every connector;
- formal SOC 2 / HIPAA attestation.

## 2. Status legend

| Status | Meaning |
|---|---|
| **DONE** | Implemented and verified with evidence in the current cycle |
| **IN PROGRESS** | Implementation or evidence exists but is not closed |
| **OPEN** | Not started or no current evidence |
| **BLOCKED** | Requires an external credential, environment, or decision |
| **DEFERRED** | Explicitly out of scope for this launch; documented as roadmap |

## 3. Progress summary

> The summary counts are maintained by hand at the bottom of this file. Update
> them whenever a gate changes state.

| Category | Total | Done | In progress | Open | Blocked | Deferred |
|---|---:|---:|---:|---:|---:|---:|
| A. Product and architecture | 12 | 9 | 0 | 0 | 1 | 2 |
| B. Security and compliance | 11 | 9 | 1 | 1 | 0 | 0 |
| C. Quality and reliability | 12 | 10 | 1 | 0 | 0 | 1 |
| D. Deployment and operations | 10 | 10 | 0 | 0 | 0 | 0 |
| E. Connectors and vendors | 6 | 5 | 0 | 1 | 0 | 0 |
| F. Documentation and enablement | 10 | 10 | 0 | 0 | 0 | 0 |
| G. Commercial and legal | 5 | 1 | 4 | 0 | 0 | 0 |
| H. Demo and client communication | 4 | 3 | 0 | 1 | 0 | 0 |
| **Total** | **70** | **57** | **6** | **3** | **1** | **3** |

**Read this summary honestly:** 57 gates are closed, 6 are actively in progress,
3 are open, 1 is blocked on an external credential/environment, and 3 are
deferred. Backend fast/timing, E2E, recovery, monitoring, MCP Docker sandbox,
connector-pack signing, capacity, secret-file loading, in-app manual,
screenshots/video, Helm in-cluster, Vault Agent secret injection, automated
accessibility, live Salesforce and HubSpot acceptance, Salesforce/HubSpot OAuth,
and demo data are closed. Remaining work is concentrated in HubSpot portal token
rotation (B5), production Vault hardening, the manual screen-reader review,
independent pen/WCAG review, provider webhook verification (E4), support/privacy
approval, commercial sign-off, and the client meeting.

---

## 4. Gate register

### A. Product and architecture

| ID | Gate | Status | Evidence / acceptance criteria | Owner | Effort |
|---|---|---|---|---|---|
| A1 | Visual workflow builder, DAG execution, branching, loops, sub-workflows | **DONE** | Engine and frontend tests; user manual chapters 3-7 | Backend/Frontend | - |
| A2 | Triggers: webhook, schedule, form, chat, provider presets, polling, error | **DONE** | `docs/TRIGGERS.md`; trigger tests | Backend | - |
| A3 | Connector registry and contract-tested native connectors | **DONE** | 309 native / 212 aliases / 0 generated / 1 internal catalog-only / 5 deprecated; 0 vendor candidates; `CONNECTOR_STATUS.md` | Connector platform | - |
| A4 | AI Studio, agent loop, RAG, six-tier memory, built-in provider | **DONE** | `AGENTS.md`; AI tests | AI engineering | - |
| A5 | Enterprise identity: SAML, OIDC, LDAP, SCIM, MFA, passkeys | **DONE** | Identity docs and focused tests; SSO/SAML exchange hardened in B2 | Security | - |
| A6 | Durable approvals with quorum and separation of duties | **DONE** | `approvals` service/model; focused tests | Backend | - |
| A7 | Orchestration runtime: coordinator, state machine, checkpoints, cancellation, finalizer | **DONE** | `ORCHESTRATION_RUNTIME.md`; architecture boundary check | Backend | Production soak still needed |
| A8 | Transactional outbox and relay | **DONE** | Outbox model/service/tests; production-mode staging boot with `OUTBOX_RELAY_ENABLED=true` reports `outbox_relay: ok` | Backend/SRE | - |
| A9 | MCP server registry, tool gateway, Docker sandbox | **DONE** | Registry/policy/sandbox tests; live Docker stdio round-trip passed against `python:3.12-slim` with `network=none`, non-root, and no host socket (1 passed, 2m20s) | AI/Platform | - |
| A10 | Public connector marketplace and registry service | **DEFERRED** | Admin connector packs exist; no hosted registry/moderation | Product | Post-launch |
| A11 | Multi-region active-active and geo-failover | **DEFERRED** | Single-host benchmark only | SRE | Roadmap |
| A12 | Connector live certification coverage | **BLOCKED** | Requires real vendor credentials and evidence | Connector platform | 3-5 days |

### B. Security and compliance

| ID | Gate | Status | Evidence / acceptance criteria | Owner | Effort |
|---|---|---|---|---|---|
| B1 | Credential vault, envelope encryption, key rotation | **DONE** | Vault code; full rotation script covers credentials, environments, MFA, workflow auth, provider webhooks, agent checkpoints, and exports; scratch DB drill verified 7/7 with the new key alone; `--apply` refuses single-key rings | Security | - |
| B2 | SSO/SAML browser-bound token exchange | **DONE** | Short-lived single-use exchange code + HttpOnly binding cookie; JWT never in URL; replay/unbound-code tests pass | Security | - |
| B3 | DNS-rebinding TOCTOU in SafeHTTPClient | **DONE** | Resolve once, validate all addresses, pin TCP connection to the validated IP; regression tests added | Security | - |
| B4 | SSH host keys, SMTP/IMAP CA policy | **DONE** | SSH unknown keys always rejected (`AutoAddPolicy` removed; legacy opt-in ignored); SMTP/IMAP retain system-verified TLS | Security | - |
| B5 | Secret hygiene and pre-commit scanning | **IN PROGRESS** | Tracked token removed; gitleaks pre-commit hook + allowlist added; local plaintext copies removed 2026-11-25. The app now uses OAuth credential `cred_46acda1082c1`; the shared PAK is no longer used by the app, but the PAK and the historical private-app token still need portal deactivation/rotation. Reconnected OAuth config is stored encrypted | Security/DevOps | - |
| B6 | Dependency and container vulnerability scan | **DONE** | `pip-audit` 0; `npm audit` 0; final image scan **0 critical / 0 high** (final 2026-11-30 rescan). The Playwright/pytest test tooling (including the bundled Node runtime that carried 10 high CVEs) is removed from the runtime image; `import app.main`, `/api/health`, and `/api/readyz` pass without it | Security | - |
| B7 | External penetration test or independent security review | **OPEN** | Internal scans now clean at high severity (`pip-audit` 0, `npm audit` 0, image 0 critical, `bandit` 0 high); independent external review/pen test not performed | Security | 3-5 days |
| B8 | Immutable audit trail and admin review | **DONE** | Audit events and Settings audit UI | Backend | - |
| B9 | Tenant isolation and view-only redaction regression | **DONE** | Focused suites; credential/OAuth review | Security | Re-run in B10 |
| B10 | MFA, passkeys, SCIM policy verification | **DONE** | Identity docs and tests | Security | - |
| B11 | Per-user tenant isolation for all account surfaces | **DONE** | Every authenticated account is its own tenant. Branding, audit, templates, connector packs, OpenAPI imports, and account exports are private to the signed-in user; organizations do not merge account settings. Connector packs use `u<id>_` namespacing so two accounts can install the same manifest independently, and workflow save/run rejects another account's connector key. MCP backups are now private, encrypted account exports (no whole-DB dump) with per-account quota/retention. Production operator account changes require MFA and are written to both the operator and affected-account audit trails. Full parallel backend fast suite: 4,113 passed / 8 skipped; 2 test-isolation failures fixed and rerun green. Focused: 87 AI/approval/RAG, 65 hardening (MCP/security/packs/OpenAPI), 52 adjacent (templates/env/AI/nodes/credentials), 34 branding/security/templates/MCP, 36 connector/openapi, 45 workflow/audit/MCP regression, 55 node/credential/AI catalog, 18 frontend AI + 13 settings. Live two-account checks on 2026-11-26 confirmed separate branding, user lists, audit, pack keys/lists, OpenAPI catalogs, node/credential metadata, workflow connector access, and exports. A separate 28/28 live feature check covered Shared with you, 12 MCP tools, Data Tables, AI Studio/Smith, and Canvas execution; an additional 21/21 cross-tenant abuse matrix (workflows, credentials, data tables) was denied with owner data intact, and a 100-run load test passed with 0 errors at p95 2.0s (a 300-run burst immediately after it hit the designed per-user 300 req/min limit). AI Studio/Smith are credential-only (no zero-LLM fallback; 422 without an LLM credential). Knowledge uses real `sentence-transformers` + `all-MiniLM-L6-v2` with startup preload: first post-restart ingest 0.20s (worst 1.71s), query 0.10s (worst 1.46s), similarity 0.6290. Migrations `b2c3d4e5f6a7` and `d5e6f7a8b9c0` add per-user branding, `generated_connectors`, and the emerald default brand (58 tables); `/api/readyz` schema ok | Security/Backend | - |

### C. Quality and reliability

| ID | Gate | Status | Evidence / acceptance criteria | Owner | Effort |
|---|---|---|---|---|---|
| C1 | Frontend unit tests, lint, production build | **DONE** | 535 tests / 61 files; oxlint clean; production build passed 2026-11-23 | Frontend | - |
| C2 | Backend lint and architecture boundaries | **DONE** | Ruff passed; `check_architecture.py` passed | Backend | - |
| C3 | Full backend regression suite on isolated test DB | **DONE** | Fast: **4,090 passed / 11 skipped / 0 failed** in 16:06; timing: **246 passed / 0 failed** in 3:42; disk-backed isolated DB + clean env | QA | - |
| C4 | Legacy API schema audit test failure | **DONE** | `test_api_endpoints_methods_and_response_schemas` passes on the isolated test database; prior 401 was fixture/ordering, not an auth regression | QA | - |
| C5 | Schema parity | **DONE** | 58 tables, head `d5e6f7a8b9c0` (per-user branding, generated-connector ownership, emerald default brand) | Backend | - |
| C6 | Single-host performance benchmark | **DONE** | `docs/BENCHMARK.md`: ~1.34M runs/day at 2 API / 5 workers, 100 concurrency | SRE | - |
| C7 | Multi-host failover proof | **DEFERRED** | Not required for single-host launch; roadmap | SRE | Post-launch |
| C8 | Disaster-recovery drill on current tree | **DONE** | Full drill passed: seed, dump, restore, damage, fresh restore, verify; credentials/workflows/users/executions intact; total 1.73s on the small dataset | SRE | - |
| C9 | Live Salesforce acceptance | **DONE** | 10/10 live tests pass on 2026-11-24 (auth, search/get, create, update, IF branches, auth pause, invalid input, history, worker). Fixed rotating-refresh-token persistence, 18-character IDs, the `waiting_auth` expectation, and per-run cleanup. Org storage was 0/5 MB from 2,893 `products__c` test records; an approved bulk delete plus SOAP recycle-bin purge freed all 5 MB; harness-created leads were cleaned up | QA/Connector | - |
| C10 | Live HubSpot acceptance | **DONE** | 10/10 full-stack tests pass on 2026-11-24: contacts read, standard+custom discovery, custom-object read, contact create/update/search, custom-record create/update/search, invalid-credential `waiting_auth` pause, and worker execution. Test contact and 2 custom records deleted; the disposable schema was removed after the run | Connector | - |
| C11 | Browser E2E on current build | **DONE** | Full suite **66 passed / 0 failed** (11.0m) on 2026-11-23; changed surfaces rechecked on 2026-11-24: graph execution 2/2, accessibility 3/3, system audit incl. manual 1/1 | QA | - |
| C12 | Accessibility audit (WCAG 2.2 AA) | **IN PROGRESS** | Automated suite **5/5**: axe 0 critical/serious on login + 9 authenticated surfaces; keyboard focus indicator verified; 8-step tab-order pass across all 9 surfaces; OpenAPI import modal focus trap + Escape verified (focus-escape defect fixed). Built image rechecked across 10 surfaces; `/approvals` SPA fallback defect fixed. Manual screen-reader walkthrough still pending | Frontend | 0.5 day (human) |

### D. Deployment and operations

| ID | Gate | Status | Evidence / acceptance criteria | Owner | Effort |
|---|---|---|---|---|---|
| D1 | Development Docker stack health | **DONE** | Rebuilt `mat-app`/`mat-worker` healthy; `/api/health` and `/api/readyz` ready with Postgres/schema/Redis/outbox on 2026-11-23 | SRE | - |
| D2 | Staging Compose rebuild and health | **DONE** | Production-mode staging stack built from current source; migrations applied; `rc-app`/`rc-worker` healthy; `/api/readyz` ready on `127.0.0.1:18000` | SRE | - |
| D3 | Production-mode config validation | **DONE** | Clean production env passes; default secrets and SSRF-bypass env are rejected; staging boot remains D2 | SRE | - |
| D4 | Helm and CI deployment execution | **DONE** | k3d in-cluster install: migration Job completed, app/worker 1/1, PostgreSQL/Redis 1/1; `/api/health` and `/api/readyz` green; chart lint/render/kubeconform already passed. Fixed the pre-install migration Job's ServiceAccount ordering bug | SRE | - |
| D5 | Migration and rollback rehearsal | **DONE** | Staging: `e7f8a9b0c1d2` downgraded to `c3d4e5f6a7b8`, upgraded back to head; readiness green after restart | SRE/DBA | - |
| D6 | Backup/restore drill with encryption key | **DONE** | Backup restored into isolated databases; damaged target repaired via fresh restore; credential decrypted with the configured key and hard-fails with a wrong key; RTO 0.26s restore / 0.30s repair on the drill dataset | SRE | - |
| D7 | Monitoring dashboards and alerts | **DONE** | Live validation: Prometheus scrapes `app:8000/api/metrics` as `up`, 5 alert rules loaded, Grafana dashboard `Flowsmith` loads with 7 panels; `METRICS_TOKEN` auth and queue gauges verified | SRE | - |
| D8 | Operations runbooks | **DONE** | `ADMINISTRATOR_GUIDE.md`, `DEPLOYMENT.md`, `LOGS_MONITORING_OPERATIONS.md` | SRE | Environment values pending |
| D9 | Capacity and sizing decision | **DONE** | Decision recorded in `docs/CAPACITY_SIZING_2026-11-23.md`: single host, 2 API processes, 5 workers, 4 vCPU/16 GB minimum (8 vCPU/32 GB near 1M/day); launch assumption ≤100k executions/day, re-run benchmark above 500k/day | SRE | - |
| D10 | Secret manager integration | **DONE** | Vault 1.18 dev server + Vault Agent `token_file` rendered JWT/encryption/DB/Redis secrets to files; an isolated app started with only `*_FILE` inputs; `/api/health` ok, `/api/readyz` ready (postgres/schema/redis ok), and the credential encryption round-trip passed. Reproducible `scripts/vault_secret_demo.py` cleans up. Production Vault HA/TLS/non-root auth remains an ops hardening task | DevOps | - |

### E. Connectors and vendors

| ID | Gate | Status | Evidence / acceptance criteria | Owner | Effort |
|---|---|---|---|---|---|
| E1 | Connector populations documented and reproducible | **DONE** | 527 registered / 303 discovery / 309 native / 212 native aliases / 0 generated / 1 internal catalog-only / 5 deprecated; 1,847 operations | Connector platform | - |
| E2 | Live vendor certification plan and evidence template | **DONE** | State-machine tiers, evidence schema, runner scripts, and 13 live / 61 contract / 453 mock records in `docs/integration-platform/LIVE_CERTIFICATION_EVIDENCE.json` | Connector platform | - |
| E3 | OAuth applications and redirect URIs for launch providers | **DONE** | Salesforce OAuth **10/10** live acceptance; HubSpot OAuth app `cfg_15a0151a48b0` with exact local/dev redirect URLs, encrypted client secret, and credential `cred_46acda1082c1`; OAuth refresh + contacts read/create/update/delete passed; report in `ACCEPTANCE_HUBSPOT_OAUTH.md`. Secrets are in the encrypted vault; Vault Agent injection demonstrated | Integrations | - |
| E4 | Provider webhook registration live verification | **OPEN** | Verify GitHub/GitLab/Stripe/Shopify/Typeform registration in a real tenant | Connector platform | 2 days |
| E5 | Connector pack signing keys and revocation | **DONE** | Ed25519 signed manifests, trusted/revoked key settings, invalid/unsigned rejection, signed install/preview, upgrade and failed-upgrade rollback covered by **28 passing tests** in `test_api/test_connector_packs.py`; production must set `CONNECTOR_PACK_REQUIRE_SIGNATURE=true` | Security/Connector | - |
| E6 | Catalog-only expectations in sales and docs | **DONE** | `CONNECTOR_STATUS.md`, user manual 7.2, status report | Product | - |

### F. Documentation and enablement

| ID | Gate | Status | Evidence / acceptance criteria | Owner | Effort |
|---|---|---|---|---|---|
| F1 | Documentation hub and source-of-truth map | **DONE** | `docs/README.md` | Engineering | - |
| F2 | User manual covering all current surfaces | **DONE** | `USER_MANUAL.md` chapters 1-27 | Product/Engineering | Screenshots pending |
| F3 | Administrator guide | **DONE** | `ADMINISTRATOR_GUIDE.md` | Platform/SRE | Staging evidence pending |
| F4 | Complete API reference | **DONE** | 245 paths / 302 operations generated | Backend | - |
| F5 | Orchestration runtime documentation | **DONE** | `ORCHESTRATION_RUNTIME.md` | Backend | - |
| F6 | Current status and launch checklist | **DONE** | `PROJECT_STATUS_2026-11-23.md`, this file; superseded reports carry banners | Delivery | - |
| F7 | Demo plan and fallback script | **DONE** | `DEMO_PLAN_2026-11-17.md` | Delivery | Data prep pending |
| F8 | Screenshots and short video walkthroughs | **DONE** | 15 browser-audit screenshots plus a 43s 1280×720 walkthrough (`docs/media/flowsmith-walkthrough.webm`) covering login, overview, workflows, integrations, AI, executions, approvals, credentials, monitoring, help, canvas, and node editor | Product/Design | - |
| F9 | In-app Help renders the manual or links to it | **DONE** | Authenticated `/api/help/user-manual` endpoint serves `USER_MANUAL.md`; Help page renders it inline and opens it from the signed-in session (2 endpoint tests + Playwright capture pass) | Frontend | - |
| F10 | Historical audit banners and count clean-up | **DONE** | Superseded status/audit docs carry banners; canonical docs contain only the current counts | Engineering | - |

### G. Commercial and legal

| ID | Gate | Status | Evidence / acceptance criteria | Owner | Effort |
|---|---|---|---|---|---|
| G1 | License and third-party notice review | **DONE** | `LICENSE`, `THIRD_PARTY_LICENSES.md` | Legal/Engineering | - |
| G2 | Commercial terms / SOW alignment | **IN PROGRESS** | Confirm launch scope, support boundary, and acceptance criteria with client | Delivery/Legal | 1 day |
| G3 | Support model and response targets | **IN PROGRESS** | Proposed channels, P1–P4 severities, response/restore targets, escalation, and exclusions in `docs/SUPPORT_MODEL.md`; client approval and mailbox/on-call details pending | Delivery | 0.25 day |
| G4 | Data processing and privacy review | **IN PROGRESS** | Engineering checklist with data categories, residency, retention, subprocessors, AI-provider terms, breach/deletion questions in `docs/PRIVACY_DPA_CHECKLIST.md`; legal review and signed DPA pending | Legal/Security | 1 day |
| G5 | Release notes and known-issues note | **IN PROGRESS** | Update `CHANGELOG.md`; publish known issues | Product | 0.5 day |

### H. Demo and client communication

| ID | Gate | Status | Evidence / acceptance criteria | Owner | Effort |
|---|---|---|---|---|---|
| H1 | Demo environment prepared and pre-warmed | **DONE** | Stack healthy; demo user `demo@flowsmith.example`; personal workspace; seeded workflow, completed execution, pending approval, data table, knowledge collection, and metadata-only credential; backup `backups/backup_20261125_064420.sql.gz` (2.19 GB); screenshots/video as fallback | Delivery | - |
| H2 | Demo data and workflow seeded | **DONE** | **Demo - Lead Intake to CRM** seeded with the exact plan workflow; completed execution `exec_df7550f85929` (5 trace steps); second execution `exec_b53456f9dab2` waiting for approval; 1 pending approval; 3-row **Demo Leads** data table; **Demo Knowledge** collection; metadata-only credential | Delivery | - |
| H3 | Demo fallback plan | **DONE** | `DEMO_PLAN_2026-11-17.md` | Delivery | - |
| H4 | Client meeting scheduled and pre-read sent | **OPEN** | Send `CLIENT_REPLY_2026-11-17.md`; confirm slot; send agenda | Delivery | 0.1 day |

---

## 5. Critical path to launch

The shortest credible path is:

1. **This week (from 2026-11-23):** engineering evidence is green (backend
   fast/timing, 66/66 E2E, recovery, monitoring, image scan with recorded base
   image exceptions); capture the remaining screenshots/help links and review
   the base-image OpenSSL advisories for a later refresh.
2. **Week of 2026-11-30:** close the manual screen-reader review, complete
   production Vault hardening, and cut the release candidate.
3. **Week of 2026-12-07:** staging acceptance, client sign-off, and a limited
   production launch.

The security hardening (SSO exchange, DNS pinning, SSH host keys), production
boot/rollback, recovery drill, and monitoring validation are closed. The
remaining external dependencies are production Vault hardening, an independent
security/accessibility review if the client requires one, and commercial
sign-off. This is an estimate, not a commitment.

## 6. Launch decision rule

Launch only when:

- all **BLOCKED** gates have either passed or been explicitly accepted as
  limitations in writing by the client;
- all **OPEN** gates in categories B, C, and D have an owner, evidence, and a
  disposition;
- no open critical security defect remains;
- the documentation hub points to the current status and known limitations;
- the client has signed off on the launch scope and the known connector/vendor
  limitations.

A green demo is not a launch decision. A passing test suite is not a line-by-line
audit. A catalog entry is not a live-certified connector.

---

## 7. Revision history

| Date | Change |
|---|---|
| 2026-11-17 | Initial launch gate register created with current evidence and estimates |
| 2026-11-23 | Closed B2 (browser-bound SSO exchange), B3 (DNS pinning), B4 (strict SSH host keys), D3 (clean production config validation), D2 (staging boot/readiness), and D5 (migration rollback); updated C1/C3 evidence |
| 2026-11-23 | Closed A8 (outbox relay), E2 (certification evidence), C4 (schema-audit triage), C8 (DR drill), D6 (backup/restore), and F10 (historical-doc banners); added `METRICS_TOKEN` scraper auth, queue gauges, alert rules, and the release evidence log |
| 2026-11-23 | Closed C3 (4,084 fast + 246 timing passed), C11 (66/66 E2E), D1 (rebuilt stack health), D7 (live Prometheus/Grafana validation), and B6 (0 critical / 14 documented high exceptions); added workspace provisioning, code-sandbox, and CI marker fixes |
| 2026-11-23 | Closed A9 (live MCP Docker sandbox), E5 (28 connector-pack signing tests), D9 (capacity decision), F9 (in-app user manual), and the automated/keyboard portion of C12; added `_FILE` secret loading, accessible contrast/ARIA fixes, and 15 product screenshots |
| 2026-11-23 | Added proposed support and privacy/DPA checklists for client/legal approval (G3/G4) |
| 2026-11-24 | Rechecked changed browser surfaces (graph 2/2, accessibility 3/3, system audit/manual 1/1); restored Compose loopback binding; rebuilt and rescanned the image (0 critical / 14 documented high) with the in-app manual; revalidated Prometheus/Grafana |
| 2026-11-24 | Closed D4 (k3d Helm in-cluster install + chart ServiceAccount fix) and F8 (15 screenshots + 43s walkthrough); HubSpot live read/discovery passed, custom-object read skipped; Salesforce blocked on expired local OAuth tokens; added HubSpot rotation runbook and static-security scan evidence |
| 2026-11-24 | Closed C9: live Salesforce **10/10 PASS**; freed 5 MB org storage by bulk-deleting and SOAP-purging 2,893 `products__c` test records; fixed harness rotating-refresh-token persistence, 18-character ID validation, `waiting_auth` expectation, and per-run lead cleanup. HubSpot custom-object scope work followed in the same session |
| 2026-11-24 | Closed C10: live HubSpot **10/10 PASS** full-stack (contacts read/create/update/search, custom-object discovery/read/create/update/search, `waiting_auth` auth pause, worker execution); deleted the test contact and custom records and removed the disposable schema |
| 2026-11-25 | Closed D10 with a Vault 1.18 + Agent file-injection demo (isolated app started with only `*_FILE` secrets; health/readiness and credential round-trip passed); added the 9-surface tab-order pass to C12; removed local copies of the shared HubSpot token and invalidated the affected app credentials |
| 2026-11-25 | Closed H1/H2: seeded the demo user, deterministic **Demo - Lead Intake to CRM** workflow, completed execution, pending approval, data table, knowledge collection, and metadata-only credential; created the demo DB backup |
| 2026-11-25 | Clean no-cache rebuilt the app/worker image with the OpenAPI modal focus-trap fix; app/worker healthy and demo data intact after recreate; rescanned to **0 critical / 13 high** (10 build-stage Node SBOM entries, 3 unfixed Debian OpenSSL); verified the final image has no Node binary |
| 2026-11-26 | Reworked B11 to **per-user tenancy**: private branding/audit/templates/connector packs/OpenAPI imports/account exports, user-namespaced connector keys, workflow connector-ownership checks, migration `b2c3d4e5f6a7` (58 tables), and live two-account isolation checks. Removed Playwright/pytest from the runtime image and rescanned to **0 critical / 0 high**; `/api/readyz` schema ok |
