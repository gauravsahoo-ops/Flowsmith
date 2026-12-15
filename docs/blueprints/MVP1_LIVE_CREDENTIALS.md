# MVP1 Live Credentials Runbook

Purpose: create the minimum safe credentials for live end-to-end testing of the ten MVP1 connectors.

Rules:

- Use **test/sandbox tenants** wherever possible.
- Never paste secrets into chat, tickets, Git, or screenshots.
- Store credentials only in Flowsmith **Credentials**.
- Use least-privilege scopes.
- Keep test records clearly prefixed: `FLOWSMITH_TEST_<date>`.
- Revoke/rotate test credentials after certification.
- Do not claim a connector is live-validated until the probe records `LIVE_SUCCESS`.

## Quick matrix

| Connector | Credential type | Minimum live target |
|---|---|---|
| HubSpot | `hubspot` | Test portal + private-app token or OAuth |
| Salesforce | `salesforce` | Fresh Developer/Scratch org with storage |
| Google Sheets | `google_sheets` | OAuth refresh token + test spreadsheet |
| WordPress | `wordpress` | Self-hosted staging site + application password |
| Mailchimp | `mailchimp` | API key + test audience |
| Meta Lead Ads | `meta_ads` | Meta app + Page token + test lead form |
| Google Ads | `google_ads` | OAuth + approved developer token + test customer |
| Dynamics 365 | `dynamics_crm` | Entra app + Dynamics trial + security role |
| LinkedIn Ads | `linkedin_ads` | Marketing Developer Platform + Lead Sync approval |
| GA4 | `google_analytics` | OAuth + GA4 property ID |

---

## 1. HubSpot

### Create

Preferred for testing: a **private app** in the test portal.

1. HubSpot → Settings → Integrations → Private Apps → Create private app.
2. Scopes:
   - `crm.objects.contacts.read`
   - `crm.objects.contacts.write`
   - `crm.objects.companies.read`
   - `crm.objects.companies.write`
   - `crm.objects.deals.read`
   - `crm.objects.deals.write`
   - `crm.schemas.contacts.read`
   - `crm.schemas.companies.read`
   - `crm.schemas.deals.read`
3. Copy the access token once.

### Flowsmith credential

Create a `hubspot` credential:

```json
{
  "hub_id": "<portal id, display only>",
  "user": "<test user email, display only>",
  "private_token": "<private app access token>",
  "oauth": false
}
```

Or use the **Connect HubSpot** button for OAuth.

### Test

- Create/update/delete a contact named `FLOWSMITH_TEST_<date>`.
- Use the `hubspot` live probe (`test_connection`) first.
- Do not test against a production portal with real contacts.

---

## 2. Salesforce

> The current local credential is expired (`HTTP 400 expired access/refresh token`) and the existing dev org is out of data storage. Use a **fresh Developer Edition or Scratch Org**.

### Create

1. Create a fresh Salesforce Developer Edition or Scratch Org.
2. Setup → App Manager → New Connected App.
3. Enable OAuth:
   - Callback URL: `https://<PUBLIC_URL>/api/auth/salesforce/callback`
   - Scopes: `api`, `refresh_token`, `offline_access`
4. Save, wait for propagation, then use **Connect Salesforce** in Flowsmith.
5. If manual:
   - `instance_url`: `https://<domain>.my.salesforce.com`
   - `client_id`: Consumer Key
   - `client_secret`: Consumer Secret
   - `refresh_token`: from the OAuth flow
   - `api_version`: `v63.0`
   - `oauth`: true

Username/password grant is possible but not preferred; if used, include the Salesforce security token in the password.

### Test

- `SELECT Id, Name FROM Account LIMIT 1`
- Then create/update/delete a `FLOWSMITH_TEST_<date>` Lead.
- Confirm the org has storage (Setup → Storage Usage).

### Flowsmith credential fields

```text
instance_url, login_url, client_id, client_secret,
username, password, refresh_token, oauth, api_version
```

