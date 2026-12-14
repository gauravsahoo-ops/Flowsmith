# MVP1 Connector Readiness — Audit

Date: 2026-12-10  
Scope: HubSpot, Salesforce, Google Sheets, WordPress, Mailchimp, Meta Ads (lead capture), Google Ads, Microsoft Dynamics 365, LinkedIn Ads, GA4.

## Sources

- Live registry: `GET /api/connectors` (305 connectors visible in this workspace).
- Strict certification: `docs/integration-platform/CONNECTOR_CERTIFICATION_V2.json` (529 connectors; 0 production certified, 13 live API validated, 61 contract validated, 455 mock validated).
- Live evidence: `docs/integration-platform/LIVE_CERTIFICATION_EVIDENCE.json`.
- All ten MVP1 connectors now have dedicated connector code; only live validation remains.
- Live profiles: `docs/integration-platform/LIVE_CERTIFICATION_PROFILES/`.
- Current live Salesforce credential test: passed 2026-12-10.

> `CONNECTOR_CERTIFICATION.json` (the older offline 8-check report) uses the label “PRODUCTION_CERTIFIED”. It is not live evidence and must not be used for commercial claims.

## Summary

| Connector | Catalogue key | Ops | Readiness | Live-tested? | MVP1 |
|---|---|---:|---|---|---|
| HubSpot | `hubspot` | 11 | LIVE_API_VALIDATED | Yes — production portal, 2026-11-19 | Include |
| Salesforce | `salesforce` | 13 | CONTRACT_VALIDATED | Partial — auth/read pass; writes blocked by dev-org storage | Include |
| Google Sheets | `google_sheets` | 6 | CONTRACT_VALIDATED | No | Include |
| WordPress | `wordpress` | 15 | MOCK_VALIDATED | No | Conditional |
| Mailchimp | `mailchimp` | 7 | CONTRACT_VALIDATED | No | Include |
| Meta Ads lead capture | `meta_ads` | 5 | MOCK_VALIDATED (new) | No | Conditional; webhook runtime exists |
| Google Ads | `google_ads` | 3 | MOCK_VALIDATED | No | Conditional, read-only |
| Dynamics 365 | `dynamics_crm` | 10 | CONTRACT_VALIDATED | No | Include |
| LinkedIn Ads | `linkedin_ads` | 11 | MOCK_VALIDATED (new) | No | Defer; partner-gated |
| GA4 | `google_analytics` | 3 | MOCK_VALIDATED | No | Conditional, reporting only |

## Per-connector notes

### HubSpot

- OAuth2 or private-app token; cursor pagination.
- Live evidence: production portal `248020517`, 2026-11-19, CRUD/associations/search/delete/404 verification. Valid to 2027-02-17.
- No HubSpot webhook/trigger operations in the connector; no bulk/batch ops; no association deletion.
- E2E: available now with a portal and token.

### Salesforce

- OAuth2/refresh/password/client credentials; v63.0; 13 ops; outbound-message webhook trigger.
- Live reads/auth passed on developer org; writes blocked by `STORAGE_LIMIT_EXCEEDED` (5 MB max, 0 remaining).
- Current credential test passes live connectivity.
- No full live CRUD certification; bulk insert is not auto-retried.
- E2E: read/auth now; full CRUD with a clean scratch/dev org in 1–2 days.

### Google Sheets

- OAuth refresh token; 6 values-only operations.
- No formatting, tab management, charts, `batchUpdate`, triggers, or webhooks.
- Credential schema is OAuth refresh-token based; a service-account JSON path would need an extension.
- E2E: 1–2 days with OAuth client + test sheet.

### WordPress

- Self-hosted WordPress REST API; Basic Auth with an application password; 15 post/page/user ops.
- No WordPress.com, media, categories/tags, comments, plugins, WooCommerce, triggers, or webhooks.
- E2E: 1–2 days with a staging site; expect minor plugin/auth fixes.

### Mailchimp

