# Meta Lead Ads — End-to-End Lead Capture

Status: connector implemented; real-time trigger runtime already exists; live testing pending a Meta app/Page token.

## What is now available

### Connector: `meta_ads` (beta)

Read-only Graph API v20.0 operations:

| Operation | Endpoint | Purpose |
|---|---|---|
| `list_pages` | `GET /me/accounts` | Discover managed Pages |
| `list_leadgen_forms` | `GET /{page_id}/leadgen_forms` | List lead forms |
| `get_leadgen_form` | `GET /{form_id}` | Form questions and metadata |
| `list_leads` | `GET /{form_id}/leads` | Poll leads; supports `since`, `until`, `limit`, `after` |
| `get_lead` | `GET /{lead_id}` | Fetch `field_data` and attribution ids |

Credential: `meta_ads` with a long-lived **Page access token** in `access_token`, `static_token: true`, and a future `expires_at`. `app_id` / `app_secret` are optional for static tokens. The token needs:

```text
leads_retrieval
pages_show_list
pages_read_engagement
```

### Trigger: `facebook_lead_ads_trigger` (already native)

The platform already has a signed Meta webhook trigger:

- `GET` verification handshake using `hub.mode`, `hub.verify_token`, `hub.challenge`
- `POST` verification using `X-Hub-Signature-256` HMAC-SHA256 with the app secret
- Stable delivery idempotency key based on `leadgen_id`
- Available in the node palette as **Facebook Lead Ads Trigger**

Configuration:

```json
{
  "path": "meta-leads",
  "secret": "<META_APP_SECRET>",
  "verify_token": "<META_VERIFY_TOKEN>"
}
```

Callback URL:

```text
https://<public-host>/api/webhooks/meta-leads
```

## Recommended real-time flow

```text
Facebook Lead Ads Trigger
        ↓
Code: extract leadgen changes
        ↓
Meta Lead Ads: get_lead
        ↓
Code: flatten field_data
        ↓
HubSpot: search by email → create/update contact
   or Salesforce: create Lead
```

### 1. Extract the leadgen ids

The Meta event payload looks like:

```json
{
  "object": "page",
  "entry": [{
    "id": "<page_id>",
    "time": 1790000000,
    "changes": [{
      "field": "leadgen",
      "value": {
        "ad_id": "...",
        "form_id": "...",
        "leadgen_id": "...",
        "created_time": 1790000000,
        "page_id": "...",
        "adgroup_id": "..."
      }
    }]
  }]
}
```

Code node (`runOnceForAllItems`):

```js
var out = [];
var entries = ($json && $json.entry) ? $json.entry : [];
for (var i = 0; i < entries.length; i++) {
  var changes = entries[i].changes || [];
  for (var j = 0; j < changes.length; j++) {
    var change = changes[j] || {};
    if (change.field !== 'leadgen') continue;
    var value = change.value || {};
    out.push({ json: {
      leadgen_id: String(value.leadgen_id || ''),
      form_id: String(value.form_id || ''),
      page_id: String(value.page_id || entries[i].id || ''),
      ad_id: String(value.ad_id || ''),
      adgroup_id: String(value.adgroup_id || ''),
      created_time: value.created_time || null
    }});
  }
}
return out;
```

### 2. Fetch the full lead

`meta_ads` node, operation `get_lead`:

```json
{
  "operation": "get_lead",
  "params": {
    "lead_id": "{{ $json['leadgen_id'] }}"
  }
}
```

The Graph API returns `field_data` as an array of `{name, values}`. Flatten it in a Code node:

```js
var fields = {};
var data = $json.field_data || [];
for (var i = 0; i < data.length; i++) {
  var item = data[i] || {};
  fields[item.name] = (item.values && item.values[0]) || '';
}
return [{ json: {
  lead_id: $json.id || '',
  form_id: $json.form_id || '',
  created_time: $json.created_time || '',
  campaign_id: $json.campaign_id || '',
  ad_id: $json.ad_id || '',
  fields: fields,
  email: fields.email || '',
  first_name: fields.first_name || '',
  last_name: fields.last_name || '',
  phone: fields.phone_number || fields.phone || '',
  company: fields.company_name || ''
}}];
```

### 3. Write to the CRM

Salesforce `create` (Lead):

```json
{
  "operation": "create",
  "params": {
    "sobject": "Lead"
  },
  "body": {
    "FirstName": "{{ $json['first_name'] }}",
    "LastName": "{{ $json['last_name'] || 'Meta Lead' }}",
    "Email": "{{ $json['email'] }}",
    "Company": "{{ $json['company'] || 'Meta Lead' }}",
    "LeadSource": "Meta Ads",
    "Description": "Meta lead {{ $json['lead_id'] }} from form {{ $json['form_id'] }}"
  }
}
```

For HubSpot, use `search` on `contacts` by email, then `create` or `update` with `email`, `firstname`, `lastname`, `phone`, `company`, and a lead-source property.

## Deduplication

- The trigger runtime uses `leadgen_id` as the delivery idempotency key, so Meta retries do not create duplicate executions.
- For polling, dedupe on `lead_id` or email in the CRM. Store the last processed `created_time` (or `paging.cursors.after`) in a Data Table if you need a restart-safe cursor.

## Polling fallback

If webhook setup or app review is delayed:

```text
Schedule (every 5 minutes)
  → meta_ads.list_leadgen_forms (page_id)
  → Split forms
  → meta_ads.list_leads (form_id, since=<last cursor>, limit=100)
  → dedupe + CRM write
```

Polling still requires `leads_retrieval` and a Page token. Use a `since` value with a small overlap and dedupe by lead id.

## Live validation checklist

1. Create a Meta app and a test Page.
2. Add the Page token to the `meta_ads` credential.
3. Configure the Page webhook:
   - Callback: `https://<public-host>/api/webhooks/meta-leads`
   - Verify token: same as the trigger
   - Subscribe to `leadgen`
4. Use Meta's **Lead Ads Testing Tool** to send a test lead.
5. Verify:
   - Trigger returns 200 to Meta
   - Code extracts exactly one `leadgen_id`
   - `get_lead` returns `field_data`
   - CRM record is created once, with no duplicate on retry
6. Record the live result in `LIVE_CERTIFICATION_EVIDENCE.json` and promote `meta_ads` from beta to live-validated.

## Known limitations

- App review / `leads_retrieval` approval is external and can take time.
- The Page token must be long-lived; user tokens are not sufficient for lead retrieval.
- `field_data` keys vary by form; the flattening node must handle missing fields and custom questions.
- `list_pages` needs a user token, not a Page token. If using a Page token, supply the known `page_id` directly.
- No `linkedin_ads` equivalent exists; that remains partner-gated.

