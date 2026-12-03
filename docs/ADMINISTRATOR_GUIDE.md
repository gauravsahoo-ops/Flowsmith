# Flowsmith Administrator Guide

**Audience:** Platform administrators, SREs, security operators, and deployment engineers  
**Applies to:** Flowsmith 1.6.0 and the current `main` tree (revision `4339430`, 2026-11-16)  
**Companion documents:** [Deployment](DEPLOYMENT.md), [Security model](SECURITY_MODEL.md), [Observability](OBSERVABILITY.md), [Project status](PROJECT_STATUS_2026-11-17.md)

> **Current environment note:** the local Docker stack in this repository was
> last verified with `APP_ENV=development`. The production-mode and staging
> rebuild is an open launch gate. Do not treat the local development profile as
> production validation.

---

## 1. What you are administering

Flowsmith is a self-hosted integration and automation platform. A deployment
consists of:

- **API/UI process** (`app`) - FastAPI, built React frontend, websocket stream.
- **Worker process** (`worker`) - external queue consumer; stateless.
- **PostgreSQL 16 + pgvector** - system of record, execution state, credentials,
  approval records, outbox, RAG vectors.
- **Redis 7** - queue transport, cache, event bus.
- **Optional MinIO/S3** - object storage for files and attachments.
- **Optional Prometheus/Grafana** - monitoring profile.
- **Migration job** (`migrate`) - Alembic upgrade to head before app/worker start.

The API and worker run the same image and source tree. Multiple workers can run
behind the same Redis/PostgreSQL pair. The database is authoritative; Redis is
transport and cache.

---

## 2. Deployment options

| Option | Use case | Entry point |
|---|---|---|
| Docker Compose (root) | Single-host evaluation, staging, small production | [`docker-compose.yml`](../docker-compose.yml) |
| Staging Compose | Staging with production-mode env and no host-exposed DB/Redis ports | [`docker-compose.staging.yml`](../docker-compose.staging.yml) |
| Kubernetes / Helm | Production, scaling, HPA/PDB, external PostgreSQL/Redis | [`deploy/helm/flowsmith`](../deploy/helm/flowsmith) |
| Windows launcher | Local Windows development | [`start.bat`](../start.bat), [`stop.bat`](../stop.bat) |
| Local dev servers | Backend + Vite | `backend` and `frontend` commands in [`README.md`](../README.md) |

### 2.1 Ports and exposure

| Service | Default | Exposure |
|---|---|---|
| App | `8000` | Loopback or reverse proxy; never expose PostgreSQL/Redis publicly |
| PostgreSQL | `5432` | Loopback only |
| Redis | `6379` | Loopback only; require a password in production |
| MinIO | optional | Loopback only |
| Prometheus | `9090` | Monitoring profile; loopback only |
| Grafana | `3000` | Monitoring profile; loopback only |

Put the app behind a TLS-terminating reverse proxy (Caddy, NGINX, ingress) and
forward websocket upgrades for `/ws/`. Set `CORS_ORIGINS` to the exact public
origin; wildcards are rejected in production.

---

## 3. Prerequisites

- Linux host or Docker Desktop with at least 4 vCPU, 8 GB RAM, and 40 GB disk
  for a small deployment. Size production from
  [`DEPLOYMENT_REQUIREMENTS.md`](DEPLOYMENT_REQUIREMENTS.md).
- Docker Engine 24+ and Compose v2, or Kubernetes 1.27+ with Helm 3.
- PostgreSQL 16 with the `vector` extension if you use an external database.
- A DNS name and TLS certificate for the public URL.
- SMTP credentials if you want password reset and alert email.
- Provider OAuth applications for each external service you intend to connect.

---

## 4. First boot

### 4.1 Create the environment file

```bash
cp .env.production .env
# or copy .env.example for local development
```

Generate secrets:

```bash
python scripts/generate_production_secrets.py
```

At minimum set:

