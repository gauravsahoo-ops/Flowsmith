# Connector Status

**Last verified:** 2026-12-01 (script output on the current tree)

**Source of truth:** `backend/scripts/connector_status.py`

Flowsmith distinguishes four connector populations. They are **not** equivalent.

| Kind | Count | What it means |
|---|---:|---|
| **Native** | **309** | Hand-written vendor connectors plus native REST/SigV4/OAuth2/protocol batches |
| **Native aliases** | **212** | Compatibility aliases backed by a real native node, connector, or trigger runtime (hidden from the marketplace) |
| **Generated** | **0** | No runtime-generated connectors remain |
| **Catalog-only** | **1** | Internal test fixture only; no product connector requires `endpoint_url` |
| **Deprecated** | **5** | Retired/unsafe/non-applicable compatibility entries, hidden from discovery |
| **Total registered names** | **527** | Registry entries retained for workflow/credential compatibility |
| **Visible marketplace connectors** | **303** | 303 native; no generated, alias, or catalog-only entries are shown |

These counts describe the built-in/factory registry. Admin-installed
[connector packs](CONNECTOR_PACKS.md) add generated connectors at runtime and
are intentionally **not** included in these static counts.

The standalone build contains **no n8n connector, n8n trigger alias, n8n
credential type, or n8n brand assets**. The n8n name remains only in historical
parity/research documents under `docs/integration-parity/` and `docs/archive/`;
it is not part of the runtime, credential catalog, or marketplace.

### Credential catalog cleanup

The credential picker is limited to types that a visible connector or runtime
node actually declares:

- **305 visible credential types** (down from 712).
- **391 placeholder predefined names removed** — they mapped to generic header
  auth and were not wired to any connector.
- **5 legacy built-in schemas hidden** from the picker while kept for old
  credentials/imports: `deepseek`, `groq`, `onedrive`, `s3`, `sharepoint`.
- **8 generic presets** remain in the HTTP Request predefined picker:
  `basic_auth`, `bearer_auth`, `custom_auth`, `digest_auth`, `header_auth`,
  `oauth1`, `oauth2`, `query_auth`.

Database cleanup (2026-12-01): **242 demo/E2E credentials removed**, leaving
**8 real credentials** (Salesforce, HubSpot, and local Ollama). The removed
rows are backed up under `.runtime/credential_cleanup/` and are not part of the
application image. See
[`CREDENTIAL_CATALOG_AUDIT_2026-12-01.md`](CREDENTIAL_CATALOG_AUDIT_2026-12-01.md)
and [`CREDENTIAL_SETUP_GUIDES.md`](CREDENTIAL_SETUP_GUIDES.md) for the full audit
and setup-guide coverage.

The marketplace shows only full native connectors: **303 visible native
connectors**. The other 224 registered entries are 212 hidden native aliases,
6 compatibility native connectors, 1 internal fixture, and 5 deprecated
surfaces retained for existing workflows.

Discovery hides internal test fixtures (`e2e_test`,
`e2e_test_polling_trigger`) and duplicate catalog aliases such as
`active_campaign` and `microsoft_teams`. Those keys remain registered so old
workflows and credentials still resolve, but they are not advertised as
separate integrations. The audit manifest records each entry's
`catalog_hidden`, `alias_of`, and `internal` fields.

The runtime **node registry currently exposes 188 node keys**, including the
provider-trigger and HTTP-polling trigger nodes. The certification manifest
under `docs/audit/flowsmith_connector_manifest.json` is synchronized with that
list; the completeness gate passes. "Registered" still does not mean every
vendor API has been live-certified.

### Catalog-only breakdown

The single catalog-only registry entry is an internal test fixture, not a
conversion target:

| Scope | Count | Meaning |
|---|---:|---|
| `internal` | **1** | Internal test fixture hidden from discovery |
| `deprecated` | **5** | Retired/unsafe/non-applicable entries hidden from discovery |
| `vendor` | **0** | No vendor action connectors remain |
| `trigger_alias` | **0** | All provider triggers are native or deprecated |
| `node_shadow` | **0** | All node shadows are now native aliases |
| `alias` | **0** | All catalog aliases are now native aliases |

This breakdown is enforced by `test_parity_connectors_full.py::test_catalog_only_scope_breakdown`.

### Native conversion batch 1

The first native batch has moved these ten entries out of catalog-only:

`action_network`, `bamboo_hr`, `chargebee`, `circle_ci`, `confluence`,
`contentful`, `customer_io`, `databricks`, `freshservice`, and `bitly`.

They use fixed vendor hosts, vendor-specific auth, and explicit operation maps
in `backend/app/connectors/vendor_rest.py`. Their tests mock the safe HTTP
client and cover host selection, required fields, auth failure, and operation
metadata. **They are contract-tested, not live-certified**; live credentials
are still required for vendor acceptance.

