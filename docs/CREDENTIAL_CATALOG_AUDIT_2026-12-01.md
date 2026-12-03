# Credential Catalog Audit — 2026-12-01

**Scope:** every credential type exposed by `GET /api/credentials/types`,
every stored credential row in the development database, and the demo seed
path.

## Result

| Area | Before | After |
|---|---:|---:|
| Credential types in picker | 712 | **305** |
| Placeholder predefined names | 391 | **0** |
| Legacy built-in types hidden | 0 | **5** |
| Generic presets in HTTP Request picker | 391 | **8** |
| Stored credentials | 250 | **8** |
| Demo/E2E credentials | 242 | **0** |

## Credential types

The 305 remaining types are all declared by a visible connector or a runtime
node; eight of them are generic auth presets. The former 391 “predefined” names
were not wired to any connector: they resolved to generic header auth, so
creating one produced a credential no connector could use. They were removed
from the catalog and `backend/app/credentials/predefined_big.py` was deleted.

The HTTP Request node keeps eight real generic presets:
`basic_auth`, `bearer_auth`, `custom_auth`, `digest_auth`, `header_auth`,
`oauth1`, `oauth2`, and `query_auth`.

Five legacy schemas remain valid for old credentials/imports but are hidden
from the picker because no current connector or node declares them:
`deepseek`, `groq`, `onedrive`, `s3`, and `sharepoint`.

## Stored credentials

The development database held 250 rows. 242 matched demo/E2E test patterns:

- 237 × `E2E Salesforce`
- 4 × `HS fake` / `HS fake final`
- 1 × `Demo CRM (metadata only)`

They were removed. The 8 retained rows are:

- 2 × Salesforce OAuth config (`salesforce_oauth_config`)
- 3 × Salesforce account credentials (`salesforce`)
- 1 × HubSpot OAuth config (`hubspot_oauth_config`)
- 1 × HubSpot account credential (`hubspot`)
- 1 × local Ollama LLM credential (`llm`)

Five of these are user-visible in credential tabs (3 Salesforce, 1 HubSpot, 1
Ollama); the three `*_oauth_config` rows are internal OAuth configuration and
are intentionally excluded by `GET /api/credentials`.

The demo account credential tab is now empty. The seed script no longer creates
the `Demo CRM (metadata only)` credential.

**Backup:** the removed rows (including encrypted payloads) are stored outside
the application image at
`.runtime/credential_cleanup/flowsmith_credential_cleanup_2026-12-01.json`.

## Verification

- Credential-focused backend tests: **51 passed**.
- Contract invariant tests: **9 passed**.
- Frontend credential/integration tests: **33 passed**.
- Live API: **305** types, **8** generic presets, **0** demo credentials.
- `/api/credentials/types`: no n8n types and no removed placeholder names.
- Docs check: **194 Markdown files, 0 broken links**.
- Final image: `sha256:fc6ec9a4448b3d015e7bb6d0c86a25b5a6614422356bc8409669e4b6e17c32ce`.

No commit or push was made.