```env
APP_ENV=production
PUBLIC_URL=https://flowsmith.example.com
JWT_SECRET=<at least 32 bytes of high-entropy random data>
CREDENTIALS_ENCRYPTION_KEY=<Fernet key; comma-separate old keys during rotation>
POSTGRES_PASSWORD=<strong unique password>
REDIS_PASSWORD=<strong unique password>
CORS_ORIGINS=https://flowsmith.example.com
```

`APP_ENV=production` makes the startup validator reject weak JWT secrets, short
encryption keys, default database passwords, wildcard CORS, and unauthenticated
Redis where required. Do not disable these checks.

### 4.2 Start the stack

```bash
docker compose up -d --build
```

The `migrate` service runs first and must exit 0. Then `app` and `worker` start.

```bash
docker compose ps
docker compose logs -f migrate
docker compose logs -f app
```

### 4.3 Verify health

```bash
curl -s http://127.0.0.1:8000/api/health
curl -s http://127.0.0.1:8000/api/readyz
```

Expected readiness includes PostgreSQL, schema revision, and Redis checks:

```json
{"data":{"status":"ready","checks":{"postgres":"ok","schema":"ok (<head>)","redis":"ok","outbox_relay":"disabled"}}}
```

`outbox_relay: disabled` is expected unless `OUTBOX_RELAY_ENABLED` is set. See
[`ORCHESTRATION_RUNTIME.md`](ORCHESTRATION_RUNTIME.md).

### 4.4 Create the first account

Registration is controlled by `REGISTRATION_MODE` (`open`, `invite`, or
`closed`). Every authenticated account is its own tenant: branding, audit
history, templates, generated connectors/packs, and account exports are
private to that user. Organizations and workspaces remain explicit
collaboration containers for workflows but do not merge account settings.
Users can install connector packs and import OpenAPI connectors for their own
account without an administrator. The instance `admin` role is limited to
platform account safety (listing accounts and changing global activation) and
is also used for SCIM/LDAP role mapping.

For a closed deployment:

1. Set `REGISTRATION_MODE` to the invite/closed mode required by your policy.
2. Generate a bootstrap token with `openssl rand -hex 32` or the secret
   generator script.
3. Register the first account through the UI or `POST /api/auth/register`
   with the bootstrap token.
4. Immediately switch to closed/invite registration and store the token in your
   secret manager only if a recovery path requires it.

See [`DEPLOYMENT.md`](DEPLOYMENT.md) section 3 for the exact variable names and
current bootstrap behavior.

---

## 5. Configuration reference

The full list is in [`backend/.env.example`](../backend/.env.example) and
[`DEPLOYMENT.md`](DEPLOYMENT.md). The highest-impact settings:

| Variable | Purpose |
|---|---|
| `APP_ENV` | `development`, `staging`, or `production`; controls validation and debug behavior |
| `PUBLIC_URL` | Public origin used in links, OAuth redirects, and emails |
| `HOST` / `PORT` | Bind address and port |
| `SERVE_FRONTEND` | Serve the built frontend from the API process |
| `CORS_ORIGINS` | Exact allowed origins; never `*` in production |
| `TRUSTED_PROXIES` | Reverse proxies whose `X-Forwarded-For` is trusted |
| `REGISTRATION_MODE` | Open, invite, or closed registration |
| `JWT_SECRET` | Session token signing key |
| `METRICS_TOKEN` | Optional static bearer token for Prometheus; metrics-only scope |
| `CREDENTIALS_ENCRYPTION_KEY` | Credential vault key; comma-separated keyring for rotation |
| `POSTGRES_PASSWORD` / `REDIS_PASSWORD` | Infrastructure credentials |
| `QUEUE_MAX_ATTEMPTS` | Retry ceiling for queue jobs |
| `QUEUE_RETRY_BACKOFF_BASE_S` / `..._MAX_S` | Exponential backoff bounds |
| `OBJECT_STORE_BACKEND` | `local`, `s3`, or compatible object store |
| `SMTP_*` / `MAIL_FROM` | Password reset and alert email |
| `SALESFORCE_*`, `DYNAMICS_CRM_*`, `HUBSPOT_*`, `GOOGLE_*` | Provider OAuth app configuration |
| `SAML_*`, `OIDC_*`, `LDAP_*`, `SCIM_*` | Enterprise identity configuration |
| `OUTBOX_RELAY_ENABLED` | Start the transactional outbox relay |
| `MCP_STDIO_*` | MCP sandbox backend and limits |

