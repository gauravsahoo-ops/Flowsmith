# Flowsmith — Full Project Status, Verification Scope, and Remaining Release Gates

> **HISTORICAL (2026-11-17).** This status is superseded by the
> [2026-11-23 project status](PROJECT_STATUS_2026-11-23.md). It is retained for
> traceability; do not cite it as current release status.

**To:** Project Sponsor, Engineering Leadership, Security, QA, and Operations  
**From:** Flowsmith Engineering — Platform & Security  
**Date:** October 28, 2026  
**Subject:** Flowsmith — Full Project Status, Verification Scope, and Remaining Release Gates  
**Classification:** Internal — no credential or secret material included

---

Hi all,

I’m sharing a consolidated project status for Flowsmith covering the full implementation from the initial commit through the current source at **HEAD `7e9dbe1`** on **October 28, 2026**.

This summary is intentionally explicit about three different things:

1. What has been **implemented**.
2. What has been **independently verified**.
3. What remains **unverified or blocked**.

The project is substantially delivered and the focused security work is evidence-backed, but this is **not yet a completed full-project audit or a release certification**.

## 1. Status at a Glance

| Area | Status |
|---|---|
| Core platform implementation | Delivered |
| Workflow execution, connectors, AI, security, and enterprise features | Delivered |
| Focused credential/OAuth security review | Completed with evidence |
| Current credential-store audit | Clean |
| Full-project code review | **Not completed** |
| Full backend regression suite in current environment | **Passed - 3,880 passed, 21 skipped, 0 failed (1:43:35)** |
| SQL connector integration tests | **Passed - 12 passed** |
| Current Docker image rebuild and health verification | **Completed under local `APP_ENV=development` profile - `mat-app`/`mat-worker` healthy; health and readiness 200** |
| Live vendor certification | **Pending external credentials and evidence** |

Current repository state:

- **492 commits** since project inception on **September 8, 2026**
- Current application version: **1.6.0**
- **627 backend Python source files**
- **204 frontend JavaScript/JSX files**
- Documented scope: **76 native connectors**, **17 OpenAPI-generated connectors**, **435 catalog-only reference integrations**, and **330 built-in templates**

## 2. Project Evolution

| Milestone | Delivered scope |
|---|---|
| **Initial commit — Sep 8, 2026** | Platform foundation, backend/frontend architecture, schema and CI baseline |
| **v1.0.0 Enterprise — Sep 28, 2026** | Phases 0–40: workflow engine, connectors, security, environments, AI, UX, testing, documentation |
| **v1.1.0 Enterprise — Oct 1, 2026** | Connector certification state machine, credential management, AI command center, engine performance |
| **v1.2.0 Enterprise — Oct 3, 2026** | Six-tier cognitive memory, zero-LLM local intelligence engine, AI/memory APIs |
| **Current — Oct 28, 2026** | Reliability hardening, credential/OAuth audit, workflow secret isolation, deployment validation |

## 3. Architecture and Delivered Platform

Flowsmith is an event-driven iPaaS built on:

- **Backend:** FastAPI, Python 3.12, synchronous SQLAlchemy 2.0 with synchronous async-boundary adapters.
- **Data:** PostgreSQL 16 with pgvector for RAG and episodic memory.
- **Queue:** Redis primary queue with PostgreSQL transactional fallback.
- **Workers:** Asynchronous distributed worker fleet with heartbeat and orphan recovery.
- **Frontend:** React 19, Vite 8, React Flow 12, Zustand, Monaco Editor.
- **Deployment:** Docker Compose, Kubernetes Helm chart, CI workflows, Prometheus/Grafana.

### Workflow orchestration

- Visual DAG canvas with branching, merging, sub-workflows, version history, import/export, and live inspection.
- Topological graph compilation with in-degree calculation, cycle handling, and parallel branch dispatch through `asyncio.gather()`.
- Bounded loops and sub-workflow recursion protection.
- Node retries with exponential backoff and jitter.
- Workflow-level error workflows, workspace-level error triggers, and dead-letter queue handling.
- Long-running suspension for `wait` and `approval` nodes with PostgreSQL-backed state.
- Step-level idempotency tokens.
- Durable execution events and WebSocket streaming.
- Secret-redacted execution traces.