- API key; 7 audience/contact ops.
- No campaigns, automations, templates, reports, e-commerce, tags/segments, batch, triggers, or webhooks.
- E2E: ~1 day with a test audience.

### Meta Ads — lead capture

- New `meta_ads` connector (beta): `list_pages`, `list_leadgen_forms`, `get_leadgen_form`, `list_leads`, `get_lead`.
- Requires a long-lived Page access token with `leads_retrieval`.
- The native `facebook_lead_ads_trigger` already handles Meta’s GET verification challenge and `X-Hub-Signature-256` POST signatures; it is available in the node palette.
- No live Meta evidence yet; app review and a test Page are required.
- E2E: connector code is ready; live validation is gated by Meta app review/token provisioning. Polling fallback works without webhooks.
- Guide: `docs/blueprints/meta-lead-capture.md`.

### Google Ads

- 3 read-only GAQL operations.
- Developer token approval and OAuth are external dependencies.
- No campaign/bid/conversion mutations, lead forms, or asset changes.
- E2E: read-only 2–3 days after developer-token approval; mutations are a separate 2–4 week build.

### Dynamics 365

- Stable `dynamics_crm`; 10 OData/FetchXML ops; OAuth2 auth code or Entra client credentials.
- No triggers/webhooks; live tenant validation pending.
- E2E: 2–3 days with an Entra app + Dynamics trial + security role.

### LinkedIn Ads

- Implemented as `linkedin_ads` (beta), read-only: ad accounts, campaigns, campaign groups, ad analytics, lead forms, and lead-form responses. 11 operations.
- Automatically sends `LinkedIn-Version: 202601` and `X-Restli-Protocol-Version: 2.0.0`.
- Requires LinkedIn Marketing Developer Platform approval; lead responses require the separate Lead Sync API program and `r_marketing_leadgen_automation`.
- No live evidence yet. `linked_in` remains a separate OIDC `userinfo` connector.
- E2E: code ready; live validation is blocked by partner approval, not development.

### GA4

- `google_analytics` beta; 3 read-only Data API ops.
- No Admin API/property discovery, audiences, conversions, streaming, or BigQuery export.
- E2E: 1–2 days with OAuth + property ID; admin/streaming is a 2–4 week build.

## MVP1 recommendation

Include:

1. HubSpot
2. Salesforce
3. Google Sheets
4. Mailchimp
5. Microsoft Dynamics 365

Conditional:

6. WordPress — if content publishing is in scope.
7. GA4 — reporting only.
8. Google Ads — read-only reporting only.
9. Meta Ads — if lead capture is in scope; start with the existing trigger + new connector, then live-validate with Meta.

Defer:

10. LinkedIn Ads - implemented read-only (`linkedin_ads`, 11 ops) but partner-gated; live validation requires Marketing Developer Platform + Lead Sync approval.

## Current live probe (2026-12-14)

Local credential vault contains only `http`, `salesforce`, and `salesforce_oauth_config`.

```text
Live success        0
Live failed         1
Live unavailable    9
```

- **Salesforce** — live query failed: `HTTP 400 expired access/refresh token`. Reconnect required.
- **HubSpot** — no local credential; prior live evidence from 2026-11-19 remains valid to 2027-02-17.
- **Google Sheets, WordPress, Mailchimp, Meta Ads, Google Ads, Dynamics 365, LinkedIn Ads, GA4** — no credential in the local vault.
- Evidence: `docs/integration-platform/MVP1_LIVE_EVIDENCE.json`.
- Probe: `backend/scripts/mvp1_live_check.py`.

Live testing cannot proceed until credentials are provided or reconnected.

## Critical path

- All ten connectors now have dedicated code; the remaining gap is live validation, not implementation.
- Credentials/tenants block the eight catalogue connectors.
- Meta lead capture is code-ready; app review and a Page token block live validation.
- LinkedIn Ads is code-ready but partner-gated; Marketing Developer Platform and Lead Sync approvals block live validation.
- Only HubSpot has recorded live third-party success. Salesforce has live auth/read success. No connector in this set is production-certified under the strict live framework.