Secret-manager options, rotation sequencing, file-based `<NAME>_FILE`
injection, and the remaining launch gate are documented in
[`SECRET_MANAGER.md`](SECRET_MANAGER.md).

Changing a secret in `.env` requires a restart. Changing the credential
encryption key requires the rotation procedure, not a plain restart.

---

## 6. Database administration

### 6.1 Migrations

Alembic is the only supported schema migration mechanism. The app startup path
also verifies and synchronizes schema revisions, but operators should still run
migrations explicitly before a production rollout:

```bash
cd backend
python -m alembic upgrade head
python -m alembic current
python scripts/check_schema_parity.py
```

The migration job in Compose runs the same upgrade. A non-zero `migrate` exit
must block the rollout.

### 6.2 Schema parity

`check_schema_parity.py` compares SQLAlchemy model metadata with the migrated
database. On 2026-11-17 it reported:

```
OK: migrations match models (58 tables).
```

Treat a parity failure as a release blocker.

### 6.3 Retention

Execution traces, events, and files have retention settings. Confirm the
retention window with the business owner before production. Pruning jobs remove
old traces and artifacts; they do not remove audit events required for
compliance unless configured explicitly.

### 6.4 Backups

Use the streaming backup utility:

```bash
python scripts/backup_db.py
```

It writes a compressed `.sql.gz` under `backups/` by default. For production:

- run on a schedule (daily minimum, plus before every upgrade);
- copy backups to off-host storage;
- encrypt backups at rest;
- test restore quarterly or before a major release;
- store `CREDENTIALS_ENCRYPTION_KEY` separately from the database backup; without
  it, encrypted credentials cannot be recovered.

See [`DEPLOYMENT.md`](DEPLOYMENT.md) section 6 for restore and DR procedures.

---

## 7. Identity and access

### 7.1 Roles and tenancy

Flowsmith uses organizations, workspaces, workspace memberships, and workflow
shares. The core roles are owner, admin, editor, and viewer. A viewer must not
receive raw node secrets or full execution payloads; the API redacts based on
the caller's role and share relationship.

Administrators should:

- keep one break-glass local operator account for server recovery;
- use SSO for normal users;
- review workspace membership quarterly;
- remove departed users and revoke their sessions and API keys;
- review workflow shares, especially public or cross-workspace shares.

### 7.2 MFA and passkeys

TOTP MFA and WebAuthn/passkeys are available per user. Organizations can require
MFA for password and LDAP sign-ins. Enforce this before inviting production
users. See [`MFA.md`](MFA.md) and [`WEBAUTHN.md`](WEBAUTHN.md).

### 7.3 SSO and provisioning

| Capability | Document | Notes |
|---|---|---|
| SAML 2.0 | [`SAML.md`](SAML.md) | Signed/encrypted assertions, SLO, JIT provisioning, group-to-role mapping |
| OIDC | `backend/app/api/sso.py` and settings | Configure issuer/client/secret; verify callback URL |
| LDAP / Active Directory | [`LDAP.md`](LDAP.md) | Service-account search, user bind, JIT, group mapping, optional refresh |
| SCIM 2.0 | [`SCIM.md`](SCIM.md) | Users and groups; dedicated bearer token; do not reuse `JWT_SECRET` |
| MFA | [`MFA.md`](MFA.md) | TOTP, recovery codes, policy |
| Passkeys | [`WEBAUTHN.md`](WEBAUTHN.md) | RP ID/origin validation, conditional UI |

**Security note:** SSO/SAML callbacks now use a short-lived, single-use,
browser-bound exchange code. The session JWT is never placed in the URL. Keep
HTTPS/TLS termination and exact CORS origins configured; the exchange requires
Redis to be available.

### 7.4 API keys and sessions

API keys are created in Settings -> API Keys. The secret is shown once. Store it
in a secret manager. Revoke keys immediately on suspected exposure. Users can
view and revoke active sessions in Settings -> Security & Sessions.