### Connector ecosystem

- Standardized Connector Framework v2 contract.
- 76 native connectors, 17 OpenAPI-generated connectors, and 435 catalog-only reference entries.
- OpenAPI 3.0/Swagger importer.
- Connector packs with Ed25519-signed manifests, trusted/revoked keys, dependency enforcement, upgrade/uninstall, and cross-process reconciliation.
- Five-tier certification model: static validation → mock validation → contract validation → live API validation → production certification.
- Provider-specific OAuth flows for Salesforce, HubSpot, Google services, and Microsoft Dynamics 365.
- Host validation, retry policy, SSRF boundaries, and connector health checks.

### Security and governance

- Credential vault with Fernet/AES-128 and AES-256-GCM encryption.
- Multi-key encryption rotation.
- Tenant and organization isolation across credentials, workflows, RAG, environments, and data tables.
- Metadata-only credential APIs.
- SSRF protection for outbound HTTP.
- HMAC and timestamped webhook signature verification.
- JWT sessions, TOTP MFA, WebAuthn/passkeys, SAML 2.0, OIDC, LDAP, and SCIM.
- RBAC, workspace permissions, workflow shares, and organization membership.
- Immutable audit logging.
- Production configuration validation for weak secrets and unsafe defaults.

### AI and data

- Multi-provider LLM gateway.
- ReAct-style agent execution.
- MCP JSON-RPC server.
- pgvector RAG with collection workspace scoping and lifecycle management.
- Six-tier cognitive memory: working, summary-buffer, episodic vector/lexical, structured entity, scratchpad, and lossless full-buffer.
- Disk-backed memory persistence.
- Deterministic zero-LLM `BuiltinProvider`.
- Workflow synthesis, validation, simulation, auto-repair, and natural-language modification.

## 4. Credential and OAuth Security Work

This was the most security-sensitive workstream completed in the final phase.

### Issues identified and fixed

1. **Cross-tenant OAuth Connected App fallback**
   - Removed an unfiltered database fallback that could select another tenant’s OAuth app configuration.
   - Resolution is now caller-scoped, then same-organization, then environment configuration.
   - Salesforce refresh resolves app identity through the credential owner.

2. **OAuth login CSRF**
   - Added a per-provider, short-lived `HttpOnly`, `SameSite=Lax` state cookie.
   - Callback requires a constant-time match between the cookie and server-side state.
   - State remains TTL-bound and single-use.

3. **Blank or masked secret overwrites**
   - Empty and masked secret fields now preserve the existing credential value.
   - OAuth modals no longer hydrate secrets from props.
   - Frontend forms omit blank secret fields from requests.

4. **Validation errors reflecting secret input**
   - Pydantic validation responses now use `include_input=False`.
   - API responses and logs no longer echo submitted secret values.

5. **Database-only OAuth app credentials failing refresh**
   - Database app configuration is bound to the encrypted OAuth credential at connect time.
   - Shared provider refresh, HubSpot, Google Calendar, Google Docs, and recovery paths prefer bound credentials before environment settings.
   - Salesforce retains owner-scoped configuration resolution.

6. **View-only workflow collaborators seeing node secrets**
   - Owners and editors retain real values for editing.
   - View-only users now receive redacted sensitive parameter values in workflow detail and workflow-list responses.

### Live credential-store audit

A read-only production store audit was completed:

| Check | Result |
|---|---|
| Credential records | **155** |
| Users with credentials | **153** |
| Decryption failures | **0** |
| Empty payloads | **0** |
| Unknown credential types | **0** |
| User/list count mismatches | **0** |
| OAuth Connected App rows | **2** |
| OAuth rows missing app credentials | **0** |
| Salesforce credentials with embedded app credentials | **152/152** |
| Salesforce credentials with refresh tokens | **2** |

All stored records are decryptable and visible to their owning user. The two OAuth configuration rows are intentionally excluded from the normal credential list because they are app configuration rather than user login credentials.

## 5. Frontend Delivery

