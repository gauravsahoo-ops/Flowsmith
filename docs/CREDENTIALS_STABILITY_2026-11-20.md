# Credentials Area Stability - 2026-11-20

> **Historical snapshot.** The credential catalog was subsequently pruned from
> 837/712 entries to **305 connector/node-backed types** on 2026-12-01. See
> [`CONNECTOR_STATUS.md`](CONNECTOR_STATUS.md) for current counts.

Scope: the HubSpot reconnect failure, the stuck authorization popup, per-credential
auth labeling, and live testing of every credential in the reporting account.

## Root causes

1. **HubSpot private-token credentials were treated as OAuth.**
   The account has two HubSpot credentials:
   - `HubSpot account static` — private app token only.
   - `HubSpot account` — private app token plus a stale refresh token.
   Both were labeled **OAuth 2.0 + Refresh Token / Auto-renew** and the
   Reconnect button launched an OAuth flow.

2. **The reconnect popup was never closed on failure.**
   `handleOAuth` caught the error and showed it on the page, but left the
   `about:blank` popup open on the “Checking active session…” spinner.

3. **Test Connection used a generic OAuth2 presence check.**
   `CREDENTIAL_PROVIDER["hubspot"]` resolved to the generic `oauth2` provider,
   so a private-token credential failed with “OAuth2 requires access_token or
   refresh_token”, while a private+refresh credential passed without any live
   HubSpot call.

## Fixes

### Backend

- Added per-credential auth metadata to every credential list/create/update:
  ```text
  auth_method       Private app token | OAuth 2.0 + Refresh Token | OAuth 2.0 | API Key
  credential_mode   private_token | oauth_refresh | oauth | api_key | unknown
  can_reconnect     false for private tokens and expired refresh tokens
  supports_refresh  true only for a usable refresh token
  token_expired     true when expires_at is in the past
  reauth_required   true when the refresh token is dead or the token expired
  ```
- Private-token reconnect is now a safe no-op:
  ```json
  {"ok": true, "refreshed": false, "action": "none",
   "message": "Credential '…' uses a private app token; it does not need reconnection. Use Test Connection to verify it."}
  ```
- OAuth credentials with missing app configuration return `action: "configure"`
  instead of starting a doomed popup.
- Static secrets (SMTP/API keys) return `action: "edit"`.
- Test Connection now prefers the connector-owned live probe. HubSpot is
  verified against `GET /crm/v3/objects/contacts`, not just token presence.
- Expired/unrefreshable credentials are surfaced with `expired: true`, so the
  UI shows **Reconnect Required** instead of **Connected**.

### Frontend

- `handleReconnect` handles `none` / `edit` / `configure` actions.
- `handleOAuth` closes the popup on every error and on the 120s timeout.
- Credential rows show the per-credential auth method and a **Private token**
  badge; **Auto-renew** only appears when a usable refresh token exists.
- Private-token HubSpot rows show **Update Token**, which opens the edit modal.
- **Edit Credential** is now available for private-token HubSpot credentials.
- The status pill prioritizes `expired` over a stale `CONNECTED` policy state.

## Live results for the reporting account

| Credential | Type | Result |
|---|---|---|
| `HubSpot account static` (`cred_9b36f8f16e00`) | Private app token | **PASS** — live CRM read, 6 object types |
| `HubSpot account` (`cred_c21813d0496b`) | Private token + stale refresh | **PASS** — live CRM read, private token wins |
| `Salesforce (gopendra…)` (`cred_47ccbf20866a`) | OAuth + refresh | **PASS** after auto-refresh — the access token had expired, the refresh token was valid, and the background refresh succeeded |

Both HubSpot reconnects now return `action: "none"` and do not open a popup.
Salesforce initially reported `reauth_required: true`; a background refresh
then succeeded, and a live test now returns **Successfully connected to
Salesforce**. The row clears back to Connected / Auto-renew.

## Test evidence

```text
Credential backend suites                 89 passed
Credential/probe regression suite         48 passed
  test_credentials.py
  test_credential_auto_reconnect.py
  test_connector_credential_test.py
  test_credential_management_system.py
  test_credentials_engine.py
  test_oauth_credential_refresh.py
  test_activated_credentials.py
  test_salesforce_credentials.py
  test_credentials_and_auth_audit.py

Frontend production build                 PASS
Frontend lint                             PASS
CredentialsPage unit tests                6 passed
```

## Broader credential-type sweep

The catalog contains **837 credential types** (391 predefined), all marked
implemented:

```text
API Key                    557
OAuth 2.0                  225
Bearer Token                24
OAuth 2.0 + Refresh Token   10
Basic Auth                   8
Client Credentials / S2S     4
Username + Password          4
Custom Header                3
Service Account / JWT        1
OAuth 1.0                    1
```

A sweep with a temporary user tested local services and representative SaaS
types with fake tokens:

| Type | Expected | Result |
|---|---|---|
| PostgreSQL | pass | **PASS** — `SELECT 1 OK` |
| Redis | pass | **PASS** — `PONG` |
| Stripe (fake key) | clean fail | **PASS** — `401 Invalid API Key` |
| GitHub (fake token) | clean fail | **PASS** — `401 Bad credentials` |
| Slack (fake token) | clean fail | **PASS** — `invalid_auth` |
| Notion (fake token) | clean fail | **PASS** — `401 API token is invalid` |
| Airtable (fake token) | clean fail | **PASS** — `401 Authentication required` |
| Jira (fake site/token) | clean fail | **PASS** — `404` from the fake site |

The sweep found and fixed two real issues:

1. **Trigger connectors produced false positives.** Stripe/GitHub fake tokens
   passed because the probe picked a `*_trigger` connector whose
   `test_connection` only validated the schema. Trigger connectors are now
   skipped for credential probes, and the real action connectors implement
   live probes:
   - Stripe → `GET /v1/balance`
   - GitHub → `GET /user`
   - Slack → `POST /api/auth.test`
   - Notion → `GET /v1/users/me`
   - Airtable → `GET /v1/meta/whoami`
2. **Probe URL construction was wrong** (`/v1/v1/...` and a missing slash).
   The paths now use each provider's existing API base correctly.

Regression tests were added for all five action-connector probes (success and
auth failure), in addition to the 89 credential backend tests.

Live validation of the remaining 557 API-key and 225 OAuth types still needs
real vendor credentials; the Test Connection path now fails cleanly instead
of producing false positives.

## What to do in the browser

1. Close the old stuck “Reconnecting HubSpot account static…” popup once.
2. Refresh the Credentials page.
3. HubSpot rows should now show **Private app token** and **Update Token**.
4. Salesforce auto-refreshed successfully during verification. If your
   browser still shows **Reconnect Required**, click Reconnect once. If it
   keeps expiring, set the Salesforce Connected App’s refresh-token policy to
   **“Refresh token is valid until revoked”** and ensure the `refresh_token`
   scope is granted.

Container sweep (Docker service names `postgres:5432` and `redis:6379`):
all eight cases passed.

No secrets were printed or returned by any test.