### 7.5 Account quotas and operator safeguards

Each account is its own tenant. Configure the caps in `.env`:

| Setting | Default | Purpose |
|---|---:|---|
| `MAX_CONNECTOR_PACKS_PER_USER` | 20 | Installed packs per account |
| `MAX_GENERATED_CONNECTORS_PER_USER` | 50 | OpenAPI-imported connectors per account |
| `MAX_ACCOUNT_EXPORTS_PER_USER` | 10 | Encrypted account exports retained |
| `ACCOUNT_EXPORT_RETENTION_DAYS` | 30 | Export retention window |
| `MAX_USER_TEMPLATES` | 500 | User-created templates per account |

Exceeding a quota returns `429 Too Many Requests`. Account exports are encrypted
at rest with the credential keyring and contain no credential secrets.

In production, `OPERATOR_MFA_REQUIRED=true` blocks platform-operator changes to
another account unless the operator has MFA enrolled. Operator role/activation
changes are written to both the operator's audit trail and the affected
account's audit trail.

#### Operator MFA enrollment and recovery

1. Enroll the operator account from **Settings -> Multi-Factor Authentication**
   with the current password and a TOTP code.
2. Store the ten one-time recovery codes offline: one sealed copy in the
   break-glass safe and one with the on-call operator. They are shown once.
3. Keep a separate local break-glass operator account with MFA enabled and a
   sealed recovery code. Do not share it with normal day-to-day use.
4. Test one recovery code per quarter in staging and record the result.
5. If an operator loses the authenticator, use an unused recovery code. If all
   codes are lost, use the break-glass operator to create/restore access; if no
   operator can authenticate, follow the two-person database break-glass
   procedure below and review the audit trail afterward.

Last-resort database break-glass (two-person approval, production maintenance
window only):

```sql
-- Confirm the account first; this does not grant access to other tenants.
SELECT id, email, role, mfa_enabled FROM users WHERE email = '<operator-email>';
UPDATE users
SET mfa_enabled = false, mfa_secret = NULL, mfa_recovery_hashes = NULL
WHERE email = '<operator-email>';
```

Re-enroll MFA immediately after login. Never disable
`OPERATOR_MFA_REQUIRED` as a recovery shortcut.

---

## 8. Credential vault and provider OAuth

### 8.1 Credential handling

Credentials are encrypted at rest with the configured keyring. The API returns
metadata only, never plaintext secret values. OAuth state is short-lived,
provider-scoped, and single-use. Blank or masked secret fields preserve the
existing value rather than overwriting it.

### 8.2 Provider OAuth applications

For each provider, create an OAuth application in the vendor console and set the
client ID, secret, and redirect URI. Use the exact redirect URI shown by
Flowsmith, including scheme, host, port, and path.

| Provider | Redirect pattern (example) |
|---|---|
| Salesforce | `https://flowsmith.example.com/api/auth/salesforce/callback` |
| Dynamics 365 | `https://flowsmith.example.com/api/auth/dynamics_crm/callback` |
| HubSpot | `https://flowsmith.example.com/api/auth/hubspot/callback` |
| Google | `https://flowsmith.example.com/api/auth/google/callback` |

Provider-specific setup is in the credential modal and the deployment docs.
Store vendor client secrets in a secret manager and inject them at deploy time.

### 8.3 Key rotation

Use the rotation utility rather than replacing the key in place:

```bash
# 1. Generate a candidate key (no data changes)
python scripts/rotate_encryption_key.py --prepare

# 2. Prepend to CREDENTIALS_ENCRYPTION_KEY as NEW_KEY,OLD_KEY and restart
docker compose restart app worker

# 3. Dry-run, then apply
python scripts/rotate_encryption_key.py
python scripts/rotate_encryption_key.py --apply
```

`--apply` re-encrypts credentials, environment values, MFA secrets, workflow
auth state, provider webhook signing secrets, pending agent checkpoints, and
encrypted account exports. It refuses to run with a single key. Verify the app
and remove the old key after the rollback window. See
[`DEPLOYMENT.md`](DEPLOYMENT.md) section 5.

