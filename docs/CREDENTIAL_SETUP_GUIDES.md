# Credential Setup Guides

**Last verified:** 2026-12-02

Every credential type in the picker now has setup guidance.

| Coverage | Count | What the user sees |
|---|---:|---|
| Provider-specific guides | 8 | HubSpot (OAuth + service key), Salesforce Connected App, five Google Workspace OAuth types (Calendar, Sheets, Gmail, Drive, Docs), Dynamics 365 Azure app registration |
| Generic setup checklists | 297 | Auth-method-specific steps, required fields, secret handling, Test Connection guidance, and an official provider link where mapped |
| **Total credential types** | **305** | All types have a setup entry point |

## Provider-specific guides

- **HubSpot** — full guide in the credential card, credential menu, and modal: OAuth 2.0 and service keys, exact redirect URL rules, scopes, rotation, troubleshooting. See [`HUBSPOT_SETUP.md`](HUBSPOT_SETUP.md).
- **Salesforce** — Connected App quick setup in the Salesforce modal.
- **Google** - Google Cloud OAuth guide for the five Google Workspace connectors (Calendar, Sheets, Gmail, Drive, Docs). The other 14 Google types use generic checklists with API-key or service-account steps and official links.
- **Dynamics 365** — Azure app registration and service-principal guide.

## Generic setup checklists

The generic panel is intentionally honest: it is labelled **Setup checklist**, not a
verified vendor guide. It is generated from the credential type’s declared auth
method, required fields, and schema descriptions. It covers:

- where to find the provider’s API/developer settings (official link when mapped)
- OAuth app / API token / basic auth / database connection steps
- required fields and their descriptions
- least-privilege and secret-handling guidance
- Test Connection before production use

Official provider links are mapped for common integrations including Slack, Stripe,
GitHub, GitLab, Jira, Notion, Airtable, OpenAI, Anthropic, AWS S3, PostgreSQL,
MySQL, MongoDB, Redis, Shopify, Zendesk, Twilio, SendGrid, Mailchimp, Discord,
Telegram, and WhatsApp.

## Adding a verified guide

A provider-specific guide should only be labelled provider-specific after checking the
provider’s current official documentation for:

1. the credential/app creation path
2. redirect URL requirements
3. required and optional scopes
4. token/permission model and rotation
5. a live or contract-tested connection result

Until then, the credential keeps the generic checklist. The UI deliberately does
not label generic text as a verified vendor guide. Salesforce and HubSpot are
live-certified; the Google Workspace and Dynamics guides are researched from
official documentation but were not live-tested in this environment.

## 2026-12-02 audit

- **305/305** credential types expose an auth method and a non-empty parameter
  schema; every type renders a setup entry point in the credential form.
- **8** types have provider-specific guides (HubSpot, Salesforce, the five
  Google Workspace OAuth connectors, Dynamics 365). The other **297** render
  the generic checklist with auth-method-specific steps and required fields.
- **44** provider documentation links are mapped. All were checked and respond
  successfully (GitLab returns 403 to automated clients but loads in a browser;
  Jira returns 202).
- The Google routing was tightened: only Calendar, Sheets, Gmail, Drive, and
  Docs open the Google Workspace OAuth modal. The other 14 Google types use
  the generic checklist, with service-account steps for Firestore and Realtime
  Database and API-key steps for Translate, Perspective, Books, and Natural
  Language.
- A stale `s3` mapping was removed; `aws_s3` remains the mapped S3 type.
- Generic panels remain labelled **Setup checklist**, not "verified vendor
  guide."
- Verification: **85 credential-focused backend tests** and **546 frontend
  tests** passed.