---

## 3. Google Sheets

The connector uses an OAuth **refresh token**, not a service-account JSON.

### Create

1. Google Cloud Console → new project (or test project).
2. Enable **Google Sheets API**.
3. OAuth consent screen → External/Internal test.
4. Create OAuth client → Web application.
   - Redirect URI: `https://<PUBLIC_URL>/api/auth/google/callback` (or the exact URI shown by Flowsmith).
5. Add scopes:
   - `https://www.googleapis.com/auth/spreadsheets`
6. Authorize with the test Google account and obtain a refresh token.
7. Create a test spreadsheet and share it with that account.

> If the OAuth app is in “Testing” mode, Google refresh tokens can expire after 7 days. Publish the app or re-authorize before long-lived testing.

### Flowsmith credential

Create a `google_sheets` credential:

```json
{
  "refresh_token": "<refresh token>",
  "user": "<test account email, display only>",
  "oauth": true
}
```

Set the test spreadsheet ID for the live probe:

```text
MVP1_GOOGLE_SHEETS_ID=<spreadsheet id>
```

Spreadsheet ID is the long ID between `/d/` and `/edit` in the URL.

### Test

- `get_info` on the test spreadsheet.
- `read` a small range.
- `append` one `FLOWSMITH_TEST_<date>` row.
- `update` that row, then `clear` the test range.

---

## 4. WordPress

Self-hosted WordPress only; WordPress.com is not supported.

### Create

1. Use a staging WordPress site over HTTPS.
2. Ensure the REST API is enabled:
   - `https://<host>/wp-json/wp/v2/posts`
3. Create a dedicated user with the role needed:
   - Editor for posts/pages
   - Administrator only if user operations are required
4. Users → Profile → Application Passwords → create `Flowsmith Live Test`.
5. Copy the application password.

### Flowsmith credential

Create a `wordpress` credential:

```json
{
  "username": "<test user>",
  "password": "<application password>"
}
```

In the WordPress node, set:

```text
host = <host without https://>
```

### Test

- `list_posts` (per_page=1)
- Create a draft `FLOWSMITH_TEST_<date>` post.
- Update, get, then delete it.

### Known limits

- No media library, categories/tags, comments, plugins, or WooCommerce.
- Security plugins may block Basic Auth/REST; allowlist the Flowsmith host.

---

## 5. Mailchimp

### Create

1. Mailchimp → Account → Extras → API keys → Create A Key.
2. The key ends with `-usXX`; the datacenter is inferred but can be overridden.
3. Create a dedicated test audience.
4. Copy the audience/list ID from Audience → Settings → Audience name and defaults.

### Flowsmith credential

Create a `mailchimp` credential:

```json
{
  "api_key": "<key ending -usXX>",
  "datacenter": "usXX"
}
```

### Test

- `list_lists` (limit 1)
- `list_members` on the test audience.
- Add `FLOWSMITH_TEST_<date>@example.com`, read it back, update, then delete.

### Known limits

- Audiences/contacts only; no campaigns, automations, templates, reports, or e-commerce.
- Rate limits and concurrency limits apply.

---

## 6. Meta Lead Ads

### Prerequisites

- Meta developer app
- Facebook Page
- Business verification if required by Meta
- App review for `leads_retrieval` (required for production access)

### Create

1. Meta for Developers → Create App (Business type).
2. Add products:
   - Facebook Login for Business
   - Webhooks
3. Required permissions:
   - `leads_retrieval`
   - `pages_show_list`
   - `pages_read_engagement`
   - `pages_manage_metadata` (for Page webhook subscription)
4. Use Graph API Explorer or your app to obtain a **Page access token**:
   - Call `GET /me/accounts`
   - Use the Page `access_token` for the test Page.
5. Create or use a Lead Ads form on that Page.
6. Use the **Lead Ads Testing Tool** to submit a test lead.

### Flowsmith credential

Create a `meta_ads` credential:

