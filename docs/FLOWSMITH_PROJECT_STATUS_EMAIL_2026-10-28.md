# Flowsmith - Project Status, Deep Audit, and Remaining Release Gates

> **HISTORICAL (2026-10-28).** This email is superseded by the
> [2026-11-23 project status](PROJECT_STATUS_2026-11-23.md) and
> [client reply](CLIENT_REPLY_2026-11-17.md). Do not cite it as current status.

**To:** Project Sponsor; Engineering Leadership; Security; QA; Operations  
**From:** Flowsmith Engineering - Platform & Security  
**Date:** October 28, 2026  
**Subject:** Flowsmith 1.6.0 - deep audit results, hardening completed, verification evidence, and remaining release gates  
**Classification:** Internal - no credential or secret material included

---

Hi all,

I'm sending a consolidated status on Flowsmith 1.6.0 following the latest deep audit and hardening pass. The purpose of this mail is to separate three things clearly:

1. What has been implemented.
2. What has been independently verified in this environment.
3. What remains unverified, blocked, or explicitly not claimed.

This is **not** a completed line-by-line audit of every module, and it is **not** a vendor certification or production release sign-off. It is an evidence-backed status report with the remaining gates called out.

## Executive summary

- The full backend regression suite completed with **3,880 passed, 21 skipped, and 0 failed**.
- Because a small set of files changed after that long-running suite started, the impacted suites were rerun against the final tree: **197 passed**.
- SQL connector integration tests passed: **12 passed**.
- Frontend verification passed: **493 tests across 55 files**, with lint and production build succeeding.
- Ruff and Alembic/model schema parity passed: **53 tables**.
- The root Docker stack was rebuilt from the final source. `mat-app` and `mat-worker` are healthy; `/api/health` and `/api/readyz` both return **200** with PostgreSQL, schema, and Redis checks OK.
- Important caveat: the local compose `.env` selects **`APP_ENV=development`**, so this verifies the development-profile container path, not production-mode startup and configuration gates.
- The deep audit found and fixed additional high-impact issues in file ingestion, object-store access, view-only authorization/redaction, workspace/billing checks, archive handling, OAuth host validation, and LLM/embedding egress.
- Live vendor certification and a completed full-project code review remain **pending**. They are not implied by the test results above.

## Delivered scope

The current repository contains the full Flowsmith 1.6.0 platform:

- FastAPI/PostgreSQL 16 + pgvector backend and a React 19/Vite 8 frontend.
- Visual DAG workflow engine with branching, merging, sub-workflows, version history, import/export, retries, cancellation, approvals, and live execution inspection.
- Connector catalog metadata reporting 76 native connectors, 17 OpenAPI-generated connectors, 435 catalog-only reference integrations, and 330 built-in templates. Catalog presence is not the same as live vendor certification.
- AI assistant, workflow generation, RAG, memory, and connector tooling.
- Enterprise identity features: OAuth, SAML, OIDC SSO, SCIM, LDAP, MFA/TOTP, WebAuthn/passkeys, API keys, sessions, and audit logging.
- Encrypted credential storage, workspace/organization tenancy, environment variables, data tables, files/object storage, monitoring, and billing hooks.

The repository contains 627 backend Python source files and 204 frontend JavaScript/JSX files, with 492 commits since September 8, 2026. These counts describe scope, not audit coverage.

## Earlier credential/OAuth hardening

The earlier security workstream, completed before this deep-audit pass, addressed:

