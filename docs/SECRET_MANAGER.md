# Secret Management and Rotation

**Status:** File-based `<NAME>_FILE` loading is implemented and tested for
secret-shaped settings. The application still requires an operator-selected
external manager (Docker/Kubernetes secret store, Vault, cloud secret manager)
for production deployment; that backend choice remains open.

## 1. Required secrets

| Secret | Used for | Rotation impact |
|---|---|---|
| `JWT_SECRET` | Session and service JWT signing | Invalidates all active sessions unless a dual-key window is implemented |
| `CREDENTIALS_ENCRYPTION_KEY` | Fernet envelope encryption for the credential vault | Existing credentials must be re-encrypted with the new key |
| `POSTGRES_PASSWORD` / `DATABASE_URL` | Database authentication | Coordinate with the database role and connection pool |
| `REDIS_PASSWORD` / `REDIS_URL` | Queue, rate limits, SSO exchange codes | Restart API and workers together |
| `METRICS_TOKEN` | Prometheus scrape authentication | Update the Compose/Kubernetes secret and restart Prometheus |
| Provider client IDs/secrets | OAuth and connector authentication | Rotate in the provider console and re-authorize affected connections |

Never place real values in `hubspot.config.yml`, `.env.example`, documentation,
or a container image layer. The tracked `hubspot.config.yml` is intentionally
empty; keep real HubSpot CLI values in `hubspot.config.local.yml` (ignored).
The provider token rotation procedure is in
[`HUBSPOT_TOKEN_ROTATION.md`](HUBSPOT_TOKEN_ROTATION.md).

## 2. Supported deployment patterns

### File-based secret injection (`<NAME>_FILE`)

The application can read any secret-shaped scalar setting from a mounted file
instead of a literal environment value. Use the field name in upper case plus
`_FILE`:

```env
JWT_SECRET_FILE=/run/secrets/jwt_secret
CREDENTIALS_ENCRYPTION_KEY_FILE=/run/secrets/credentials_key
DATABASE_URL_FILE=/run/secrets/database_url
REDIS_URL_FILE=/run/secrets/redis_url
METRICS_TOKEN_FILE=/run/secrets/metrics_token
SALESFORCE_CLIENT_SECRET_FILE=/run/secrets/salesforce_client_secret
```

Rules:

- A direct environment variable (`JWT_SECRET`) wins over `JWT_SECRET_FILE`.
- The file must exist, be a regular file, be no larger than 1 MiB, and be
  non-empty; otherwise startup fails closed.
- Only secret-shaped fields are eligible (`*_secret`, `*_password`, `*_token`,
  `*_api_key`, `*_private_key`, plus database/Redis URLs and the encryption key).
  An arbitrary `CORS_ORIGINS_FILE` is ignored.
- Trailing whitespace/newlines are stripped.

This is the portable path for Docker Compose secrets, Kubernetes Secret volume
mounts, and External Secrets/CSI drivers. The secret manager remains responsible
for access control, audit, and rotation.

### Docker Compose (single host)

- Keep the real values in an operator-owned file outside the repository or in a
  host secret store, with owner-only permissions.
- Inject them through the process environment or Compose `secrets`; do not bake
  them into the image.
- Set `METRICS_TOKEN` (at least 32 random characters) when the monitoring
  profile is enabled. Prometheus reads it from the Compose secret.

### Kubernetes

- Create a `Secret` from an external secret manager (Vault, AWS Secrets Manager,
  Azure Key Vault, GCP Secret Manager) using External Secrets Operator or the
  CSI Secrets Store driver.
- Reference the secret with `envFrom.secretRef` or per-key `secretKeyRef`.
- Do not commit rendered manifests containing secret values.
- Keep the database and Redis credentials in the same secret store; the chart
  should reference them rather than embedding values in `values.yaml`.

### External secret managers

A production integration must provide:

1. authenticated retrieval at startup (workload identity, not a long-lived
   bootstrap token in the image);
2. fail-closed behavior when the secret is unavailable;
3. an audit trail of secret reads;
4. a documented rotation runbook and rollback.

## 3. Rotation sequence

1. Create the new secret in the manager; keep the old value available for
   rollback.
2. For `CREDENTIALS_ENCRYPTION_KEY`, run the credential re-encryption procedure
   before removing the old key. Do not rotate the key by replacing it blindly.
3. For `JWT_SECRET`, accept a short session invalidation or implement a
   dual-key verification window first.
4. Restart the API and workers, then confirm `/api/readyz` and a login.
5. Revoke the old provider credential at the provider.
6. Record the rotation in the operations log.

## 4. Vault Agent file-injection demo (2026-11-25)

`scripts/vault_secret_demo.py` demonstrates the integration end to end:

1. starts Vault 1.18 in dev mode on the internal network;
2. stores fresh `JWT_SECRET`, `CREDENTIALS_ENCRYPTION_KEY`, `DATABASE_URL`, and
   `REDIS_URL` values in Vault KV v2;
3. runs Vault Agent with the supported `token_file` auth method and renders each
   value into `/vault/secrets/<name>` with mode `0444`;
4. creates a separate `vault_demo` database and Redis logical DB 10;
5. starts an isolated Flowsmith app with **only** the rendered `*_FILE` inputs
   (`JWT_SECRET_FILE`, `CREDENTIALS_ENCRYPTION_KEY_FILE`, `DATABASE_URL_FILE`,
   `REDIS_URL_FILE`);
6. verifies `/api/health`, `/api/readyz` (postgres/schema/redis all `ok`), and a
   real credential create/list/delete round-trip through the Vault-provided
   encryption key;
7. removes the demo app, Agent, Vault container, volume, database, and temporary
   files.

The demo passed on 2026-11-25. It is an integration proof, not a production
Vault deployment: production still needs persistent storage, TLS, and a
non-root auth method (AppRole/Kubernetes workload identity).

## 5. Remaining launch gate

`D10` is closed for the app-side integration. Before production, deploy the
chosen Vault/cloud backend with HA, TLS, audit logging, and workload identity,
then repeat the fail-closed and rotation checks. Pre-commit scanning
(`.pre-commit-config.yaml`) is configured; it does not revoke a credential that
was already exposed.

## 6. Database credential-storage audit (2026-11-25)

Verified directly against the running PostgreSQL database:

- `credentials.data`: **233/233 rows** are Fernet ciphertext (`k0:`); zero
  plaintext `pat-`, `refresh_token`, or `password` strings in the column.
- `oauth_states.client_secret`: encrypted (`k0:`) where present.
- `users.mfa_secret`, `environments.value`, and
  `provider_webhook_registrations.signing_secret` are encrypted when populated;
  the current database has zero populated rows for these fields.
- `users.password_hash` and `password_reset_tokens.token_hash` are hashes, not
  plaintext.
- `workflows.data`, `executions.trace`, `executions.results`,
  `executions.error`, and `credential_audit_events.details` had **zero** hits
  for the known shared HubSpot token or its placeholder.
- `auth_sessions.token_jti` is a random session identifier, not a credential
  secret; it is not encrypted.

**Caveats:** credential names/types/owners are plaintext metadata; the
encryption key lives outside the database (`CREDENTIALS_ENCRYPTION_KEY`,
`_FILE`, or Vault), so database and key must be protected separately. A database
backup contains the same ciphertext, not plaintext, but should still be
access-controlled. User-entered workflow/execution payloads can contain
secrets if a user puts them there explicitly; the credential vault does not
inject plaintext credentials into workflow data.
