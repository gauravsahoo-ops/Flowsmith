# Credential & Connector Platform

This document describes the credential and connector capabilities added to
Flowsmith. It is an independent implementation; no n8n source code, node
definitions, credential definitions, copy, or visual assets are used.

## Credential health

`credentials` now records safe health metadata:

- `last_tested_at`, `last_test_ok`, `last_test_message`
- `last_used_at` (stamped when a workflow resolves the credential)
- `owner_scope` (`user` or `workspace`)
- `workspace_id`

`POST /api/credentials/{id}/test` persists the result and emits a
`credential.test` audit event. The Credentials page shows Health, Last used,
and Owner columns plus a **Test all** action.

Secrets are never returned. The only stored test detail is a short, secret-safe
message.

## Team sharing

A credential is private by default. It can be:

- **Workspace-owned**: every member can use it; workspace editors/admins and
  the creator can manage it.
- **Shared directly** with a user or workspace at `use` or `manage` level.

APIs:

```text
GET    /api/credentials/share-targets
GET    /api/credentials/{id}/shares
POST   /api/credentials/{id}/shares
DELETE /api/credentials/{id}/shares/{share_id}
```

The resolver, test, reconnect, discovery, OAuth, LLM, and workflow-validation
paths all use the same `app.credentials.access` rules. Cross-tenant direct
sharing is rejected.

## End-user credentials

Create a credential template with `is_template: true` (or the **End-user
credential template** toggle). The template stores only OAuth app
configuration. Each user connects their own account through the normal OAuth
flow with `template_id`; Flowsmith stores a private
`CredentialUserConnection` and resolves that user's tokens at execution time.
Templates are shareable with users/workspaces; connection tokens are never
shared.

Manage connections with:

```text
GET    /api/credentials/{template_id}/end-user-connections
DELETE /api/credentials/{template_id}/end-user-connections/{connection_id}
```

The Credentials page shows template status and lets managers inspect/remove
user connections without exposing tokens.

Webhook executions can run as a specific user by sending a user API key in
the `X-Flowsmith-User-Key` header (or `?user_key=`). The key must belong to a
user with access to the workflow; otherwise the webhook is rejected. This lets
end-user templates resolve the caller's own connection. Form/chat trigger
identity coverage remains a separate follow-up.

## External secret references

Credential fields may contain references instead of secret values:

```text
${secret:ENV_NAME}                    environment first, then mounted file
${secret:env/ENV_NAME}                environment only
${secret:file/FILE_NAME}              file under EXTERNAL_SECRETS_DIR only
${secret:vault/PATH#FIELD}            HashiCorp Vault KV v2
${secret:aws/SECRET#FIELD}            AWS Secrets Manager
${secret:azure/SECRET#FIELD}          Azure Key Vault
${secret:gcp/SECRET#FIELD}            GCP Secret Manager
${secret:1password/VAULT/ITEM#FIELD}  1Password Connect
${secret:infisical/SECRET#FIELD}      Infisical
```

References are resolved immediately before use, are never stored in plaintext,
and are never returned by the API. Mount Kubernetes/Docker secrets into
`EXTERNAL_SECRETS_DIR` for the file form. Cloud providers read their standard
environment configuration (`VAULT_*`, `AWS_*`, `AZURE_*`, `GCP_*`,
`ONEPASSWORD_CONNECT_*`, `INFISICAL_*`). Missing references fail with
`EXTERNAL_SECRET_MISSING`.

Workspace-scoped vaults can override instance configuration:

```text
GET    /api/secret-vaults?workspace_id=...
PUT    /api/secret-vaults
DELETE /api/secret-vaults/{provider}?workspace_id=...
```

The UI is at `/secret-vaults`. Credential resolution checks the credential's
workspace vault configuration first, then falls back to instance settings.

## Dynamic provider options

Node parameter schemas can declare provider-backed option sources. The
catalog annotates known fields, and the configuration panel loads values using
the caller's credential:

```text
GET /api/connectors/{connector}/options/{field}?credential_id=...&depends={}
```