Batch 2, implemented from the n8n node reference implementations, adds:

`adalo`, `affinity`, `agile_crm`, `airtop`, `bannerbear`, `baserow`,
`brandfetch`, `bubble`, `dhl`, and `figma`.

Figma was not present in the original inventory, so it is a new native
connector; the total registered names is now **527**.

Batch 3, also mapped from n8n reference nodes, adds:

`drift`, `dropcontact`, `egoi`, `emelia`, `harvest`, `lemlist`,
`mailer_lite`, `mailgun`, `mattermost`, and `noco_d_b`.

Batch 4 adds:

`mailjet`, `message_bird`, `netlify`, `okta`, `onfleet`, `pushbullet`,
`travis_ci`, `webflow`, `wise`, and `zammad`.

Batch 5 adds:

`open_ai`, `paddle`, `sms77`, `taiga`, `monica_crm`, `nasa`, `npm`,
`marketstack`, `mailcheck`, and `mautic`.

Parallel batches 6-37 added the remaining supported native connectors in
`vendor_rest_batch6.py` through `vendor_rest_batch37.py`, plus the dedicated
OAuth2, AWS SigV4, Azure, Google, Firebase, SQL/LDAP, protocol, and alias
families. **0 vendor action candidates remain.** The former `form` (UI-only),
`flow` (retired upstream), and `execute_command` (RCE risk) entries are
deprecated and hidden. All original trigger aliases are now native triggers,
native trigger aliases, or deprecated lifecycle/retired entries; there are **0
unsupported trigger aliases**. The only catalog-only entry is one hidden
internal test fixture.

Batch 23 adds twelve fixed-host native connectors with static API-key,
basic, header, or query auth: `copper`, `freshworks_crm`, `gong`, `grist`,
`quick_base`, `rocketchat`, `vero`, `wekan`, `discourse`, `metabase`,
`grafana`, and `gotify`. OAuth2, multipart, and local-node entries remained
catalog-only with explicit reasons at that point; AWS SigV4 was completed in
batch 26.

Batch 24 adds nine more fixed-host native connectors:
`deep_l`, `disqus`, `line`, `elastic_security`, `cortex`, `post_hog`,
`salesmate`, `sea_table`, and `demio`.

Batch 25 adds seven more native connectors, including form-encoded and
body-key APIs: `e_r_p_next`, `mandrill`, `pushover`, `uptime_robot`, `vonage`,
`sendy`, and `splunk`.

Batch 26 adds a shared, AWS-published-test-vector-verified SigV4 signer in
`backend/app/connectors/aws_rest.py` and thirteen native AWS service
connectors: `aws_certificate_manager`, `aws_cognito`, `aws_comprehend`,
`aws_dynamo_d_b`, `aws_elb`, `aws_iam`, `aws_lambda`, `aws_rekognition`,
`aws_ses`, `aws_sns`, `aws_sqs`, `aws_textract`, and `aws_transcribe`.
Each operation names its real AWS action or JSON target and is signed against
the fixed regional service endpoint. AWS S3 remains the dedicated native `s3`
connector and is not duplicated.

### Native parity phase 27

The catalog-only vendor closure continues in independent batches:

- Batch 27 adds 10 native OAuth2 connectors: `help_scout`, `keap`, `reddit`,
  `spotify`, `strava`, `raindrop`, `microsoft_to_do`, `cisco_webex`,
  `go_to_webinar`, and `quick_books`.
- Batch 28 adds 9 static/API-key, GraphQL, JWT, and webhook connectors:
  `get_response`, `mocean`, `google_translate`, `google_perspective`,
  `google_books`, `google_cloud_natural_language`, `signl4`, `monday_com`,
  and `ghost`.
- Batch 29 adds 5 protocol-native connectors: `mindee` (multipart),
  `file_maker` (Data API sessions), `next_cloud` (WebDAV/OCS), `odoo`
  (JSON-2), and `unleashed_software` (HMAC query signatures).
- Batch 30 adds native `crate_db`, `quest_db`, and `ldap` connectors.
  `microsoft_sql` remains a native alias of `mssql`; `timescale_db` remains a
  native alias of `postgres` because TimescaleDB is a PostgreSQL extension.
- Batch 31 adds native `azure_cosmos_db` and `azure_storage` connectors with
  documented shared-key HMAC signing.
- Batch 32 adds 9 native Google OAuth2 connectors: `g_suite_admin`,
  `google_ads`, `google_analytics`, `google_business_profile`, `google_chat`,
  `google_contacts`, `google_slides`, `google_tasks`, and
  `google_cloud_storage`.