### 8.4 Credential incidents

If a credential may be exposed:

1. revoke/rotate it at the provider;
2. delete or reconnect the Flowsmith credential;
3. revoke affected sessions and API keys;
4. inspect the audit trail and execution traces;
5. rotate the credential-vault key if ciphertext may have been copied;
6. record the incident and notify according to policy.

---

## 9. Connector administration

### 9.1 Current populations

| Kind | Count | Meaning |
|---|---:|---|
| Native | 309 | Hand-written vendor connectors and native REST/SigV4/OAuth2/protocol batches |
| Native aliases | 212 | Compatibility aliases backed by native nodes/connectors/triggers, hidden from marketplace |
| Generated | 0 | No runtime-generated connectors remain |
| Catalog-only | 1 | Internal fixture only |
| Deprecated | 5 | Hidden retired/unsafe/non-applicable compatibility entries |
| Registered names | 527 | Includes aliases, deprecated, and internal entries |
| Visible marketplace | 303 | Full native connectors only |
| Node keys | 188 | Runtime node types |
| Declared operations | 1,847 | Operations across the registry |

Source of truth: [`CONNECTOR_STATUS.md`](CONNECTOR_STATUS.md) and
`backend/scripts/connector_status.py`.

**Do not describe all 527 names as live-certified connectors.** Native and
generated connectors are contract-tested; live vendor certification depends on
real credentials and evidence. Catalog-only entries are not vendor-specific
integrations.

### 9.2 OpenAPI and cURL import

Any signed-in user can import OpenAPI 3.0/Swagger specs and cURL commands from
the Integrations page. The generated connector is private to that account and
is subject to the same credential and egress policy as native connectors.

### 9.3 Connector packs

Connector packs bundle an OpenAPI connector with starter templates. The current
implementation supports:

- install/upgrade/uninstall private to the signed-in account;
- Ed25519-signed remote manifests and registry indexes;
- trusted/revoked keys;
- dependency checks;
- upgrade, uninstall, and rollback handling;
- cross-process reconciliation within about 10 seconds.

There is no Flowsmith-hosted public marketplace or moderation service yet. Treat
pack installation as a privileged supply-chain operation. See
[`CONNECTOR_PACKS.md`](CONNECTOR_PACKS.md).

### 9.4 Knowledge and RAG embeddings

Data Tables are part of the core platform and work without optional AI extras.
Knowledge/RAG semantic search requires the AI extra:

```bash
pip install -r backend/requirements-ai.txt
```

The default production image installs CPU PyTorch, `sentence-transformers`, and
the `all-MiniLM-L6-v2` model at build time. The image runs with
`HF_HUB_OFFLINE=1` / `TRANSFORMERS_OFFLINE=1`, so Hub access is disabled and
startup/inference load the baked model from cache, including air-gapped hosts. The app and worker preload the model
during startup (allow ~30-60s before readiness; the container health check has
a 150s start period). After that, ingest/query are sub-second.

If you build a slim image without the AI extra, `GET /api/rag/status` reports
`semantic_available: false`, the Knowledge tab is hidden, and direct navigation
shows an installation notice. The development hash fallback is for
tests/offline demos only and is not semantic; do not present it as production
Knowledge.

---

## 10. Workspaces, environments, and promotion

- **Workspace** - the main isolation boundary for workflows, credentials,
  variables, data tables, files, and RAG collections.
- **Environment** - development, testing, staging, or production; environment
  variables are encrypted and scoped.
- **Promotion** - validates the workflow graph and moves a version between
  environments. Credential names/IDs must exist in the target environment.

Before promoting:

1. confirm every referenced credential exists in the target environment;
2. confirm environment variables are present;
3. run the workflow in staging with representative data;
4. review the version diff;
5. promote and verify the target trigger registration.

Known limitation: the promotion flow does not yet provide a full visual
credential-mapping matrix. Treat missing target credentials as a pre-promotion
checklist item.

---

## 11. Workflow operations

### 11.1 Approvals

Approval nodes suspend the run in PostgreSQL. Approvers use the Approvals page or
the API. Approval records support quorum, separation of duties, TTL, and a
single-use decision nonce. Expired approvals follow the configured run policy.