Implemented sources include Google Sheets spreadsheets/ranges, Mailchimp
audiences, Dynamics tables, Salesforce objects/fields, and HubSpot
objects/properties. Values are returned as label/value pairs without secrets.

## Revenue field mapper

```text
GET /api/connectors/{connector}/objects/{object}/fields
```

Returns normalized name, label, type, required/createable flags, and picklist
options. HubSpot and Salesforce use live provider metadata; Dynamics currently
returns a clearly labelled standard fallback until entity metadata is exposed.
PostgreSQL/MySQL/MSSQL use `describe_table`/`describe` column metadata.

The node panel's **Map fields** action builds the operation payload
(`properties` for HubSpot, `record` for Salesforce, `data` for Dynamics/MSSQL,
`rows` for PostgreSQL/MySQL) from provider fields and upstream `{{ }}` mappings.

## Trust center

```text
GET /api/connectors                         (certification summary per card)
GET /api/connectors/{connector}/trust       (trust card)
```

The trust card reports lifecycle, versions, operation/trigger counts,
credential requirements, probe support, certification tier, stale/expired
evidence, and the last live evidence. It never upgrades a connector:
`0 production-certified` remains explicit until real live evidence exists.

## Connector operations as AI tools

```text
GET  /api/connector-tools
POST /api/connector-tools/execute
```

Every catalog operation is exposed with its declared JSON Schema. Read
operations may run directly. Write operations return `CONFIRM_WRITE_REQUIRED`
unless `confirm_write=true`; this lets an approval gateway pause the call.
The AI runtime also exposes `platform_execute_connector_operation` under the
same rule. The UI is available at `/connector-tools`.

## Connector depth pack

The MVP1 connectors now include additional high-value operations:

- **Google Sheets:** `batch_update`, `add_sheet`, `delete_sheet`.
- **HubSpot:** `list_owners`.
- **Microsoft Dynamics 365:** `describe_entity` field metadata.
- **WordPress:** category/tag list and create operations.
- **Meta Lead Ads:** `get_page`, `list_page_posts`.
- **Mailchimp:** `list_campaigns`.

Salesforce, LinkedIn Ads, Google Ads, and GA4 retain their existing operation
sets; Google Ads and LinkedIn remain read-only by design.

## Trigger subscriptions

```text
GET    /api/trigger-subscriptions
POST   /api/trigger-subscriptions
POST   /api/trigger-subscriptions/{id}/renew
DELETE /api/trigger-subscriptions/{id}
```

Google Drive/Sheets use Drive `changes.watch`; Microsoft Graph uses drive
subscriptions. Notifications are delivered to the workflow's active webhook
path. Google channel tokens and Microsoft `clientState` are verified before the
webhook starts an execution. Workers renew subscriptions before expiry, and the
UI is at `/trigger-subscriptions`.

## Definition pinning and builder

Saving a workflow pins each connector node to the active definition version
(`connector_version`). A later save verifies that the pinned version and the
selected operation still exist. The registry retains historical definitions
and connector instances, so a worker that has served both versions executes a
pinned workflow on the retained instance.

Version artifacts are also persisted in `connector_version_artifacts`:

```text
GET /api/connectors/{connector}/versions
```

Generated/imported connector artifacts retain their source bundle and are
re-materialized and registered after restart. Built-in artifacts retain the
definition for audit; executing an old built-in version after restart still
requires the versioned connector package to be present. Workflow saves and the
Trust Center expose which pinned versions are executable.

Custom connectors continue to use the signed connector-pack and OpenAPI
importer path. There is deliberately no in-process npm/community-code loader.

## Git source control

Workspace workflows can be exported to and imported from Git:

```text
GET  /api/source-control/config?workspace_id=...
PUT  /api/source-control/config
POST /api/source-control/export
POST /api/source-control/import
```

Exports are sanitized: credentials, secrets, runtime state, and execution data
are stripped. Imports create inactive draft workflows and never overwrite an
existing workflow ID. The UI is at `/source-control`.