- React 19/Vite 8 workflow canvas with custom edge routing, minimap, pan/zoom, auto-layout, and node inspectors.
- Execution monitor with live WebSocket streaming, per-node traces, retries, cancellation, and output inspection.
- Credentials page with metadata-only views, OAuth modals, reconnect/disconnect flows, search, type filtering, and workspace-scoped RAG knowledge.
- Integrations marketplace, AI command center, templates, environments, data tables, approvals, monitoring, audit, and settings.
- Responsive Knowledge page verified at **390px**:
  - no horizontal overflow
  - full-width collection-name input
  - visible placeholder text
  - aligned Scope selector
  - no clipped controls
- Credential search verified in Chromium with four records:
  - `salesforce` → 2 matches
  - `billing api` → 1 match
  - no-match query → empty-state message
  - cleared query → all 4 records

## 6. Verification Evidence

| Verification area | Result |
|---|---|
| OAuth suite | **27 passed** |
| Workflow security | **14 passed** |
| Workflow CRUD/lifecycle | **31 passed** |
| Credential recovery/audit | **31 passed** |
| Provider refresh regression | **3 passed** |
| Provider OAuth suites | **17 passed** |
| Frontend tests | **493 passed** |
| Frontend lint/build | **Passed** |
| Ruff | **Passed** |
| Docker rebuild / health + readiness | **Passed - local `development` profile; both probes 200** |
| SQL provider diagnostics | **Static and mocked inspector checks passed** |
| Schema parity (Alembic vs models) | **Passed - 53 tables** |
| Full backend regression suite | **3,880 passed, 21 skipped, 0 failed** |
| Focused post-change rerun | **197 passed** |
| SQL connector integration tests | **12 passed** |

The table now includes the full backend regression result as well as focused impacted-area reruns. A passing suite is not a line-by-line audit of every module.

### Deep-audit findings fixed in this cycle

The broader audit found and fixed additional high-impact issues beyond the credential/OAuth workstream:

1. **CSV remote ingestion SSRF and redirect bypass** - the synchronous CSV downloader now enforces the shared SSRF policy on the initial URL and every redirect hop, caps redirects, and streams with a hard byte limit.
2. **Local-file containment for CSV and DataLoad** - workflow-supplied file paths are validated against the File I/O containment roots; CSV archives and DataLoad paths can no longer read `.env`, application source, or arbitrary server files.
3. **Object-store exact-key lookup** - removed broad prefix/substring/recursive fallback searches. A missing key now fails instead of silently returning another workspace's file.
4. **File-reference authorization** - added a shared `FileRecord` authorization helper used by CSV, DataLoad, RAG ingestion, File I/O binary reads, and email attachments. Legacy filename-only references resolve only against the caller's authorized records. RAG `file:<id>` ingestion now fails closed without a user context.
5. **View-only secret exposure through read/assistant surfaces** - redacted node parameters in the AI `workflow_get` tool and upstream-field samples; applied the same redaction to expression previews and AI mapping suggestions; prevented execution search snippets from returning raw trace/API/record/error/payload values; gated raw execution step inputs/outputs/metadata and full API-request payloads to editors; restricted AI auto-fix (which restores real secret values) to editors.
6. **Workspace authorization checks that ignored a boolean result** - environment variable names/values, billing usage, and billing limit checks now return 404 when the caller is not a workspace member.
7. **OAuth login-host validation** - a bare Dynamics `login_url` could be an arbitrary domain; it is now limited to Azure tenant IDs/GUIDs, Microsoft tenant hosts, or Dataverse hosts.
8. **Archive and compression resource exhaustion** - CSV ZIP/GZIP/TAR extraction and the Compression node now cap entry counts, per-entry size, and total uncompressed size.
9. **Ollama and embedding-provider SSRF exemptions** - removed the blanket `ollama` exemption for credential-supplied base URLs and added the shared SSRF guard to embedding service base URLs.
10. **Certification wording** - a successful diagnostic probe is now labeled `LIVE_PROBE_SUCCEEDED`, not `PRODUCTION_CERTIFIED`; diagnostic output explicitly states that SSRF enforcement and vendor certification are not independently verified.

### Residual risks still open