### 11.2 Schedules and triggers

Schedules are stored in the database and processed by the scheduler. Provider
webhooks may be auto-registered for supported providers. Verify trigger
registration after a domain or TLS change. Slack remains dashboard-only for
webhook registration.

### 11.3 Retries and cancellation

Queue retries use exponential backoff with jitter. Cancellation is cooperative:
the API marks the run `cancelling`, and the worker observes the durable flag.
A node in flight may finish before cancellation takes effect.

### 11.4 Error workflows

An error workflow can be configured at workflow or workspace level. Handler runs
do not cascade; an error in an error handler does not start another handler.

---

## 12. Observability

### 12.1 Health and readiness

| Endpoint | Purpose |
|---|---|
| `GET /api/health` | Liveness; returns version and uptime |
| `GET /api/readyz` | Readiness; PostgreSQL, schema, Redis, outbox relay status |
| `GET /api/metrics` | Prometheus/OpenTelemetry metrics |

Readiness returns non-200 until required dependencies and startup stages are
complete. Use it for load-balancer and Kubernetes probes, not liveness.

### 12.2 Logs and metrics

Structured JSON logs are enabled by `LOG_FORMAT=json`. Do not log secrets; the
redaction layer is best-effort and key-name based. Metrics include HTTP latency,
queue depth, worker concurrency, execution duration, and approval decisions.

### 12.3 Monitoring profile

```bash
docker compose --profile monitoring up -d
```

Prometheus and Grafana bind to loopback by default. Set strong
`GRAFANA_USER`/`GRAFANA_PASSWORD`; Compose refuses the default admin/admin
credentials. Set `METRICS_TOKEN` to a random value of at least 32 characters so
Prometheus can authenticate to `/api/metrics`; the token is scoped to metrics
only. See [`OBSERVABILITY.md`](OBSERVABILITY.md) and the
[`LOGS_MONITORING_OPERATIONS.md`](LOGS_MONITORING_OPERATIONS.md) runbook.

### 12.4 Outbox relay

Set `OUTBOX_RELAY_ENABLED=true` only after the Redis event consumer and
monitoring are ready. Confirm `/api/readyz` reports `outbox_relay: ok`. If the
relay is disabled, the durable outbox still records events, but they are not
published to the event bus.

---

## 13. Backup, restore, and disaster recovery

### 13.1 What to back up

- PostgreSQL database (all state, including encrypted credentials);
- `CREDENTIALS_ENCRYPTION_KEY` (separate secret store);
- object store bucket or local object-store volume;
- environment configuration and connector-pack signing keys;
- TLS certificates and reverse-proxy configuration.

### 13.2 Restore drill

```bash
python scripts/backup_db.py backup
python scripts/backup_db.py list
# restore into an isolated database first
python scripts/backup_db.py restore backups/<file>.sql.gz
```

The exact subcommands are `backup`, `restore`, `list`, and `prune`; use
`python scripts/backup_db.py <command> --help` for flags. A restore is not
complete until:

1. schema parity passes;
2. a test user can log in;
3. a credential decrypts;
4. a workflow runs;
5. an execution trace and audit event appear.

Run `backend/scripts/dr_drill.py` or the disaster-recovery test suite in a
staging environment before relying on the backup.

---

## 14. Upgrades and rollback

### 14.1 Upgrade procedure

1. Read [`CHANGELOG.md`](../CHANGELOG.md).
2. Back up the database and object store.
3. Pull/build the new image.
4. Run `migrate` to head.
5. Start `app` and `worker`.
6. Verify `/api/health` and `/api/readyz`.
7. Run a smoke workflow and check the execution trace.
8. Keep the previous image and database backup until the rollback window ends.

### 14.2 Rollback

- Application rollback: redeploy the previous image.
- Schema rollback: `alembic downgrade -1` only if the migration is reversible and
  the data impact is understood. Prefer restore-from-backup for destructive
  migrations.
- Credential rollback: keep the old encryption key in the keyring until all
  credentials have been re-encrypted and verified.

### 14.3 Release gates