```json
{
  "app_id": "<Meta app id>",
  "app_secret": "<Meta app secret>",
  "access_token": "<Page access token>",
  "expires_at": "<future epoch seconds>",
  "static_token": "true"
}
```

`static_token: true` is required so the connector uses the long-lived Page token directly instead of trying `fb_exchange_token`.

### Real-time webhook

Use the native **Facebook Lead Ads Trigger** node:

```json
{
  "path": "meta-leads",
  "secret": "<Meta app secret>",
  "verify_token": "<random verify token>"
}
```

Callback URL:

```text
https://<PUBLIC_URL>/api/webhooks/meta-leads
```

In Meta Webhooks:

- Callback URL: above
- Verify token: same value
- Subscribe to the Page field: `leadgen`

Then submit a test lead. Verify:

- Challenge returns 200
- POST signature passes
- Execution starts once per `leadgen_id`

### Polling fallback

Schedule → `meta_ads.list_leadgen_forms` → `meta_ads.list_leads` with `since`/`after`.

---

## 7. Google Ads

### Prerequisites

- Google Ads manager account
- Developer token approved (Test/Explore access may be enough for development)
- OAuth client with Ads scope

### Create

1. Google Ads → Tools → API Center → apply for a developer token.
2. Google Cloud Console → enable **Google Ads API**.
3. Create OAuth client (Web).
   - Scope: `https://www.googleapis.com/auth/adwords`
4. Authorize and obtain a refresh token.
5. Get the customer ID (10 digits, no dashes).
6. If using a manager account, note the manager customer ID for `login_customer_id`.

### Flowsmith credential

Create a `google_ads` credential:

```json
{
  "client_id": "<oauth client id>",
  "client_secret": "<oauth client secret>",
  "refresh_token": "<refresh token>",
  "developer_token": "<developer token>",
  "login_customer_id": "<manager id, optional>",
  "access_token": "",
  "expires_at": ""
}
```

### Test

- `list_accessible_customers`
- GAQL: `SELECT customer.id, customer.descriptive_name FROM customer LIMIT 1`

### Known limits

- Read-only; no campaign/bid/conversion mutations.
- Developer-token approval is external and can take time.

---

## 8. Microsoft Dynamics 365

### Create

1. Create a Dynamics 365 trial/developer environment.
2. Azure Portal → Entra ID → App registrations → New registration.
3. API permissions:
   - Dynamics CRM → `user_impersonation` (delegated), or
   - Dynamics CRM → application permission + admin consent.
4. Create a client secret.
5. In Dynamics → Settings → Security → Users, create/assign an application user and a security role with the required tables.
6. Instance URL: `https://<org>.crm.dynamics.com`.

### Flowsmith credential

Create a `dynamics_crm` credential:

```json
{
  "instance_url": "https://<org>.crm.dynamics.com",
  "auth_type": "client_credentials",
  "tenant_id": "<tenant id>",
  "client_id": "<app id>",
  "client_secret": "<client secret>",
  "refresh_token": "",
  "oauth": false
}
```

Or use `auth_type: oauth2` and **Connect Microsoft Dynamics 365**.

### Test

- `whoami`
- `list_tables`
- `query` a small `$top=1`
- Create/update/delete a `FLOWSMITH_TEST_<date>` contact or lead.

---

## 9. LinkedIn Ads

> Partner-gated. Without Marketing Developer Platform and Lead Sync approval, live testing is not possible.

### Prerequisites

- LinkedIn Marketing Developer Platform access
- Advertising API product
- Lead Sync API access (separate application)
- Ad account and lead form

### Create

1. LinkedIn Developer Portal → create app.
2. Request the Advertising API and Lead Sync API products.
3. OAuth 2.0 3-legged flow with scopes:
   - `r_ads`
   - `rw_ads` (if write operations are needed)
   - `r_marketing_leadgen_automation` (lead responses)
4. Exchange the authorization code for an access token.
5. Get the ad account ID/URN and lead form ID.

### Flowsmith credential

