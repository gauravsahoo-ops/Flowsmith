# Data Map, Retention, and Subprocessors (Draft)

> **Status:** internal engineering draft for counsel/security review. It is not
> a DPA, privacy policy, or legal opinion. The external items in
> [`SECURITY_HARDENING_2026-11-26.md`](SECURITY_HARDENING_2026-11-26.md) remain
> open until reviewed and signed off.

## 1. Deployment model

Flowsmith is normally self-hosted inside the customer's environment. The
customer controls the host, database, object storage, network, and backups.
Each signed-in account is a separate tenant: product data is scoped by
`user_id` and workspace membership. The platform operator role can list
accounts and change global role/activation, but cannot read account workflow,
credential, execution, or table content through the product API.

## 2. Data categories

| Category | Examples | Primary storage | Encryption at rest | Default retention |
|---|---|---|---|---|
| Account | Email, password hash, role, active flag, timestamps | PostgreSQL `users` | Password hashes (PBKDF2-SHA256); DB volume encryption is the operator's responsibility | Life of account; deactivation preserves rows |
| Authentication | Session JWTs, API-key hashes, MFA secret, recovery-code hashes, WebAuthn credentials | PostgreSQL / Redis | MFA secret via credential keyring; API keys hashed; JWT secret in environment | Sessions short-lived; MFA until disabled; audit history append-only |
| Workflow content | Workflow graphs, versions, templates, shares, triggers | PostgreSQL `workflows`, `workflow_versions`, `workflow_templates`, `webhooks`, schedules | DB volume encryption only | Life of workflow; soft-deleted rows retained for audit/execution history |
| Credentials | Provider API keys, OAuth tokens, signing secrets | PostgreSQL `credentials`; `workflow_auth_state`; provider webhook registrations | AES-256-GCM/Fernet keyring (`CREDENTIALS_ENCRYPTION_KEY`), separate from DB | Until deleted/replaced; key rotation supported |
| Environment secrets | Workspace variables, `Set Variable` values | PostgreSQL `environments` | Credential keyring | Until deleted |
| Execution data | Run status, node outputs, traces, errors, retries, request logs | PostgreSQL `executions`, `execution_steps`, telemetry tables | DB volume encryption only; secrets redacted from logs | `EXECUTION_RETENTION_DAYS` (default 30 days) |
| Data tables | User-defined rows and schemas | PostgreSQL data-table tables | DB volume encryption only | Until deleted |
| Knowledge / RAG | Collection metadata, chunks, embeddings, documents | PostgreSQL + pgvector | DB volume encryption only | Until collection deleted; chunk retention follows the collection |
| Audit | Login, workflow, credential, sharing, operator events | PostgreSQL `audit_events`, per-credential audit tables | DB volume encryption only | Append-only; no automatic purge by default |
| Account exports | JSON export of the account's data and metadata | Local volume/object store (`MAT_BACKUP_DIR`) | Keyring-encrypted `.json.enc` files | `ACCOUNT_EXPORT_RETENTION_DAYS` (default 30 days), max 10 files |
| Backups | PostgreSQL dumps and restore artifacts | Operator-selected path/object store | Depends on the operator's storage encryption; DB credentials key must be stored separately | `BACKUP_RETENTION_DAYS` (default 14 days) |
| Telemetry / logs | HTTP metrics, queue gauges, application logs, request telemetry | Prometheus, stdout, PostgreSQL telemetry tables | Infrastructure-dependent | Per operator policy; execution telemetry follows execution retention |
| Connector packs / generated connectors | Manifest metadata, generated source | PostgreSQL + per-user files | DB encryption; file-system permissions | Until uninstalled/deleted; per-account quotas |

## 3. Tenant boundaries

- Workflow, credential, data-table, RAG, template, branding, audit, export,
  pack, and OpenAPI-import ownership is per account.
- Organizations and workspaces are explicit collaboration containers; joining
  one does not merge account-level settings or private resources.
- Workflow sharing is explicit, revocable, and records the sharing user.
- MCP backup tools export only the caller's account; they never dump the whole
  database.
- Cross-account access attempts return `404`/`403`; a live 21/21 abuse matrix is
  recorded in [`RELEASE_EVIDENCE_2026-11-23.md`](RELEASE_EVIDENCE_2026-11-23.md).

## 4. Retention schedule

| Data | Default | How to change | Notes |
|---|---|---|---|
| Finished executions | 30 days | `EXECUTION_RETENTION_DAYS` | Maintenance daemon prunes daily |
| Account export files | 30 days, 10 per account | `ACCOUNT_EXPORT_RETENTION_DAYS`, `MAX_ACCOUNT_EXPORTS_PER_USER` | Oldest files pruned |
| PostgreSQL backups | 14 days | `BACKUP_RETENTION_DAYS`, backup job flags | Retain off-host; test restores regularly |
| Audit events | No automatic expiry | Operator DB policy | Append-only by application design; export/archive before pruning |
| Redis queue metadata | Short-lived | `QUEUE_META_TTL_S` and related settings | Executions table is authoritative |
| Sessions / refresh tokens | Token lifetime | `JWT_*` settings | Revoked on password reset/deactivation |
| Deactivated accounts | Rows retained | Manual operator process | Self-service erasure is **not implemented** |

## 5. Subprocessors and outbound flows

Flowsmith does not require a Flowsmith-operated SaaS subprocessor when
self-hosted. The operator may configure:

- LLM providers (OpenAI, Anthropic, Google, DeepSeek, Groq, OpenRouter, or a
  self-hosted endpoint). Prompts and selected context are sent to the configured
  provider.
- SMTP/email providers for notifications.
- Object storage (S3-compatible or local volume) for exports/objects.
- OAuth identity providers for SSO.
- Connector vendor APIs when a workflow invokes them.

The operator is responsible for the DPA/subprocessor terms of each configured
vendor. Outbound HTTP is SSRF-filtered and can be restricted with
`SAFE_HTTP_ALLOWED_HOSTS`/`SAFE_HTTP_ALLOWED_PORTS`.

## 6. Data-subject requests

| Right | Current capability | Gap |
|---|---|---|
| Access / portability | Account export API and UI; encrypted per-account archive | Legal review of export contents |
| Rectification | Profile/settings, credential reconnect, workflow/table editing | None identified |
| Erasure | Deactivation by operator; data retained | **No verified self-service erasure workflow** |
| Restriction / objection | Account deactivation, connector revoke | Policy/process not documented |
| Breach notification | Audit trail and operator runbooks | Legal notification templates/sign-off pending |

## 7. Open compliance items

- Counsel review of this map, the DPA, privacy policy, and security disclosure.
- Implement verified account-erasure/retention workflow before a public GDPR
  launch.
- Data-residency deployment options and customer-specific retention schedules.
- SOC 2 / ISO 27001 readiness assessment.
- Independent penetration test and remediation.
- Accessibility sign-off (automated checks do not replace manual screen-reader
  review).
