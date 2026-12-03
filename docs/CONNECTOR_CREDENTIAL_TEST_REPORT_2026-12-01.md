# Connector & Credential Test Report — 2026-12-01

## Scope

- 527 registered connector definitions
- 305 credential types in the credential picker
- 8 stored credential rows
- Mock/contract suites, public live connectors, and every stored connection that could be probed

No secret, token, password, or full URL with credentials is included in this report.

## Mock and contract tests

Command:

```powershell
pytest tests/test_all_connectors_and_nodes_operational.py tests/test_parity_connectors_full.py \
  tests/test_credential_catalog_cleanup.py tests/test_credential_management_system.py \
  tests/test_api/test_credentials.py tests/test_api/test_hubspot_oauth.py \
  tests/test_api/test_salesforce_credentials.py tests/test_api/test_business_connectors_contract.py \
  tests/test_contracts.py
```

Result: **93 passed** (86 core connector/credential tests + 7 HubSpot OAuth tests, including the 2 refresh regressions). The Salesforce suite includes the Test Connection no-rotation and access-token-only regressions.

This covers all connector definitions and operations structurally, all 305 credential types, credential CRUD/testing, HubSpot and Salesforce credential contracts, business connector contracts, and node/connector invariants.

## Live public connector certification

Command:

```powershell
.venv\Scripts\python.exe backend\scripts\live_connector_certification.py --all-public --timeout 30
```

Result: **15 PASS / 0 FAIL / 1 SKIPPED / 16 total**.

- PASS: `httpbin`, `dummy_json`, `frankfurter`, `json_placeholder`, all nine Open-Meteo connectors, `open_notify`, `poke_api`
- SKIPPED: `coin_gecko` — no API key supplied, so no probe was run

Evidence: `docs/LIVE_CONNECTOR_CERTIFICATION.md` and `docs/audit/live_connector_certification.json`.

## Stored credentials

| Credential | Type | Live result | Detail |
|---|---|---|---|
| Salesforce (gopendra.agentforce.com) | `salesforce` | **PASS** | Full harness **10/10 PASS**; focused read-only 6/6 and write 7/7. Test Connection did not rotate tokens. Data storage was freed by purging 2,701 `$json...` test records. |
| Salesforce account | `salesforce` | **FAIL** | Expired access/refresh token; reconnect required |
| Salesforce (gaurav.sahoo@idslogic.com) | `salesforce` | **FAIL** | Expired access/refresh token; reconnect required |
| HubSpot account | `hubspot` | **PASS** | Live HubSpot CRM connection succeeded after tenant config refresh fix |
| Local Ollama (llama3.2:1b) | `llm` | **PASS** | `http://host.docker.internal:11434` reached through `SAFE_HTTP_ALLOWED_HOSTS`; 37.5 ms |
| Salesforce OAuth Config | `salesforce_oauth_config` | SKIPPED | Internal OAuth configuration row, not a credential-tab connection |
| HubSpot Connected App (Database Config) | `hubspot_oauth_config` | SKIPPED | Internal OAuth configuration row |
| Salesforce Connected App (Database Config) | `salesforce_oauth_config` | SKIPPED | Internal OAuth configuration row |

Current stored status: **3 PASS / 2 FAIL / 3 internal configs skipped**. HubSpot, the main Salesforce org, and local Ollama pass live; the two older Salesforce credentials need reauthorization. Salesforce passed the full harness **10/10**, focused read-only **6/6**, and write **7/7** after a reconnect with the write scope; Test Connection did not rotate tokens. The write run was initially blocked by `STORAGE_LIMIT_EXCEEDED` at 0/5 MB; 568 junk Accounts and 2,133 `Healthcare__c` test records containing literal `$json` placeholders were deleted and purged, restoring 5 MB. Ollama passes through `http://host.docker.internal:11434` after allowing that exact host in `SAFE_HTTP_ALLOWED_HOSTS`.

### Ollama direct live check

The host Ollama server is running and the model responds:

- `GET http://127.0.0.1:11434/api/tags` → **200**, model `llama3.2:1b`
- `POST /api/generate` from the app container via `host.docker.internal` → **200**, response `OK`