1. **Cross-tenant OAuth Connected App fallback** - removed an unfiltered database fallback that could select another tenant's OAuth app configuration; resolution is now caller-scoped, then same-organization, then environment configuration.
2. **OAuth login CSRF** - added a per-provider, short-lived `HttpOnly`, `SameSite=Lax` state cookie; callback requires a constant-time cookie/state match and state remains TTL-bound and single-use.
3. **Blank or masked secret overwrites** - empty and masked secret fields preserve the existing credential value, and OAuth modals no longer hydrate secrets from props.
4. **Validation errors reflecting secret input** - Pydantic validation responses use `include_input=False`, so submitted secret values are not echoed.
5. **Database-only OAuth app credentials** - app credentials are bound to the encrypted OAuth credential at connect time so refresh works across Salesforce, HubSpot, Google, and Dynamics without relying on process-wide environment settings.
6. **View-only workflow secrets** - workflow detail and list responses redact sensitive node parameters for view-only collaborators.

## What was audited

This pass covered, in addition to the earlier credential/OAuth work:

- CSV and DataLoad ingestion, including remote fetch, redirects, local paths, object-store file IDs, and archive extraction.
- File and binary-object authorization across CSV, DataLoad, RAG ingestion, File I/O, and email attachments.
- View-only collaboration boundaries across workflow detail, execution telemetry, search, expression previews, AI tools, and AI auto-fix.
- Workspace and tenant checks in environment-variable and billing endpoints.
- OAuth login-host validation and LLM/embedding provider egress.
- Archive/compression resource bounds.
- Connector diagnostic and certification wording.
- Root Docker deployment rebuild and health/readiness verification.

The review was broad and evidence-driven, but it was **not** a line-by-line review of all 627 backend Python files and 204 frontend files, and it was not a vendor sandbox exercise.

## Issues found and fixed

### 1. CSV ingestion and SSRF

The synchronous CSV downloader bypassed the shared SSRF policy. It now:

- Validates the initial URL and every redirect hop.
- Caps redirects.
- Streams with a hard download-size limit.
- Rejects private, loopback, link-local, metadata, and disallowed-scheme targets in production.

### 2. Local-file containment

CSV and DataLoad accepted workflow-supplied file paths without consistent containment. They now validate against the same File I/O roots as the File I/O node. This blocks reads of `.env`, application source, and arbitrary server files.

### 3. Object-store lookup

The local object store performed broad prefix/substring/recursive fallback searches. A missing key could silently resolve to another file. Lookup is now exact-key only.

### 4. File-reference authorization

A shared `FileRecord` authorization helper now enforces ownership or workspace view access for:

- CSV parser `file_id` inputs
- DataLoad uploads
- RAG `file:<id>` ingestion
- File I/O binary reads
- Email attachments

Legacy filename-only references resolve only against the caller's authorized records. RAG ingestion now fails closed when no authenticated user context is present.

### 5. View-only secret exposure

Several read and assistant surfaces could return raw values that view-only collaborators should not receive. The fixes include:

- Redacting node parameters in the AI `workflow_get` tool.
- Redacting upstream-field samples and expression previews.
- Redacting AI mapping suggestions.
- Preventing execution search snippets from returning raw trace, API, record, error, or payload values to view-only users.
- Gating raw execution step inputs/outputs/metadata and full API-request payloads to editors.
- Restricting AI auto-fix, which restores real secret values into suggested parameters, to editors.

### 6. Workspace and billing authorization

Some endpoints called the workspace-membership helper but ignored its boolean result. Environment-variable names/values, billing usage, and billing limit checks now return 404 when the caller is not a workspace member.

### 7. OAuth host validation

A bare Dynamics `login_url` could be an arbitrary domain. It is now restricted to Azure tenant IDs/GUIDs, Microsoft tenant hosts, or Dataverse hosts.

### 8. Archive and compression bounds

CSV ZIP/GZIP/TAR extraction and the Compression node now cap entry counts, per-entry uncompressed size, and total uncompressed size. This closes a straightforward worker-memory exhaustion path.

### 9. Ollama and embedding SSRF exemptions

The blanket exemption for Ollama base URLs was removed. Credential-supplied Ollama URLs now pass through the shared SSRF guard. Embedding service base URLs are guarded as well.

### 10. Certification wording

