# Data Processing and Privacy Review Checklist

**Status:** Engineering checklist prepared for legal/client review (gate G4).
This is not a DPA and does not constitute legal advice.

## 1. Data categories

| Category | Examples | Storage |
|---|---|---|
| Account and identity | Email, role, organization/workspace membership, sessions, MFA/passkey metadata | PostgreSQL |
| Workflow content | Workflow definitions, node parameters, expressions, templates | PostgreSQL |
| Execution data | Trigger payloads, step inputs/outputs, errors, logs, traces | PostgreSQL; optional object store |
| Credentials | Encrypted connector secrets and OAuth tokens | PostgreSQL ciphertext; encryption key outside DB |
| Files | Uploads, exports, generated documents | Local volume or S3-compatible endpoint |
| Audit data | Login, credential, approval, admin, and security events | PostgreSQL |
| AI data | Prompts, retrieved context, agent memory, model responses | PostgreSQL and provider API calls |
| Telemetry | Metrics, traces, operational logs | Prometheus/Grafana/OTLP backends |

## 2. Decisions required before launch

- Data residency: which country/region hosts PostgreSQL, object storage, Redis,
  backups, and observability data?
- Retention: execution payloads, logs, audit events, files, backups, and AI
  memory. The product supports pruning; the customer must choose windows.
- Subprocessors: cloud host, object storage, email/SMTP, AI providers, and any
  managed monitoring. List them in the DPA.
- Cross-border transfers: legal mechanism for AI/provider calls and support
  access.
- Customer data ownership and export/deletion procedures.
- Breach notification window and contact path.
- Support access: whether Flowsmith staff may access customer data, under what
  approval and audit trail.
- Backups: encryption, retention, restore testing, and deletion on termination.
- AI provider terms: whether prompts/responses are used for model training;
  configure zero-retention/enterprise endpoints where available.
- Sensitive data: whether the customer will process PHI, card data, government
  IDs, or other regulated categories. The launch scope assumes no PHI/PCI data
  unless a separate agreement is signed.

## 3. Product controls to confirm

- Credential vault encryption and key separation.
- Tenant/workspace isolation and view-only redaction.
- Audit log retention and access.
- Execution-data pruning and file deletion.
- Log redaction for secrets; no plaintext credentials in traces.
- Backup encryption and restore procedure.
- Data export and account/workspace deletion.

## 4. Open items

Legal review, signed DPA, subprocessor list, retention values, and the customer's
regulatory classification remain external. Record the approved values in the
deployment runbook before launch.