Create a `linkedin_ads` credential:

```json
{
  "access_token": "<access token>",
  "client_id": "<client id>",
  "client_secret": "<client secret>",
  "refresh_token": "<refresh token, if available>",
  "expires_at": "<future epoch>"
}
```

The connector sends:

```text
LinkedIn-Version: 202601
X-Restli-Protocol-Version: 2.0.0
```

### Test

- `list_ad_accounts` with `q=search`
- `list_campaigns` for the ad account
- `list_lead_forms` with owner URN
- `list_lead_form_responses` with owner + `leadType=SPONSORED`

### Known limits

- Read-only; no campaign/creative/audience mutations.
- No LinkedIn lead-notification webhook trigger yet; use polling.

---

## 10. Google Analytics 4

### Create

1. Google Cloud Console → enable **Google Analytics Data API**.
2. OAuth client (Web).
   - Scope: `https://www.googleapis.com/auth/analytics.readonly`
   - Redirect URI: `https://<PUBLIC_URL>/api/auth/google/callback` or the URI shown by Flowsmith.
3. Authorize with an account that can read the GA4 property.
4. Get the numeric GA4 **property ID**:
   - GA4 Admin → Property Settings → Property ID.
   - This is not the `G-...` measurement ID.

### Flowsmith credential

Create a `google_analytics` credential:

```json
{
  "client_id": "<oauth client id>",
  "client_secret": "<oauth client secret>",
  "refresh_token": "<refresh token>",
  "access_token": "",
  "expires_at": ""
}
```

Set:

```text
MVP1_GA4_PROPERTY_ID=<numeric property id>
```

### Test

- `get_metadata` (dimensions/metrics)
- `run_report` with a small date range
- `run_realtime_report`

### Known limits

- Reporting only; no Admin API, audiences, conversions, or streaming/BigQuery export.

---

## Where to enter credentials

Flowsmith UI → **Credentials** → **New Credential** → select the matching type.  
The credential form shows a provider-specific Setup Guide for all ten types, with required fields and provider documentation. Use the **Connect** buttons where available (HubSpot, Salesforce, Google Sheets, Dynamics) instead of manual tokens.

Do not create a generic `http` credential for these connectors; the live probe looks up the typed credential.

## Run the live probe

The probe uses credentials already stored for local user `2904`.

```powershell
$env:PYTHONPATH = "C:\Flowsmith\backend"
$env:DATABASE_URL = "postgresql://automate:automate@127.0.0.1:<postgres-port>/automate"
$env:REDIS_URL = "redis://127.0.0.1:<redis-port>/0"
$env:MVP1_GOOGLE_SHEETS_ID = "<spreadsheet id>"
$env:MVP1_GA4_PROPERTY_ID = "<numeric property id>"
$env:MVP1_WORDPRESS_HOST = "<host without https://>"
C:\Flowsmith\.venv\Scripts\python.exe backend/scripts/mvp1_live_check.py
```

Local Docker ports change after restarts:

```powershell
docker port mat-postgres 5432
docker port mat-redis 6379
```

Evidence is written to:

```text
docs/integration-platform/MVP1_LIVE_EVIDENCE.json
```

## Live pass criteria

A connector is promoted to `LIVE_SUCCESS` only when:

1. Credential authentication succeeds.
2. At least one read operation succeeds.
3. One controlled write succeeds where the connector supports writes.
4. A replay does not create a duplicate.
5. Evidence is recorded with timestamp and operation.
6. Secrets are not present in the evidence.

## Recommended order

1. Salesforce — reconnect on a fresh org.
2. HubSpot — private-app token or OAuth.
3. Meta Lead Ads — Page token + test lead.
4. Google Sheets — OAuth + test sheet.
5. Mailchimp — API key + test audience.
6. Dynamics 365 — Entra app + trial.
7. Google Ads — developer token + customer.
8. GA4 — OAuth + property.
9. LinkedIn Ads — only after partner approval.
10. WordPress — staging site + application password.