A successful diagnostic probe is now labeled `LIVE_PROBE_SUCCEEDED`, not `PRODUCTION_CERTIFIED`. Diagnostic output explicitly states that SSRF enforcement and vendor certification are not independently verified.

## Verification evidence

| Area | Result |
|---|---|
| Full backend regression suite | **3,880 passed, 21 skipped, 0 failed** |
| Focused post-change rerun | **197 passed** |
| SQL connector integration tests | **12 passed** |
| Frontend tests | **493 passed** |
| Frontend lint/build | **Passed** |
| Ruff | **Passed** |
| Schema parity (Alembic vs models) | **Passed - 53 tables** |
| Root Docker rebuild | `migrate` exit 0 at revision `e9f0a1b2c3d4`; `mat-app` and `mat-worker` healthy |
| Root/staging compose parity | Same Dockerfile; **96 app / 95 worker env keys**; no missing staging keys |
| Health/readiness | `/api/health` 200; `/api/readyz` 200; PostgreSQL/schema/Redis OK |

The full backend suite completed on the then-current working tree. A small number of files were changed afterward, so the impacted suites were rerun against the final tree and passed. The combined evidence is strong, but it remains test-suite evidence rather than a line-by-line audit.

Earlier focused runs in this cycle also recorded: OAuth **27 passed**, workflow security **14 passed**, workflow CRUD/lifecycle **31 passed**, credential recovery/audit **31 passed**, provider refresh regression **3 passed**, and provider OAuth suites **17 passed**. SQL provider diagnostics passed static and mocked inspector checks.

A read-only audit of the live credential store performed earlier in this cycle reported:

- **155** credential records across **153** users.
- **0** decryption failures.
- **0** empty payloads.
- **0** unknown credential types.
- **0** ownership/list mismatches.
- **2** OAuth configuration rows, both complete.

No credential or secret material is included in this mail.

## What remains open

### Release and environment gates

1. Repeat the Docker rebuild and health check under staging and production-mode configuration. The local stack is currently `APP_ENV=development`.
2. Validate representative live credential/OAuth flows and worker heartbeats in the rebuilt staging/production containers.
3. Complete the remaining line-by-line or sampled domain audit of backend and frontend modules not covered in this pass.
4. Complete live vendor certification using real sandbox credentials, vendor-side evidence, and promotion records.
5. Obtain formal release sign-off only after the gates above pass.

### Residual security risks

- SSO and SAML callbacks still place the session JWT in a URL fragment. A crafted `#sso_token=` link can cause login CSRF; a browser-bound exchange cookie is the recommended follow-up.
- `SafeHTTPClient` validates DNS in an httpx request hook before httpx resolves the hostname again for the connection. A DNS-rebinding TOCTOU window remains.
- The SSH node uses Paramiko `AutoAddPolicy`; SMTP STARTTLS and IMAP use library-default TLS contexts. Explicit host-key and CA policy are not yet enforced by default.
- Output redaction is key-name based. Raw API/step payloads are editor-gated, but a secret echoed under a non-sensitive key (for example `body`) can still survive best-effort output masking.

## Recommendation

Flowsmith 1.6.0 is substantially implemented, and the hardening changes above are backed by focused and full-suite verification. I recommend proceeding to the staging/production-mode rebuild and validation gate, while keeping the release status explicitly short of "production certified" until live vendor evidence and the remaining review are complete.

I do **not** recommend describing the current state as a completed full-project audit, a vendor certification, or a production release sign-off.

## Repository state

- Current HEAD: **`7e9dbe1`**
- Application version: **1.6.0**
- The audit and hardening changes described here remain **uncommitted** on the working tree; no commit or push was performed.
- The detailed status report is at `docs/FLOWSMITH_PROJECT_STATUS_2026-10-28.md`.

Please let me know if you want the next gate scheduled as a staging rebuild and live-flow validation, or if the priority should shift to the residual SSO/DNS/TLS risks first.

Best regards,  
**Flowsmith Engineering**  
Platform, Security, and Reliability
