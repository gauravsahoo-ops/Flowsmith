# Connector & Credential Sync Audit - 2026-12-02

## Catalog sync

| Check | Result |
|---|---|
| Registered connector definitions | **527** |
| Visible marketplace connectors | **303** |
| Native compatibility aliases (hidden) | **212** |
| Generated connectors visible | **0** |
| Catalog-only definitions visible | **0** |
| Credential types in the picker | **305** |
| Credential types used by visible connectors/nodes | **305** |
| Orphan credential types | **0** |
| Visible credential types without a definition | **0** |
| Hidden credential types shown in the picker | **0** |

The connector catalog and credential picker are in sync: every one of the 305
credential types is declared by a visible connector or runtime node, and every
credential type declared by a visible connector/node exists in the picker.

- **285** visible connectors require a credential.
- **18** are public/no-auth utility connectors.
- The full per-connector list is in
  [`connectors_credential_requirements.csv`](connectors_credential_requirements.csv)
  and [`CONNECTORS_REQUIRING_CREDENTIALS.md`](CONNECTORS_REQUIRING_CREDENTIALS.md).

## Stored credentials

| Credential | Status |
|---|---|
| Salesforce (gopendra...agentforce.com) | **PASS** |
| HubSpot account | **PASS** |
| Local Ollama (llama3.2:1b) | **PASS** |
| Salesforce (gaurav.sahoo@idslogic.com) | **FAIL — expired refresh token** |
| Salesforce account (gauravsahoo55) | **FAIL — expired refresh token** |

Stored rows: **8** = 5 user-visible credentials + 3 internal OAuth app configs.
Result: **3 PASS / 2 FAIL**.

OAuth app configuration and the credential bundle are synchronized: **0**
client id/secret mismatches across Salesforce and HubSpot after aligning the
HubSpot tenant config to the working credential secret. The two failing
Salesforce rows are expired grants, not configuration drift; their owners must
reconnect them.

## Live and test evidence

- Public live connector certification: **15 PASS / 0 FAIL / 1 SKIPPED**
  (`coin_gecko` needs a demo API key).
- Salesforce full harness: **10/10 PASS**.
- Credential-focused backend tests: **85 passed**; full targeted suite:
  **93 passed**.
- Frontend unit suite: **546 passed**.
- Setup guides: **305/305** covered (8 provider-specific, 297 generic
  checklists; 44 official links checked).
- Image `sha256:3689da8d...`; Docker Scout critical/high: **0 / 0**.

## Remaining external items

1. Re-authorize the two older Salesforce credentials.
2. Supply a CoinGecko demo API key for the authenticated live probe.
3. Deploy to the remote server (no server access from this environment).