Do not promote to production until the gates in
[`LAUNCH_READINESS_CHECKLIST.md`](LAUNCH_READINESS_CHECKLIST.md) are closed,
including the staging/production-mode rebuild and live vendor evidence.

---

## 15. Security hardening checklist

- [ ] `APP_ENV=production` and startup validation passes.
- [ ] `JWT_SECRET` and `CREDENTIALS_ENCRYPTION_KEY` are high-entropy and stored
      outside the repository.
- [ ] PostgreSQL and Redis are not publicly exposed.
- [ ] TLS terminates at a trusted reverse proxy; HSTS is enabled.
- [ ] `CORS_ORIGINS` is an exact allowlist.
- [ ] `REGISTRATION_MODE` is closed or invite-only.
- [ ] MFA is enforced for accounts with server/operator access.
- [ ] SSO/SAML metadata is validated; browser-bound exchange and session cleanup are verified.
- [ ] API keys and sessions are reviewed and rotated.
- [ ] Connector-pack signing keys are trusted and revocation is configured.
- [ ] Outbound HTTP uses the SSRF policy; do not add blanket host exemptions.
- [ ] MCP stdio uses Docker sandboxing in production, with digest pinning and
      `--network none`.
- [ ] SSH host keys and SMTP/IMAP CA policy are explicitly configured.
- [ ] Backups are encrypted, off-host, and restore-tested.
- [ ] Audit logs are retained according to policy.
- [ ] Access review completed for users, workspaces, and shares.

---

## 16. Troubleshooting runbooks

| Symptom | First checks | Likely action |
|---|---|---|
| App unhealthy | `docker compose ps`, app logs, `/api/health` | Check startup stage, secrets, database connectivity |
| Readiness 503 | `/api/readyz` checks | Fix PostgreSQL/Redis/schema; check migration exit code |
| Worker not processing | worker logs, queue depth, heartbeat, `QUEUE_EMBEDDED_CONSUMER` | Restart worker; check Redis; check stale-job reaper |
| Executions stuck queued | scheduler/worker logs, job state | Verify worker is running and Redis reachable |
| Execution stuck running | trace, worker heartbeat, cancellation flag | Check external API timeout; cancel and retry; inspect node logs |
| OAuth connect fails | redirect URI, client ID/secret, state cookie | Match exact redirect; check provider app config; retry |
| Credential decrypt fails | keyring, rotation history, backup | Restore correct key; do not delete credentials |
| Connector 401/403 | credential scopes, vendor app permissions | Reconnect with required scopes; check vendor-side access |
| HubSpot custom objects 403 | token scopes | Add `crm.schemas.custom.read` or equivalent; standard objects still work |
| Connector pack install fails | signature, trusted keys, dependencies | Verify manifest signature and dependency versions |
| Outbox events not published | `OUTBOX_RELAY_ENABLED`, `/api/readyz` | Enable relay after consumer is ready |
| MCP Docker sandbox fails | Docker CLI, digest, image allowlist, network | Follow [`MCP_SANDBOX_DEPLOYMENT.md`](MCP_SANDBOX_DEPLOYMENT.md); do not fall back to unsandboxed |
| High memory | worker/app limits, large payloads, archive limits | Cap payload sizes; scale workers; inspect traces |
| Login loop after SSO | clock skew, audience, ACS URL, exchange cookie, Redis | Check IdP clock and SAML settings; verify Redis and HTTPS; review SSO logs |

---

## 17. Support and escalation

For production incidents:

1. capture `/api/health`, `/api/readyz`, `docker compose ps`, and recent app and
   worker logs;
2. identify the execution ID and workflow ID;
3. export the execution trace (redacted) and relevant audit events;
4. do not paste credentials, tokens, or raw customer payloads into tickets;
5. escalate security incidents to the security owner immediately.

For release decisions, use
[`LAUNCH_READINESS_CHECKLIST.md`](LAUNCH_READINESS_CHECKLIST.md) and the current
[`PROJECT_STATUS_2026-11-17.md`](PROJECT_STATUS_2026-11-17.md). Do not rely on
historical audit documents that predate the current tree.