The credential-tab probe now passes: the stored base URL is
`http://host.docker.internal:11434`, and `SAFE_HTTP_ALLOWED_HOSTS` includes
`host.docker.internal` in `.env` and `backend/.env`, passed through
`docker-compose.yml`. The probe returned **200** in ~37.5 ms.

## Credential-tab API

- `GET /api/credentials/types` → **305** types
- `GET /api/credentials/predefined` → **8** generic presets
- Demo account credentials → **0**
- Stored database rows → **8** (3 internal OAuth configs + 5 user-visible)

### HubSpot BAD_CLIENT_SECRET follow-up

The screenshot failure was caused by a stale client secret inside the existing
HubSpot credential bundle. The tenant OAuth config had been updated, but the
credential bundle still carried the old value, and background refresh preferred
it. Fixed:

- `save_oauth_provider_config` now updates existing credentials when the tenant
  client ID/secret changes.
- `reconnect_credential_data` now resolves the tenant OAuth config from the
  database and prefers it over stale bundle values.
- `HubSpotProviderClient` likewise resolves the tenant config before falling back
  to bundle/server settings.
- Regression tests: **2 passed** (config rotation updates existing credentials;
  background refresh uses the rotated tenant config).

**Live result after the fix:** HubSpot account **PASS** — successfully connected
to HubSpot CRM.

## Enterprise live acceptance

### HubSpot

`scripts/live_hubspot_acceptance.py` against the real portal:

- **PASS** credential + contacts read (1 record)
- **PASS** object discovery (6 objects)
- **SKIPPED** custom object read (no custom object configured)

### Salesforce

- Initial live `test_connection`: **PASS** against the real org.
- Full `scripts/live_salesforce_acceptance.py` harness: **FAIL** at test 1 —
  the workflow execution did not finish within 180s. The harness's temporary
  server reported schema drift (`unmigrated`) and did not complete the run.
- The harness had already refreshed the org token and rotated the refresh
  token; it did not persist the replacement before the timeout, so the stored
  Salesforce credential required reauthorization.
- **After reconnecting the org, read-only live certification passed 6/6:**
  access token authentication, SOQL Lead query, Lead describe (62 fields),
  SObject list (1,529 objects), search no-match, and invalid-SOQL error mapping.
- A later **Test Connection on the pre-fix image forced a refresh** and rotated
  the token without persisting it. Fixed: Test Connection now reuses the current
  access token (`force=False`), and live probes carry the credential ID so any
  refresh can persist rotated tokens.
- **After the final reconnect, read-only 6/6 and write 7/7 passed.** The write
  round-trip created, updated, re-read, deleted, and verified a disposable
  Lead. Test Connection left the access and refresh token hashes unchanged.
- The write run first hit `STORAGE_LIMIT_EXCEEDED` (0/5 MB). 568 junk Accounts
  and 2,133 `Healthcare__c` test records containing literal `$json...`
  placeholders were deleted and purged, restoring 5 MB.

## Follow-ups

1. Re-authorize the two remaining expired Salesforce credentials with fresh refresh tokens.
2. `coin_gecko` needs a demo API key for a live probe.

## Setup guide audit (2026-12-02)

- **305/305** credential types expose an auth method and a non-empty parameter
  schema; every type renders a setup entry point in the credential form.
- **8** types have provider-specific guides (HubSpot, Salesforce, five Google
  Workspace OAuth connectors, Dynamics 365); **297** render the generic
  **Setup checklist**.
- **44** official provider links are mapped. All were checked; GitLab returns
  403 to automated clients but loads in a browser, and Jira returns 202.
- Google routing was corrected: only Calendar, Sheets, Gmail, Drive, and Docs
  open the Google Workspace OAuth modal. The other 14 Google types use generic
  checklists, with API-key steps for Translate, Perspective, Books, and Natural
  Language and service-account steps for Firestore and Realtime Database.
- A stale `s3` mapping was removed; `aws_s3` remains.
- Credential-focused backend tests: **85 passed**; full targeted suite:
  **93 passed**; frontend unit suite: **546 passed**. The rebuilt bundle contains the new service-account and
  API-key guidance.

## Image

`sha256:fc6ec9a4448b3d015e7bb6d0c86a25b5a6614422356bc8409669e4b6e17c32ce`

Docker Scout `critical,high`: **0 critical / 0 high**.