- SSO and SAML callbacks still hand the session JWT to the browser in a URL fragment. A crafted `#sso_token=` link can cause login CSRF; a browser-bound exchange cookie is the recommended follow-up.
- `SafeHTTPClient` validates DNS in an httpx request hook, then httpx resolves the hostname again for the connection. A DNS-rebinding TOCTOU window remains.
- The SSH node uses Paramiko `AutoAddPolicy`; SMTP STARTTLS and IMAP use library-default TLS contexts. Host-key and explicit CA policy are not yet enforced by default.
- Output redaction is key-name based. Raw API/step payloads are now editor-gated, but a secret echoed under a non-sensitive key (for example `body`) can still survive best-effort output masking.
- The staging compose topology has not been rebuilt after the latest changes, and live vendor certification has not been performed.

## 7. Review Boundary — What Was Not Verified

To keep the record accurate:

- I did **not** perform a line-by-line review of all 627 backend files or 204 frontend files.
- I did **not** audit every connector or every one of the catalog credential types.
- The full backend test suite was executed in the current environment: **3,880 passed, 21 skipped, 0 failed**. This is still a test-suite result, not a line-by-line audit of every module.
- SQL connector integration tests passed against the restored local PostgreSQL instance (**12 passed**).
- Docker images were rebuilt from the current source in this cycle; `migrate` exited 0 at revision `e9f0a1b2c3d4`, and `mat-app`/`mat-worker` are healthy.
- Current container health was verified: `/api/health` and `/api/readyz` both returned **200**, with PostgreSQL, schema, and Redis checks reporting OK. The local compose `.env` sets `APP_ENV=development`, so this did not exercise production-mode config gates or the production startup path.
- Helm and CI workflows were reviewed structurally, not executed end to end in this cycle.
- Live vendor certification was not performed. Catalog availability and mocked validation are not equivalents of vendor certification.

## 8. Docker and Staging Status

Both root and staging compose definitions:

- Build `migrate`, `app`, and `worker` from the same Dockerfile and source tree.
- Expose the same application and worker environment key sets — **96 app keys and 95 worker keys** — with no missing staging keys.
- Parse as valid YAML.
- Differ intentionally: staging removes host-exposed database/Redis/monitoring ports, runs `APP_ENV=production`, and applies staging resource defaults.

Current runtime evidence (root compose):

| Check | Result |
|---|---|
| Docker engine | 29.8.0 |
| `mat-postgres` / `mat-redis` | healthy |
| `mat-migrate` | exit 0 at revision `e9f0a1b2c3d4` |
| `mat-app` / `mat-worker` | rebuilt and healthy |
| `APP_ENV` in the local compose environment | `development` (from local `.env`; not a production-mode validation) |
| `GET /api/health` | 200, version 1.6.0 |
| `GET /api/readyz` | 200, PostgreSQL/schema/Redis OK |

No Dockerfile changes were required for the latest code because the images compile the current source. The legacy compose files under `C:\Flowsmith\1\...` are excluded by `.dockerignore` and are not part of the active deployment.

## 9. Remaining Release Gates

1. Repeat the Docker rebuild/health check for the staging and production-mode compose topologies (the local `.env` currently selects `APP_ENV=development`).
2. Validate representative credential/OAuth flows and worker heartbeats in the rebuilt containers.
3. Complete a line-by-line or sampled domain audit of the remaining backend/frontend modules. This document does not claim that review is complete.
4. Complete live vendor certification with real sandbox credentials and promotion evidence.
5. Obtain release sign-off after the above gates pass.

## 10. Bottom Line

Flowsmith has progressed from initial scaffold to a broad automation platform with a substantial workflow engine, connector ecosystem, enterprise identity stack, AI orchestration layer, and encrypted credential handling.

The focused security work is genuinely strong: the production credential store is clean, the major OAuth and secret-exposure paths identified in the review are fixed, and impacted suites are passing.

However, **this is not a completed full-project audit or a production certification**. The honest status is:

- **Implementation:** substantially delivered.
- **Security review:** focused and evidence-backed.
- **Full-project review:** incomplete.
- **Deployment verification:** rebuilt containers are healthy under the local `APP_ENV=development` compose profile; staging/production-mode topologies and broader runtime scenarios remain.
- **Vendor certification:** not claimed.

The next responsible step is to repeat the rebuild and health checks under staging/production-mode configuration, validate representative live credential/OAuth flows, finish the remaining code review, complete vendor certification with real evidence, and then issue a formal release-readiness decision.

Best regards,  
**Flowsmith Engineering**  
Platform, Security, and Reliability
