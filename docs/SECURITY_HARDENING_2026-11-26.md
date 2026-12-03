# Security Hardening and Global-Release Readiness - 2026-11-26

**Scope:** the per-user tenant model, the controls added for account isolation,
and the remaining work before a public global release.

**Status:** code-complete for the controls below; external certification,
independent penetration testing, legal/privacy approval, and operational
sign-off are still required. This document is not a security certification.

---

## 1. Tenant model

Every authenticated account is its own tenant. The following are private to the
signed-in user:

- branding / white-labeling
- audit history
- templates
- connector packs and generated connectors
- account data exports
- workflows, credentials, data tables, RAG collections
- monitoring/DLQ and retention pruning for owned workflows

Organizations and workspaces remain **explicit workflow-collaboration
containers**. They do not merge account settings. A user sees another account's
data only through an explicit workflow share or workspace membership.

The platform `admin` role is an operator role, not a product-feature gate. It can
list accounts and change global account role/activation for support; it cannot
read another account's branding, workflows, connectors, templates, or exports.

## 2. Controls implemented

### Account isolation

- `branding_settings.user_id` with a unique per-user row; public pre-login
  branding remains the platform default.
- Audit queries filter on `AuditEvent.user_id`.
- User listings return self only; operator listing is explicit.
- Templates list/get/use filter to the creator or the built-in library.
- `generated_connectors` records ownership of imported/pack connectors.
- Connector lists, node catalogs, credential auth metadata, diagnostics, and AI
  planner context exclude another account's generated connectors.
- Workflow save, import, duplicate, and execution reject another account's
  connector key.
- Connector packs are private to `installed_by`; later installers get a
  `u<id>_` key namespace so they cannot overwrite the first account.
- Connector imports and account exports write explicit audit events
  (`connector.imported`, `account.export_created`).
- MCP backup tools create private account exports instead of whole-database
  dumps.

### Account exports

- JSON export contains workflows, templates, credential metadata, data tables,
  RAG metadata, recent executions, and audit events.
- Credential secrets are never exported.
- Exports are encrypted at rest with the configured credential-encryption key
  (`k0:` envelope) and created with `0600` permissions.
- Retention: `ACCOUNT_EXPORT_RETENTION_DAYS` and
  `MAX_ACCOUNT_EXPORTS_PER_USER`; oldest files are removed automatically.

### Resource quotas

- `MAX_CONNECTOR_PACKS_PER_USER` (default 20)
- `MAX_GENERATED_CONNECTORS_PER_USER` (default 50)
- `MAX_ACCOUNT_EXPORTS_PER_USER` (default 10)
- `ACCOUNT_EXPORT_RETENTION_DAYS` (default 30)
- `MAX_USER_TEMPLATES` (default 500)

Quotas return `429 Too Many Requests` and prevent one account from exhausting
shared connector/disk capacity.

### Operator safeguards

- Production operator account changes require MFA enrollment
  (`OPERATOR_MFA_REQUIRED=true`).
- The last active operator account cannot be demoted or deactivated.
- Operator changes are written twice: to the operator's audit trail and to the
  affected account's audit trail, with `actor_user_id` and `by_operator=true`.
- Users cannot promote/demote themselves or deactivate their own account.

### AI and Knowledge

- AI Studio, Smith, AI generation/chat, and the AI Agent node require a
  configured `llm` credential. The built-in/offline zero-LLM provider is no
  longer selectable or used as a fallback; legacy credentials pointing at
  `builtin`/`offline`/`mock` are ignored, and requests without a usable LLM
  credential return `422`.
- The production image installs CPU PyTorch, `sentence-transformers`, and
  `all-MiniLM-L6-v2`. The app and worker preload the model at startup so the
  first Knowledge ingest is not a 50-second cold request. The image runs with
  `HF_HUB_OFFLINE=1`/`TRANSFORMERS_OFFLINE=1`; Hub access is disabled and the
  baked model loads from cache, so startup works air-gapped with no download.