- Batch 33 adds native `google_firebase_cloud_firestore` and
  `google_firebase_realtime_database` connectors with service-account JWT
  exchange.
- Batch 34 adds 6 native OAuth2/client-credentials connectors:
  `facebook_graph_api`, `high_level`, `halo_p_s_a`, `pay_pal`, `bitwarden`,
  and `venafi_tls_protect_datacenter`.
- Batch 35 adds native `you_tube` read operations through Google OAuth2.
- Batch 36 adds native `twitter`/X read operations through the X API v2
  bearer token.
- Batch 37 closes the vendor edge cases: `twist`, `philips_hue`, and
  `linked_in` are native read-only connectors; `form`, `flow`, and
  `execute_command` remain explicitly unsupported (UI-only pause/resume,
  retired upstream, and arbitrary-shell RCE risk).
- Native node parity adds 22 first-class local nodes: `limit`, `sort`,
  `remove_duplicates`, `summarize`, `split_in_batches`, `sticky_note`,
  `simulate`, `time_saved`, `i_calendar`, `move_binary_data`,
  `convert_to_file`, `extract_from_file`, `spreadsheet_file`, `edit_image`,
  `debug_helper`, `html`, `jwt`, `totp`, `read_p_d_f`, `execution_data`,
  `ai_transform`, and `message_an_agent`.

Compatibility aliases now include the node-shadow and vendor-alias keys such as
`amqp`, `aws_s3`, `crypto`, `email_send`, `execute_workflow`, `function`,
`function_item`, `google_big_query`, `graph_q_l`, `if`, `markdown`,
`microsoft_sql`, `microsoft_teams`, `mongo_db`, `my_sql`, `no_op`,
`rabbit_m_q`, `read_binary_file`, `read_write_file`, `rss_feed_read`, `set`,
`timescale_db`, `write_binary_file`, and `xml`.

The node-shadow and alias cleanup replaces **121** catalog-only entries with
native alias connectors that delegate to existing native nodes or connectors.
Four trigger entries are native runtime aliases: `cron`, `interval`,
`schedule_trigger`, and `e2e_test_polling_trigger`. The 94-key trigger audit now
has **88 external native triggers**, **4 native trigger aliases**, **0
unsupported trigger aliases**, and **2 deprecated lifecycle/retired entries**
(`flow_trigger`, `workflow_trigger`). See
[`TRIGGER_RUNTIME.md`](TRIGGER_RUNTIME.md) for the trigger contract, waves, and
provider verification details.

Declared operations by kind:

| Kind | Declared operations |
|---|---:|
| Native | 1,560 |
| Native aliases | 277 |
| Catalog-only | 1 (internal fixture) |
| Deprecated | 9 |
| **Total** | **1,847** |

Focused phase-27/28/29 verification: **779 passed** (connectors, aliases,
triggers, local nodes, workflow static-data preservation, and parity guards).
Trigger-runtime verification: **487 passed** (signed webhooks, secret/token
receivers, polling, streams, handshake/lifecycle, Teams, GBP, parity, and
target certification). Generated-to-native conversion: **137 passed** (17
connectors, 49 native operations). Standalone n8n removal: **69 passed**
(connector registry, batch 14, native triggers, certification, and diagnostic
checks). Credential catalog cleanup: **51 passed** (type catalog, credential
management, credential API, connector credential tests, and business
connector contracts). Contract invariants: **9 passed** (node/connector
registry, idempotency, and execution schema contracts).

## What catalog-only means

A catalog-only connector is a **generic HTTP adapter**, not a native integration. It is useful for quick API experiments, but it does not implement vendor-specific resources, pagination, auth refresh, or error taxonomy.

Execution behavior:

- With an explicit `endpoint_url`: it performs a real, SSRF-guarded HTTP request.
- Without `endpoint_url`: it raises `CONNECTOR_NOT_CONFIGURED`.
- It **never** returns a synthetic success payload.

This is enforced by:

- `backend/app/connectors/parity_connectors.py`
- `backend/tests/test_no_fake_success.py`
- `backend/tests/test_parity_connectors_full.py`

## Public claims

Use these numbers unless this document and the script are updated together:

- **309 native connectors**
- **0 generated connectors**
- **212 hidden native aliases**
- **1 catalog-only entry** (internal fixture)
- **5 deprecated entries** (hidden; not native)
- **527 registered connector names**
- **303 visible marketplace connectors**

Do not describe the 527 registered names as "527 native connectors." Do not use registry names as proof of vendor coverage.

## Refresh

From `backend/`:

```bash
python scripts/connector_status.py
```

The script prints the current counts and a JSON summary. Update this file whenever the native/generated/catalog-only split changes.