- `GET /api/rag/status` reports `semantic_available`; slim images without the
  AI extra hide the Knowledge tab instead of presenting hash search as semantic.

### Existing security baseline

- Fernet/AES credential encryption; PBKDF2-SHA256 password hashes.
- SSO/SAML browser-bound single-use exchange codes.
- DNS-pinned outbound HTTP and strict SSH host keys.
- Per-user API rate limiting.
- Connector-pack signature verification and revocation.
- Account exports never include decrypted credentials or refresh tokens.

## 3. Residual risks

| Risk | Notes | Mitigation |
|---|---|---|
| Shared database, app-level filters | One missed `WHERE user_id` could leak data | Add PostgreSQL RLS or a tenant-scoped repository layer; keep cross-tenant regression tests |
| Explicit workflow/workspace sharing | A share intentionally exposes workflow data | Add expiry, access audit, and clear UI warnings; review edit-share trust |
| Platform operator | Can list accounts and change activation | Require MFA in production; separate operator identity; audit both sides |
| Quotas are per account, not per deployment | Many accounts can still exhaust shared resources | Add deployment-wide capacity monitoring and gateway rate limits |
| Export encryption key loss | Exports become unrecoverable | Key rotation/backup procedure; document retention |
| No independent pen test | Internal tests only | Commission an external test before public release |
| Image scan | Final 2026-11-30 rescan reports **0 critical / 0 high**; the previously flagged OpenSSL advisories are no longer reported | Continue rebuilding and rescanning each release |
| Generated connector files share one filesystem | A process compromise could read all tenants' generated source | Run untrusted execution in separated workers/sandboxes; least-privilege filesystem |
| No self-service account erasure | Deactivation preserves data | Add a verified account-deletion/erasure workflow before a public GDPR launch |
| Audit rows are append-only in the app, not cryptographically chained | A DB administrator can alter history | Add hash-chaining/WORM export for regulated customers |

## 4. Verification

- 87 AI/approval/RAG tests: credential-only AI, legacy-builtin rejection, AI Agent credential enforcement, agent tool approvals, sub-workflow approvals, and semantic RAG status.
- 65 hardening tests: account exports (encryption/retention/isolation),
  operator MFA and target-visible audit, pack quota, OpenAPI quota, pack
  isolation, connector-ownership rejection.
- 52 adjacent tests: templates, environment/API keys, AI planner/eval, nodes,
  credentials.
- Full parallel backend fast suite: **4,113 passed / 8 skipped** (79m27s). Two
  test-isolation failures (shared Redis rate-limit budget and generated-connector
  registry pollution) were fixed and pass on rerun; no product-code failure.
- Live cross-tenant abuse: **21/21** attempts against another account's
  workflows, credentials, and data tables were denied; the owner's resources
  remained intact.
- Live load: **100 runs / concurrency 10, 0 errors, 10.2 runs/s, p95 2.0s**.
  A 300-run / concurrency-20 burst immediately after it hit the configured
  300 req/min per-user budget (`429`, retry-after 41s), confirming rate limiting
  and backpressure; this is not an execution failure.
- Paced soak: **598 runs over 10 minutes, 0 failures, p95 1.22s** across two
  accounts. Multi-hour/high-volume soak remains an ops exercise.
- Full-size DR: 2.8 GB live dump in 416s, restore in 586s (9.8 min),
  drill total 16.8 min; restore exit 0. Live writes during the dump caused a
  four-row count drift; the seeded drill verifies exact consistency.
- DR drill on the release database: seed -> dump -> restore -> damage ->
  restore-over-damage -> verify passed every check (users, workflows, credential
  decryption, executions, damage repair); small-dataset RTO 4.92s. Production-
  size dump observed at 2.8 GB; full-size RTO/RPO still needs an off-host drill.
- Queue/restore hardening: 31 focused tests passed. Redis enqueue/claim/requeue
  are transactional, stale recovery rechecks the lease, and a failed fresh
  restore preserves the previous database. A 100-run live load after the change
  completed with 0 errors and p95 2.08s.
- Key rotation drill on a scratch database: credentials, environment values,
  MFA secrets, workflow auth state, provider webhook secrets, agent checkpoints,
  and encrypted account exports all decrypted with the new key alone after
  `--apply`. `--apply` refuses a single-key ring.
- Automated WCAG 2.2 AA: 5/5 Playwright + axe-core tests passed across login
  and nine authenticated surfaces, keyboard focus/tab order, and modal focus
  trap. Manual screen-reader review remains external.
- Frontend build/lint and 13 focused unit tests passed.
- Live two-account checks confirmed branding, users, audit, packs, OpenAPI,
  node/credential metadata, workflow connector access, and encrypted exports
  are isolated.

## 5. Global-release checklist

### Code / engineering

- [x] Per-user account isolation for branding, audit, templates, packs,
      connectors, exports, nodes, credential metadata, and AI context.
- [x] Encrypted account exports with retention and quotas.
- [x] Operator MFA and target-visible audit events.
- [x] Cross-tenant focused suites and live two-account checks.
- [x] AI is credential-only (legacy builtin credentials rejected) and Knowledge
      semantic search verified live (`semantic_available:true`, 0.629 similarity).
- [x] Host full regression on the final code: 4,113 passed / 8 skipped.
- [ ] PostgreSQL RLS or equivalent database-level tenant enforcement. This is
      a dedicated schema phase (request-scoped DB context, worker bypass,
      share-aware policies, migration/rollback); the current release uses
      application-level per-user filters plus the 21/21 abuse matrix. See
      [`RELEASE_GAP_REGISTER_2026-11-27.md`](RELEASE_GAP_REGISTER_2026-11-27.md).
- [ ] Full backend regression suite inside the final runtime image (pytest is
      intentionally removed from the image; the host suite covers the code).
- [x] Multi-tenant abuse testing: 21/21 cross-account attempts denied.
- [x] 10-minute paced soak: 598 runs, 0 failures, p95 1.22s.
- [ ] Multi-hour/high-volume soak and deployment-wide capacity testing.
- [ ] Data-residency deployment options.
- [x] DR drill on the release database: all checks passed, small-dataset RTO
      4.92s.
- [x] Production-size restore timed: 2.8 GB dump, 586 s restore (9.8 min),
      16.8 min total drill.
- [ ] Off-host backup storage and a production RPO exercise.
- [ ] Independent penetration test and remediation.

### Compliance / commercial

- [x] Internal data map, retention defaults, and subprocessor inventory:
      [`COMPLIANCE_DATA_MAP.md`](COMPLIANCE_DATA_MAP.md).
- [ ] Counsel review of the data map, DPA, privacy policy, and subprocessor
      terms; verified account-erasure workflow.
- [ ] Privacy policy and security disclosure policy.
- [ ] SOC 2 / ISO 27001 readiness (if selling to enterprises).
- [x] Automated axe-core WCAG 2.2 AA checks (5/5).
- [ ] Manual screen-reader and assistive-technology review.
- [ ] Support model, SLA, incident response, breach notification.
- [ ] Commercial terms and acceptance criteria.
- [ ] Accessibility and localization sign-off.

### Operations

- [ ] Production Vault HA/TLS/workload identity.
- [x] Operator MFA enrollment/recovery runbook documented (enrollment is a
      production ops step).
- [x] Key rotation drill: all seven encrypted stores verified with the new key alone.
- [ ] Capacity plan and per-tenant quota monitoring.
- [ ] Status page and on-call rotation.

## 6. Release position

For a **limited, invitation-only release with individual accounts**, the
implemented controls provide a defensible account boundary after the full
regression and external pen-test gates.

For a **global public SaaS release**, the remaining database-level isolation,
compliance, accessibility, operational, and independent-security work above is
required. Per-user tenancy is secure but may not meet enterprise collaboration
expectations; a team/organization tenant model should be evaluated before an
enterprise go-to-market.
