# Emma's Diary Product Sync — Production Workflow Blueprint

Status: design + exact implementation spec  
Scope: Impact catalog ingestion → validation → batched `pushproducts` delivery → reconciliation → alerting  
Primary workflow: `My Workflow - Batched (50/request)` (`wf_emmas_batched_50` locally)  
Target: replace the current demo workflow with a fault-tolerant daily sync

> Deployment note: the code in this blueprint depends on `main` at `ec388a2` (Aggregate `batch_size`, Step Data pagination/lazy payloads). The staging server is still on an older build until PR #173 is merged and Jenkins deploys. Do not claim these fixes are live on the server until the deploy is verified.

---

## 0. Verified baseline (what actually happens today)

A full local run of the current batched workflow produced:

| Metric | Value |
|---|---|
| CSV rows parsed | 9,327 |
| `Stock Availability = Y` | 8,284 |
| `Stock Availability = N` | 1,043 |
| HTTP requests (pre-filtered batches of 50) | 166 |
| Last batch size | 34 |
| HTTP statuses | 166 × 201 |
| Runtime | 3.1 minutes |
| Partner response body | `[{"status": "201"}]` |
| Response meaning | request-level status; no per-SKU result |
| Rerun of the same 300 products | still 201, not 200 |
| Full 9,327-record run with one giant Code node | failed: `JSRuntimeError('Invalid Result Value')` |
| Full 9,327-record run with Aggregate `batch_size=50` | success |

Latest implementation run (2026-12-10, production workflow): live catalog 9,322 rows, 8,313 eligible, 187 batches, 187 × 201, 3.8 minutes, 187 ledger rows, run summary `success`.

Verified dataset facts (from the live Impact TSV):

| Fact | Value | Implication |
|---|---|---|
| Currency | GBP for all 9,327 rows | prices can be sent as decimal strings; no currency field in API |
| SKU | unique, non-empty, max length 14 | safe batch key |
| Title | non-empty, max length 145 | no truncation expected |
| Image URL | non-empty, all http(s) | image mapping is reliable |
| Description | max length 7,316; 1,055 eligible rows > 2,000; 98 > 4,000 | truncate at a partner-confirmed limit; 4,000 default |
| Description HTML | no real HTML tags; 4 rows contain stray `<`/`>` | use a narrow tag stripper, not a blanket `<[^>]*>` |
| Non-ASCII | 7,908 eligible descriptions, 127 titles | UTF-8 must be preserved; Dukpy handled it in the full run |
| Original Price | empty for 2,753 eligible rows | RRP is optional in practice |
| EAN | empty for 1,424 eligible rows | API has no EAN field |
| Category | 4,970 eligible rows are `Uncategorized` | the single largest mapping gap |
| Product URL | every row is an Impact affiliate redirect with the real URL in `u=` | decide direct URL vs affiliate URL |
| CSV delimiter | tab, auto-detected | Data Load `delimiter: ""` is correct |
| CSV transfer | gzip, 2.7 MB compressed / 25 MB decompressed | 50 MB download cap is adequate |

### Platform gaps found while validating

1. **Data Load silently truncates at 10,000 records.**
   `backend/app/nodes/dataload.py` caps `accumulated_records` at `MAX_IN_MEMORY_RECORDS = 10000`. At 9,327 rows there are only 673 rows of headroom. When the catalog grows, records beyond 10,000 are parsed into `summary.total_records` but never emitted downstream. This is silent data loss.
2. **Data Load catches its own failure and returns `success: false`.**
   It does not raise, so engine retries do not fire and downstream nodes can run with no records unless an explicit guard exists.
3. **HTTP 429 does not propagate `Retry-After`.**
   The engine supports `retry_after`, but `HTTPRequestNode` never sets it. A 429 with `Retry-After: 120` is retried after 2s/4s/8s instead of 120s.
4. **Per-item Code is capped at 1,000 input items.**
   At 50 rows per batch that is ~50,000 products. Raising the Data Load cap beyond that requires chunking the run.
5. **Per-node trace rows are capped at 2,500.**
   The HTTP node has 187 batches, well under the cap, and Step Data pagination exposes all loop iterations and request transactions. This is not a blocker for the current size.

---

## 1. Target architecture

```
Schedule Trigger (02:00 Europe/London) ─┐
Manual Trigger ──────────────────────────┴─► Data Load (Impact TSV)
                                                │
                                                ▼
                                   If success? ──false──► Stop and Error
                                                │true
                                                ▼
                                   If total_records > 0? ──false──► Stop and Error
                                                │true
                                                ▼
                                   If truncated? ──true──► Stop and Error
                                                │false
                                                ▼
                                   Loop Over Items (records[])
                                                │
                                                ▼
                                   Aggregate (batch_size=50, field=items)
                                                │ 187 items
                                                ▼
                                   Code: normalize + validate batch
                                                │
                                                ▼
                                   If sendable? ──false──┐
                                                │true   │
                                                ▼       │
                                   HTTP POST pushproducts
                                                │       │
                                                ▼       │
                                   Code: reconcile batch ◄┘
                                                │
                                                ▼
                                   Data Table: sync_batches (upsert)
                                                │
                                                ▼
                                   Aggregate (field=rows)
                                                │
                                                ▼
                                   Code: summarize run
                                                │
                                                ▼
                                   Data Table: sync_runs (upsert)
                                                │
                                                ▼
                                   If status == partial? ──true──► Stop and Error
                                                │false
                                                ▼
                                               End
```

Failure path: `settings.on_error_workflow_id` points to a second workflow:

```
Error Trigger → Code: format alert → Slack (#data-alerts)
```

### Why this shape

- Batching happens **before** any JavaScript. The JS runtime never sees 9,327 records.
- Every row is normalized and validated in a 50-row batch. Stock variants, missing prices, bad URLs, and schema drift are caught explicitly instead of silently dropped by an exact `Stock = "Y"` comparison.
- HTTP failures are isolated per batch. `continue_on_error` on the HTTP node lets the remaining 186 batches run; the failed batch becomes an `$error` item and is written to the ledger.
- Reconciliation is content-addressed by a deterministic `batch_key`, so reruns update the same ledger row instead of creating duplicates.
- The run is marked failed only after every batch has been attempted, so a partial partner outage does not hide the batches that succeeded.

**Performance trade-off:** batching all 9,327 rows and filtering in Code yields 187 batches (min 16, max 50 eligible products) instead of 166 full batches. That is ~13% more requests and ~30 seconds. It buys full-row validation and schema-drift detection. If request count is the binding constraint, use the optional pre-filter described in Step 3.

---

## 2. Node-by-node specification

Each step below gives the four requested dimensions:

1. Trigger & payload structure
2. Node logic and exact transformations
3. Conditional routing, error handling, retry fallbacks
4. Security and optimization notes

### Step 0 — Triggers

**Trigger & payload**

Two trigger nodes feed the same Data Load node:

```json
{
  "type": "schedule",
  "parameters": {
    "rules": [
      {
        "id": "daily-0200",
        "interval": "cron",
        "cron": "0 2 * * *",
        "timezone": "Europe/London",
        "collapsed": false
      }
    ]
  }
}
```

```json
{ "type": "manual_trigger", "parameters": {} }
```

Schedule output item:

```json
{
  "success": true,
  "timestamp": "2026-12-11T02:00:00+00:00",
  "Readable date": "December 11th 2026, 2:00:00 am",
  "Readable time": "2:00:00 am",
  "Day of week": "Friday"
}
```

Manual trigger output: `{ "success": true }`.

**Logic**

- No transformation. Both edges terminate at Data Load; the engine merges the trigger items.
- The schedule is daily at 02:00 London time. `zoneinfo` handles GMT/BST.
- The manual trigger exists for ad-hoc runs and demos.

**Routing / errors**

- A trigger node cannot fail in normal operation.
- If the schedule is disabled, no run starts; this is the intentional off switch.
- Do not create a second active workflow with the same schedule. One scheduler owner.

**Security / optimization**

- Do not put the schedule in a workspace-level default that another workflow also uses.
- Manual runs of an **inactive** workflow are previews (one item); activate the workflow for full-catalog runs. This is the existing engine behavior and is intentional.

---

### Step 1 — Catalog ingest (Data Load)

**Trigger & payload**

Input: the trigger item above. Output: one item:

```json
{
  "success": true,
  "summary": {
    "success": true,
    "execution_id": "exec_...",
    "filename": "catalog.tsv",
    "source_type": "url",
    "total_parsed": 9327,
    "total_records": 9327,
    "unique_count": 9327,
    "duplicate_count": 0,
    "invalid_count": 0,
    "persisted_count": 0,
    "duplicate_policy": "skip",
    "streaming_mode": "constant_memory_chunked",
    "source_metadata": { "...": "..." },
    "emitted_records": 9327,
    "truncated": false
  },
  "records": [ { "Unique Merchant SKU": "41484837290190", "...": "..." } ],
  "rows": [ { "Unique Merchant SKU": "41484837290190", "...": "..." } ],
  "invalid_records": [],
  "duplicate_records": []
}
```

`emitted_records` and `truncated` require the small Data Load patch in Section 9. Without it, the node still emits `records`, but the workflow cannot detect truncation.

**Exact parameters**

```json
{
  "source_mode": "url",
  "download_url": "{{ $env.IMPACT_CATALOG_URL }}",
  "format_override": "auto",
  "encoding": "utf-8",
  "delimiter": "",
  "quotechar": "\"",
  "escapechar": "",
  "has_header": true,
  "row_limit": 0,
  "batch_size": 1000,
  "timeout_seconds": 300,
  "max_download_bytes": 52428800,
  "duplicate_policy": "skip",
  "dedup_key": "Unique Merchant SKU",
  "persist_to_db": false,
  "field_mapping": {},
  "null_values": []
}
```

Key choices:

- `download_url` is an environment variable, not a literal. The Impact URL contains a signed token and must not live in the workflow JSON or exports.
- `row_limit: 0` means full catalog. For the canary run, set it to `300`.
- `delimiter: ""` auto-detects the tab delimiter. Do not hardcode `\t`; the source may change.
- `dedup_key` is set even though the current file has no duplicates. It protects future catalogs.
- `persist_to_db: false` avoids staged-table growth; the ledger is the audit trail.
- `max_download_bytes: 50 MB` covers the current 25 MB decompressed payload with headroom.

**Routing / errors**

The node itself returns `success: false` on download/parse failure instead of raising. Step 2 is mandatory:

- `success == false` → Stop and Error with the node's `error` / `error_code`.
- `total_records == 0` → Stop and Error: token expired, HTML login page, or empty file.
- `truncated == true` → Stop and Error: catalog exceeded the in-memory cap. Do not send a partial catalog.

There is no automatic retry. If a transient download failure is unacceptable, run the schedule twice (02:00 and 05:00) or add the `raise_on_error` platform patch described in Section 9. The partner upsert makes a repeated send safe once idempotency is confirmed.

**Security / optimization**

- The Impact URL token is a secret. Store it as an encrypted workspace environment variable; rotate it when Impact rotates the feed.
- SSRF validation is already enforced by Data Load; do not disable it.
- Keep `encoding: utf-8`; the source contains curly quotes and accented characters.
- Data Load streams in chunks, so memory is bounded by the 10,000-record cap, not the file size. Fix the cap before catalog growth, not after.

---

### Step 2 — Ingest guards

**Trigger & payload**

Three gates, each receiving the Data Load output item:

1. `If success` — left `{{ $json['success'] }}`, operator `is true`.
2. `If records > 0` — left `{{ $json['summary']['total_records'] }}`, operator `is greater than`, right `0`.
3. `If truncated` — left `{{ $json['summary']['truncated'] }}`, operator `is true`.

**Logic**

- These are pure guards. The true branch always forwards the original item.
- The false branches terminate with `Stop and Error`; they do not attempt partial processing.
- Keep the guards as separate nodes rather than one compound condition. If `success` is false, `summary` is absent and a compound condition could raise while evaluating a missing field.

**Routing / errors**

| Gate | False branch |
|---|---|
| `success` | `Stop and Error`: `{{ $json['error'] }}` (fallback: `Data Load failed`) |
| `total_records > 0` | `Stop and Error`: `Catalog returned 0 records. Check IMPACT_CATALOG_URL, the token, and the TSV format.` |
| `truncated` | `Stop and Error`: `Catalog exceeded the 10,000-row in-memory cap; records were truncated. Patch Data Load or split the catalog before sending.` |

`Stop and Error` raises a non-retryable execution error, which triggers the error workflow (Step 11).

**Security / optimization**

- Fail closed. A partial catalog send is worse than a failed run: it can mark products out of stock or leave stale prices.
- The guards cost three node evaluations per run, negligible.

---

### Step 3 — Fan-out and batching

**Trigger & payload**

Input: the Data Load item with `records[]`.  
Output of Loop Over Items: 9,327 items, one per record.  
Output of Aggregate: 187 items:

```json
{
  "items": [
    { "Unique Merchant SKU": "41484837290190", "...": "..." },
    { "Unique Merchant SKU": "41484837290191", "...": "..." }
  ]
}
```

**Exact parameters**

Loop Over Items:

```json
{ "field": "{{ $json['records'] }}" }
```

Aggregate:

```json
{ "field": "items", "batch_size": 50 }
```

**Logic**

- The Loop node is a visual splitter; it emits every record as its own item. It does not run the downstream graph 9,327 times per record; the engine batches multi-item inputs.
- Aggregate collects all 9,327 items and emits one item per 50. The last batch has 27 rows.
- `batch_size=50` is the partner-verified request size. Do not raise it without a partner-confirmed body limit.

**Routing / errors**

- If `records` is empty, Loop emits no items, Aggregate emits `{items: []}`, and the Code node produces a skipped batch. The run completes with a summary showing zero eligible products. This is a valid no-op.
- If Aggregate is misconfigured (`field` mismatch), the Code node sees `rows = []` and emits a skipped batch; the summary shows zero. Add a schema assertion in Code (Step 4) to distinguish a wiring error from a genuinely empty catalog.

**Security / optimization**

- `batch_size=50` is also the maximum number of API objects per request observed to work. Keeping it fixed makes payload size predictable.
- Do not set `batch_size` on the Loop node; it only annotates execution metadata. The actual batching is Aggregate's job.

**Optional performance variant (166 requests instead of 187):**

Insert an `If` before Aggregate:

```json
{
  "left": "{{ $json['Stock Availability'] }}",
  "operator": "matches regex",
  "right": "(?i)^\\s*(y|yes|true|1|in stock)\\s*$"
}
```

True → Aggregate; false → leave unconnected (out-of-stock rows are intentionally dropped). This is faster but bypasses per-row validation for the dropped rows and cannot report out-of-stock counts in the ledger. Use it only if the stock column is contractually limited to these values.

---

### Step 4 — Normalize and validate each batch (Code)

**Trigger & payload**

Input: one Aggregate item `{ "items": [ ... up to 50 raw rows ... ] }`.  
Output: one normalized batch item.

```json
{
  "batch_key": "b09f009a0-50",
  "run_id": "exec_a2c4f59a54d2",
  "run_date": "2026-12-10",
  "eligible_count": 50,
  "out_of_stock_count": 0,
  "rejected_count": 0,
  "source_rows": 50,
  "payload": "{\"products\":{\"product\":[...]}}",
  "payload_bytes": 93043,
  "sendable": true,
  "skip_reason": "",
  "first_sku": "41484837290190",
  "last_sku": "41485073547470",
  "category_unmapped": 50,
  "warnings": {
    "description_truncated": 0,
    "title_truncated": 0,
    "image_missing": 0,
    "rrp_missing": 37,
    "rrp_below_sale": 0,
    "category_unmapped": 50,
    "affiliate_url": 50,
    "zero_price": 0
  },
  "rejected_samples": []
}
```

**Node configuration**

```json
{
  "mode": "runOnceForEachItem",
  "language": "javascript",
  "max_memory_mb": 256
}
```

The full, tested code is in `docs/blueprints/emmas-diary/normalize_batch.js`. It is 286 lines and was executed against all 9,327 live rows in 187 batches with zero JS errors.

**Logic, in order**

1. Read `$json.items`; if absent, treat as `[]`.
2. For each row:
   - Trim and collapse whitespace; strip control characters.
   - Normalize stock: `Y`, `YES`, `TRUE`, `1`, `IN STOCK` (case-insensitive) → eligible; everything else → out of stock.
   - Require SKU and Title. Reject with `missing_sku` / `missing_title`.
   - Reject duplicate SKUs within the batch.
   - Reject non-GBP currency if a currency value is present.
   - Parse `Current Price` as a decimal; reject invalid or empty. A zero price is allowed but counted.
   - Validate `Product URL` as absolute http(s). If `USE_AFFILIATE_URL=false`, extract the clean destination from the `u=` query parameter.
   - Strip a narrow set of HTML tags, decode the five common entities, and truncate the description at 4,000 characters on a word boundary.
   - Build `Features` from the five bullet-point fields plus Colour, Material, Size, and Age Range.
   - Map `Category` through `CATEGORY_MAP` to `EmmasDiaryCategory` / `EmmasDiarySubCategory`. Unmapped categories are counted, not silently invented.
   - Take the main image plus Alternative 1–4 (five total). Invalid URLs are dropped.
   - Use `Original Price` as RRP only if it is valid and not below the sale price.
   - Truncate Title at 255 (current max is 145, so this is future-proofing).
3. Build the exact 19-field product object.
4. Compute `batch_key = "b" + fnv1a(sorted(all source SKUs).join("|")) + "-" + eligible_count`. The key is content-addressed and stable across reruns.
5. Serialize the payload and measure UTF-8 bytes. `sendable` is false if there are zero products or the payload exceeds 950,000 bytes.
6. Return one item. The engine flattens `{json: ...}`.

**Routing / errors**

- `sendable: true` → HTTP (Step 6).
- `sendable: false` → Reconcile (Step 7), which records status `skipped` with `skip_reason`.
- Deterministic code errors are not retryable. If the Code node raises, the run fails; the error workflow alerts. Fix the data, not the retry count.
- The 950 KB guard is intentionally below the usual 1 MB proxy limit. At 50 products the observed maximum was 229,263 bytes; the guard will only fire on pathological description growth.

**Security / optimization**

- No network, filesystem, or process access. The sandbox is the security boundary.
- Do not log the payload or SKU lists at info level; Step Data already captures the request payload behind auth.
- `max_memory_mb: 256` is enough for 50 products with 4,000-character descriptions. Raising it does not raise the JS engine limit; keep batches small instead.
- `CATEGORY_MAP` is the only place category strings should live. Do not scatter category logic across nodes.

---

### Step 5 — Send gate (If)

**Trigger & payload**

Input: the normalized batch item.  
True output: the same item. False output: the same item.

**Exact condition**

```json
{
  "combinator": "AND",
  "conditions": [
    {
      "id": "sendable",
      "left": "{{ $json['sendable'] }}",
      "operator": "is true",
      "right": "",
      "combinator": "AND"
    }
  ],
  "convertTypes": false
}
```

**Routing / errors**

- True → HTTP.
- False → Reconcile (records a skipped batch).
- Do not route false to `Stop and Error`: a batch with zero eligible products is normal when all 50 rows are out of stock. The summary decides whether the overall run is anomalous.

**Security / optimization**

- Keeping skipped batches in the same ledger gives a complete 187-row audit trail. A separate skip log would fragment the reconciliation.

---

### Step 6 — Push batch (HTTP Request)

**Trigger & payload**

Input: the normalized batch item.  
Request body: the raw `payload` string, exactly:

```json
{
  "products": {
    "product": [
      {
        "ProductMerchantID": "41484837290190",
        "BrandName": "Hape",
        "EmmasDiaryCategory": "",
        "EmmasDiarySubCategory": "",
        "Title": "Hape First Ride Toddler Balance Bike, Pink",
        "ProductDescription": "...",
        "Features": "Colour: Pink | Size: ...",
        "Dimensions": "",
        "ExternalMerchantURL": "https://ebebek.co.uk/products/hape-first-ride-toddler-balance-bike-pink",
        "ProductImageMerchantURL1": "https://cdn.shopify.com/...",
        "ProductImageMerchantURL2": "",
        "ProductImageMerchantURL3": "",
        "ProductImageMerchantURL4": "",
        "ProductImageMerchantURL5": "",
        "StockStatus": "Y",
        "RRP": "",
        "SalePrice": "46.99",
        "ProductMerchantName": "eBebek",
        "ProductOfferCode": null
      }
    ]
  }
}
```

Response on success (verified):

```json
[ { "status": "201" } ]
```

The response is request-level only. It does not say which SKU was created, updated, or rejected. Do not infer per-product success from it.

**Exact node parameters**

```json
{
  "method": "POST",
  "url": "https://stagingeapi.emmasdiary.co.uk/v1/shop.asmx/pushproducts",
  "sendQuery": false,
  "sendHeaders": true,
  "sendBody": true,
  "specifyBody": "raw",
  "body_format": "json",
  "bodyContentType": "json",
  "jsonBodyMode": "raw",
  "body": "{{ $json['payload'] }}",
  "rawBody": "{{ $json['payload'] }}",
  "headers": {
    "Accept": "application/json",
    "Content-Type": "application/json; charset=utf-8",
    "X-Flowsmith-Run-Id": "{{ $json['run_id'] }}",
    "X-Flowsmith-Run-Date": "{{ $json['run_date'] }}",
    "X-Flowsmith-Batch": "{{ $json['batch_key'] }}",
    "X-Flowsmith-Product-Count": "{{ $json['eligible_count'] }}",
    "X-Flowsmith-Payload-Bytes": "{{ $json['payload_bytes'] }}",
    "X-Flowsmith-First-SKU": "{{ $json['first_sku'] }}",
    "X-Flowsmith-Last-SKU": "{{ $json['last_sku'] }}"
  },
  "authentication": "generic",
  "auth_type": "api_key",
  "api_key_name": "AuthKey",
  "api_key_in": "header",
  "auth_token": "",
  "timeout_seconds": 60,
  "follow_redirects": false,
  "max_redirects": 0,
  "ignore_ssl_issues": false,
  "response_format": "json",
  "max_response_bytes": 1048576,
  "pagination_mode": "none",
  "max_pages": 1,
  "on_error_action": "fail",
  "credentials": { "http": "cred_emmas_diary_staging" }
}
```

Node settings (engine-level, separate from parameters):

```json
{
  "retry_max_attempts": 3,
  "retry_backoff_seconds": 2,
  "continue_on_error": true,
  "item_concurrency": 5,
  "timeout_seconds": 65
}
```

**Why the auth configuration is written this way**

- The `http` credential stores the AuthKey as `api_key`, encrypted at rest.
- `auth_type: "api_key"`, `api_key_name: "AuthKey"` makes the HTTP node inject the header itself. Do not duplicate `AuthKey` in `headers`.
- With `auth_token` empty, the node falls back to the credential's `api_key` (verified in `http_request.py`). The secret never appears in an expression or the workflow JSON.
- The custom `X-Flowsmith-*` headers are the only way to recover batch metadata after the HTTP node replaces the item with the response. The partner ignores unknown headers; verify this with the canary run.

**Retry and failure behavior**

The engine's per-item path is used because the HTTP node receives 187 items:

| Response | Retry? | Final behavior |
|---|---|---|
| 200/201/202 | no | success item → Reconcile |
| 400 validation | no | `$error` item → Reconcile → ledger `failed` |
| 401 invalid key | no | `$error` item; batch fails; run continues |
| 403 WAF/IP | no | `$error` item; batch fails; run continues |
| 404 wrong path | no | `$error` item |
| 408/504 timeout | yes, 3 retries | then `$error` item |
| 429 rate limit | yes, 3 retries | then `$error` item |
| 500/502/503/504 | yes, 3 retries | then `$error` item |

Backoff is 2s, 4s, 8s, capped at 60s. If a 429 includes `Retry-After`, the current HTTP node ignores it; Section 9 gives the patch.

`continue_on_error: true` is what allows the run to finish all 187 batches even when one fails. The failed item is shaped as:

```json
{
  "$error": { "code": "HTTP_500", "message": "...", "details": { "statusCode": 500 } },
  "success": false,
  "item": { "batch_key": "b...", "run_id": "exec_...", "eligible_count": 50, "...": "..." }
}
```

**Security and optimization**

- `follow_redirects: false` prevents the AuthKey from leaking to a redirect target.
- `ignore_ssl_issues: false` keeps certificate validation on.
- `max_response_bytes: 1 MB` is ample for `[{"status":"201"}]` and blocks a WAF HTML page from bloating telemetry.
- `item_concurrency: 5` is the verified safe default. 187 requests at ~4.3s each complete in ~3 minutes. If the partner returns 429, lower to 3; do not raise to 10 without a written rate limit.
- The URL is fixed. There is no user-controlled host, so SSRF surface is minimal.

---

### Step 7 — Reconcile each batch (Code)

**Trigger & payload**

Input is one of:

- a success response item `{body, statusCode, request: {headers}, ...}`
- an `$error` item from HTTP
- a skipped batch item from the If false branch `{sendable: false, skip_reason, ...}`

Output: one ledger row.

```json
{
  "batch_key": "b09f009a0-50",
  "run_id": "exec_a2c4f59a54d2",
  "run_date": "2026-12-10",
  "status": "success",
  "http_status": 201,
  "product_count": 50,
  "payload_bytes": 93043,
  "first_sku": "41484837290190",
  "last_sku": "41485073547470",
  "response_statuses": "201",
  "response_parse_error": false,
  "error_code": "",
  "error_message": ""
}
```

**Node configuration**

```json
{
  "mode": "runOnceForEachItem",
  "language": "javascript",
  "max_memory_mb": 256
}
```

The full tested code is in `docs/blueprints/emmas-diary/reconcile_batch.js`.

**Logic**

1. If `$json.sendable === false`, emit `status: "skipped"`, `http_status: 0`, `error_code: skip_reason`. No HTTP metadata exists.
2. If `$json.$error` exists, use `$json.item` as the source for `batch_key`, `run_id`, counts, and SKUs. Extract `http_status` from `$json.$error.details.statusCode` when present.
3. Otherwise, read the success item. Extract `X-Flowsmith-*` headers case-insensitively from `$json.request.headers`.
4. Parse `$json.body`:
   - If it is a string, `JSON.parse` in a try/catch.
   - If it is an array, collect each element's `status` / `statusCode`.
   - If it is an object, treat it as a single element.
5. `ok` is true only when there is no `$error`, the HTTP status is 2xx, and every partner status starts with `2`.
6. Truncate `error_message` at 500 characters.
7. Never throw. A reconciliation error must not lose the batch.

**Routing / errors**

- All rows, including failures and skips, flow to the ledger (Step 8).
- A partner body with a non-2xx status is marked `PARTNER_STATUS`, even if HTTP returned 200/201.
- A malformed JSON body is marked `RESPONSE_PARSE`; the HTTP status still decides `ok` only if there are no statuses to check. For a 201 with malformed body, `ok` remains true because `httpOk` is true and `bodyOk` has no entries. If the partner is expected to return JSON, treat `RESPONSE_PARSE` as a warning and inspect it in the ledger.

**Security / optimization**

- Only batch metadata and status strings are retained. Do not store the full 93 KB payload or the full response body in the ledger.
- Header lookup is case-insensitive because HTTP libraries may normalize case.
- The Code node is stateless; rerunning it produces the same row for the same input.

---

### Step 8 — Batch ledger (Data Table)

**Trigger & payload**

Input: one reconciled row per batch (187 items).  
Output: the upserted row (the Data Table node returns `{id, ...row_data}`).

**Exact parameters**

```json
{
  "table_id": "dt_sync_batches",
  "operation": "upsert",
  "upsert_key": "batch_key",
  "row_data": {
    "batch_key": "{{ $json['batch_key'] }}",
    "run_id": "{{ $json['run_id'] }}",
    "run_date": "{{ $json['run_date'] }}",
    "status": "{{ $json['status'] }}",
    "http_status": "{{ $json['http_status'] }}",
    "product_count": "{{ $json['product_count'] }}",
    "payload_bytes": "{{ $json['payload_bytes'] }}",
    "first_sku": "{{ $json['first_sku'] }}",
    "last_sku": "{{ $json['last_sku'] }}",
    "response_statuses": "{{ $json['response_statuses'] }}",
    "error_code": "{{ $json['error_code'] }}",
    "error_message": "{{ $json['error_message'] }}",
    "attempted_at": "{{ $now }}"
  }
}
```

Settings:

```json
{
  "retry_max_attempts": 2,
  "retry_backoff_seconds": 1,
  "continue_on_error": false
}
```

**Logic**

- Upsert on `batch_key`, not on `run_id`. A rerun of the same batch updates the existing row (`_upsert: "updated"`) instead of creating a duplicate.
- `attempted_at` is the wall-clock time of the ledger write. It is close enough to the request time for operations.
- The Data Table node runs per item (187 times); each call is a single-row upsert.

**Routing / errors**

- A ledger failure fails the run. Do not set `continue_on_error` here: losing the audit row after a successful partner send is worse than failing loudly.
- The retry budget covers transient database contention.

**Security / optimization**

- Store counts and statuses, not payloads. The ledger is safe to expose to operations.
- Index `batch_key` (unique) and `run_id` for dashboard queries.
- 187 rows/day is ~68k rows/year; retention of 12 months is reasonable.

---

### Step 9 — Run summary (Aggregate + Code)

**Trigger & payload**

Input to Aggregate: 187 ledger rows from Step 8.  
Aggregate output: `{ "rows": [ ...187 rows... ] }`.  
Summary output: one item.

```json
{
  "run_id": "exec_a2c4f59a54d2",
  "run_date": "2026-12-10",
  "finished_at": "2026-12-10T07:46:31+00:00",
  "total_batches": 187,
  "success_batches": 187,
  "failed_batches": 0,
  "skipped_batches": 0,
  "oversize_skips": 0,
  "products_processed": 8284,
  "products_sent": 8284,
  "status": "success",
  "action_required": false,
  "failed_keys": "",
  "skipped_keys": "",
  "error_message": ""
}
```

**Exact parameters**

Aggregate:

```json
{ "field": "rows", "batch_size": 0 }
```

Summary Code:

```json
{
  "mode": "runOnceForAllItems",
  "language": "javascript",
  "max_memory_mb": 256
}
```

The full tested code is in `docs/blueprints/emmas-diary/summarize_run.js`.

**Logic**

- Sum `product_count` for every row into `products_processed`.
- Sum only `status == "success"` rows into `products_sent`.
- Count `failed`, `skipped`, and specifically `skipped` rows with `error_code == "payload_too_large"` into `oversize_skips`.
- `action_required` is true when `failed_batches > 0` or `oversize_skips > 0`.
- `status` is `empty`, `partial`, or `success`.
- `error_message` names the failed batch keys (max 20) so the alert is actionable.
- `finished_at` uses `{{ $now }}` interpolation; Code nodes do not expose `$now` directly.

**Routing / errors**

- The summary node runs once because Aggregate collapsed 187 items into one.
- If the ledger is empty, Aggregate emits `{rows: []}` and the summary reports `empty`. The earlier ingest guards should have prevented this.

**Security / optimization**

- Aggregating 187 small rows is cheap. Do not aggregate the raw 9,327 records here; that would reintroduce the memory problem.
- The summary is the only item that should be sent to Slack on success. Batch-level success messages would create 187 notifications.

---

### Step 10 — Run record and failure escalation

**Trigger & payload**

Input: the summary item.  
Data Table output: the upserted run row.

**Exact parameters**

```json
{
  "table_id": "dt_sync_runs",
  "operation": "upsert",
  "upsert_key": "run_id",
  "row_data": {
    "run_id": "{{ $json['run_id'] }}",
    "run_date": "{{ $json['run_date'] }}",
    "finished_at": "{{ $json['finished_at'] }}",
    "total_batches": "{{ $json['total_batches'] }}",
    "success_batches": "{{ $json['success_batches'] }}",
    "failed_batches": "{{ $json['failed_batches'] }}",
    "skipped_batches": "{{ $json['skipped_batches'] }}",
    "oversize_skips": "{{ $json['oversize_skips'] }}",
    "products_processed": "{{ $json['products_processed'] }}",
    "products_sent": "{{ $json['products_sent'] }}",
    "status": "{{ $json['status'] }}",
    "failed_keys": "{{ $json['failed_keys'] }}",
    "skipped_keys": "{{ $json['skipped_keys'] }}",
    "error_message": "{{ $json['error_message'] }}"
  }
}
```

After the table, `If status == partial`:

```json
{
  "left": "{{ $json['status'] }}",
  "operator": "is equal to",
  "right": "partial"
}
```

True → `Stop and Error`:

```json
{
  "error_type": "errorMessage",
  "error_message": "{{ $json['error_message'] }}"
}
```

False → end.

**Logic**

- The run row is written before the failure escalation. A partial run must leave a business record even though the execution ends as failed.
- The `Stop and Error` message carries the failed batch keys. The error workflow (Step 11) formats it for Slack.
- Do not use `continue_on_error` on the run summary table. If the run record cannot be written, the execution should fail.

**Routing / errors**

- `status: success` → no error.
- `status: empty` → no error (legitimate no-op; investigate only if recurring).
- `status: partial` → `Stop and Error`, which triggers `settings.on_error_workflow_id`.
- If the Data Table upsert fails, the run fails before the escalation; the error workflow still fires because the node raises.

**Security / optimization**

- The run table is the business-facing dashboard source. Keep it small and indexed by `run_date`.
- `failed_keys` is capped at 20 to keep the alert readable. Full details are in `sync_batches`.

---

### Step 11 — Error workflow (separate workflow)

**Trigger & payload**

`Error Trigger` receives:

```json
{
  "error": {
    "message": "Emma's Diary sync partial failure: 3/187 batches failed...",
    "code": "STOP_AND_ERROR",
    "node_id": "stop_and_error_1",
    "details": { "input_items_count": 1 }
  },
  "failed_execution_id": "exec_...",
  "failed_workflow_id": "wf_emmas_batched_50",
  "timestamp": "2026-12-10T07:46:31+00:00"
}
```

**Logic (Code node)**

```js
var e = $json.error || {};
var details = e.details || {};
var lines = [
  ':rotating_light: Emma\'s Diary sync failed',
  'Workflow: ' + ($json.failed_workflow_id || ''),
  'Execution: ' + ($json.failed_execution_id || ''),
  'Node: ' + (e.node_id || 'unknown'),
  'Code: ' + (e.code || 'unknown'),
  'HTTP: ' + (details.statusCode || 'n/a'),
  'Message: ' + (e.message || '')
];
return [{ json: { text: lines.join('\n') } }];
```

Slack node:

```json
{
  "webhook_url": "{{ $env.SLACK_ALERTS_WEBHOOK }}",
  "channel": "#data-alerts",
  "text": "{{ $json['text'] }}"
}
```

Settings:

```json
{ "continue_on_error": true }
```

**Routing / errors**

- The error workflow is single-level: its own failures never cascade. It is started with trigger `error_handler`.
- If Slack is down, the alert is lost; add an email fallback only if the team needs a second channel.
- Do not put the main workflow's failure logic in the error workflow. The main workflow must decide partial vs success; the error workflow only transports the message.

**Security / optimization**

- The Slack webhook URL is a secret. Store it in `SLACK_ALERTS_WEBHOOK` (encrypted workspace env), not in the node JSON.
- Link the workflow with `settings.on_error_workflow_id` in the main workflow. The engine also supports a workspace-level `DEFAULT_ERROR_WORKFLOW_ID` and an active workflow containing an `error_trigger`; the explicit ID is preferred.
- Keep the alert message under Slack's block limits. The summary already caps failed keys at 20.

---

## 3. Data mapping matrix

| Impact CSV field | API field | Rule | Gap / action |
|---|---|---|---|
| `Unique Merchant SKU` | `ProductMerchantID` | trim, required, unique | none; max 14 chars |
| `Manufacturer` | `BrandName` | trim |  |
| `Category` | `EmmasDiaryCategory` | map via `CATEGORY_MAP` | 4,970 eligible rows are `Uncategorized`; taxonomy required |
| `Product Type` | `EmmasDiarySubCategory` | map via `CATEGORY_MAP` | same taxonomy dependency |
| `Product Name` | `Title` | trim, max 255 | none; max 145 |
| `Product Description` | `ProductDescription` | strip narrow HTML, decode entities, max 4,000 | 98 rows truncated at 4,000; confirm partner limit |
| `Product Bullet Point 1–5`, `Color`, `Material`, `Size`, `Age Range` | `Features` | join with ` \| `, max 2,000 | only 16 rows have bullet points; colour/material/size/age supplement |
| (no source field) | `Dimensions` | empty | partner may require; source has no structured dimensions |
| `Product URL` | `ExternalMerchantURL` | prefer `u=` destination; otherwise affiliate URL | all 8,284 are affiliate redirects; confirm partner policy |
| `Image URL` + `Alternative Image URL 1–4` | `ProductImageMerchantURL1–5` | absolute http(s) only | all main images valid; Alt 5 is intentionally dropped (API has 5 slots) |
| `Stock Availability` | `StockStatus` | only `Y` rows are sent; send `"Y"` | current values are exactly Y/N; normalization handles future variants |
| `Original Price` | `RRP` | decimal string; blank if missing or below sale | 2,753 eligible rows have no RRP |
| `Current Price` | `SalePrice` | decimal string, required | all valid; 0.00 allowed with warning |
| (constant) | `ProductMerchantName` | `"eBebek"` | confirm exact merchant name with Emma's Diary |
| (none) | `ProductOfferCode` | `null` | current 201 responses accept null; confirm |
| `Currency` | (not in API) | require GBP | all rows GBP |
| `EAN` | (not in API) | ignored | 1,424 eligible rows have no EAN; no field to send |
| `Condition`, `Bundle`, `Promotion`, `Unit Price` | (not in API) | ignored | confirm whether any are required in `Features` or a separate field |

---

## 4. Edge-case matrix

| # | Edge case | Detection | Behavior |
|---|---|---|---|
| 1 | Impact URL token expired / login page | Data Load `success:false`, or `total_records:0` | Stop and Error; alert |
| 2 | Catalog download timeout | Data Load `success:false` | Stop and Error; retry next schedule/manual |
| 3 | Catalog > 10,000 rows | `summary.truncated` after patch | Stop and Error; never send partial |
| 4 | TSV delimiter changes | Data Load parses 1 column / 0 records | caught by `total_records` and per-batch required fields |
| 5 | Required column renamed | each batch rejects rows with `missing_sku`/`missing_title` | summary shows high rejects; alert threshold |
| 6 | Duplicate SKU in file | Data Load dedupe + Code `duplicate_sku_in_batch` | rejected sample; first occurrence wins |
| 7 | Stock value `y`, `YES`, `1`, `In Stock` | `stockFlag` normalization | treated as eligible |
| 8 | Missing/empty title | Code reject | `missing_title`; not sent |
| 9 | Missing SKU | Code reject | `missing_sku`; not sent |
| 10 | Price with `£`, commas | `price()` strips symbols and normalizes | `46.99` |
| 11 | Price `1.234,56` (EU format) | both separators present | current rule strips commas; add a locale rule if the feed changes |
| 12 | Zero price | `sale.value === "0.00"` | allowed; warning count |
| 13 | RRP lower than sale | comparison | RRP blanked; warning |
| 14 | RRP missing | empty parse | blank RRP; warning |
| 15 | Description > 4,000 chars | length check | truncated on word boundary; warning |
| 16 | Description contains HTML tags | narrow tag stripper | tags removed; stray `<`/`>` preserved |
| 17 | Non-ASCII / curly quotes / emoji | UTF-8 body | verified through Dukpy; `charset=utf-8` |
| 18 | Affiliate URL | `u=` extraction | direct URL sent; warning count |
| 19 | Image URL missing/invalid | `validUrl` | blank slot; warning; row still sent |
| 20 | Category `Uncategorized` | `CATEGORY_MAP` miss | empty category; warning count; confirm whether partner accepts |
| 21 | Partner 400 (validation) | HTTP 400 | no retry; ledger `failed`; continue other batches |
| 22 | Partner 401 (bad key) | HTTP 401 | no retry; ledger `failed`; run continues then alerts |
| 23 | Partner 403 (IP/WAF) | HTTP 403 | no retry; ledger `failed`; alert names the IP allowlist |
| 24 | Partner 404 (path) | HTTP 404 | no retry; ledger `failed` |
| 25 | Partner 429 | HTTP 429 | 3 retries with 2/4/8s; then failed |
| 26 | Partner 5xx | 500/502/503/504 | 3 retries; then failed |
| 27 | Request timeout | 408/504 or httpx timeout | 3 retries; then failed |
| 28 | Partner returns 201 with non-2xx body status | body parse | ledger `PARTNER_STATUS`; failed |
| 29 | Partner response not JSON | body parse | `RESPONSE_PARSE`; HTTP status still decides |
| 30 | One batch fails, others succeed | per-item `$error` | 186 still send; summary `partial`; Stop and Error |
| 31 | Worker crash mid-run | missing ledger rows | rerun; batch_key upsert prevents duplicate rows; confirm partner idempotency |
| 32 | Schedule overlap | two runs same day | partner upsert; add run lock if overlap becomes real |
| 33 | Catalog grows > 50,000 (1,000 batches) | Code per-item cap | chunk the run or raise `MAX_PER_ITEM_INPUTS` |
| 34 | Trace rows > 2,500 | engine cap | Step Data still paginates request/loop data; add a truncation notice if needed |
| 35 | AuthKey rotated | 401 across all batches | update credential only; no workflow change |
| 36 | Slack webhook revoked | Slack node error | `continue_on_error`; check error workflow execution |

---

## 5. Rate limits, retries, throughput

### Verified throughput

- 187 batches at 5 concurrent, ~4.3s per request = ~160s of request time, ~3–4 minutes wall clock.
- 166-batch variant = ~2.5–3 minutes.
- Daily volume: 187 requests/day. This is negligible for any normal partner quota.
- Peak payload: 229,263 bytes observed; guard 950,000 bytes.
- Average payload: ~80 KB.

### Retry budget

| Layer | Setting | Effect |
|---|---|---|
| HTTP node | `retry_max_attempts: 3`, `retry_backoff_seconds: 2` | 4 total attempts, 2/4/8s backoff |
| HTTP node | `continue_on_error: true` | failed batch does not stop the other 186 |
| Data Table | `retry_max_attempts: 2`, backoff 1s | transient DB contention |
| Data Load | no engine retry | guard + next schedule/manual |
| Code | no retry | deterministic; fix data/code |

Worst case if the partner is fully down: 187 batches × 4 attempts × (request timeout + backoff) can take ~15–20 minutes. That is acceptable for a daily job, but add a circuit breaker if the partner starts timing out globally:

- Optional: a canary batch (first batch only) with `item_concurrency: 1`, then If canary failed → Stop before the full run.
- Optional: after N consecutive failures, stop. Flowsmith has no native circuit breaker; a small Code/Data Table check can implement it.

### Rate-limit posture

- Start at `item_concurrency: 5`. The verified run produced no 429s.
- If 429s appear, drop to 3 and keep the backoff. Do not increase until the partner confirms a limit.
- Ask the partner for: requests/minute, concurrent connections, max products/request, max body bytes, and whether `Retry-After` is returned.
- The 50-product batch is deliberate: it keeps each request small and retryable. A 500-product batch would reduce request count but make retries and partial failures much more expensive.

---

## 6. Security checklist

- [ ] Move the AuthKey out of the workflow JSON and into an `http` credential. Rotate the current key; it has been present in exports.
- [ ] Move the Impact catalog URL (signed token) into `IMPACT_CATALOG_URL`.
- [ ] Move the Slack webhook into `SLACK_ALERTS_WEBHOOK`.
- [ ] Keep `ignore_ssl_issues: false` and `follow_redirects: false` on the HTTP node.
- [ ] Do not log payloads or headers at info level. Step Data request headers are redacted; verify after deploy.
- [ ] Store only counts/statuses in the ledger, not full payloads.
- [ ] Give the Data Tables workspace-admin-only access.
- [ ] Allowlist the server egress IP (`109.199.116.129`) with Emma's Diary; use a static NAT/egress IP.
- [ ] Rotate the exposed superadmin password from commit `a82f748`.
- [ ] Sanitize exports before sharing: `My_Workflow_Batched.json` currently contains the AuthKey in plaintext.
- [ ] Keep the partner credential scoped to staging until production is approved; use a separate credential for production.

---

## 7. Data Table schemas

### `dt_sync_batches`

| Column | Type | Notes |
|---|---|---|
| `batch_key` | text, unique | content-addressed; upsert key |
| `run_id` | text | execution id |
| `run_date` | text | `YYYY-MM-DD` |
| `status` | text | `success`, `failed`, `skipped` |
| `http_status` | number | 0 for skipped |
| `product_count` | number | eligible products in the batch |
| `payload_bytes` | number | UTF-8 payload size |
| `first_sku` | text | debugging |
| `last_sku` | text | debugging |
| `response_statuses` | text | comma-separated partner statuses |
| `error_code` | text | e.g. `HTTP_500`, `payload_too_large` |
| `error_message` | text | max 500 chars |
| `attempted_at` | text | ISO-8601 |

Indexes: unique `batch_key`, non-unique `run_id`, `run_date`, `status`.

### `dt_sync_runs`

| Column | Type | Notes |
|---|---|---|
| `run_id` | text, unique | upsert key |
| `run_date` | text | `YYYY-MM-DD` |
| `finished_at` | text | ISO-8601 |
| `total_batches` | number | 187 |
| `success_batches` | number |  |
| `failed_batches` | number |  |
| `skipped_batches` | number |  |
| `oversize_skips` | number | payload guard |
| `products_processed` | number | 8,284 |
| `products_sent` | number | 8,284 |
| `status` | text | `success`, `partial`, `empty` |
| `failed_keys` | text | comma-separated, max 20 |
| `skipped_keys` | text | comma-separated, max 20 |
| `error_message` | text | alert text |

Indexes: unique `run_id`, non-unique `run_date`, `status`.

### Optional `dt_sync_rejects`

If the catalog later produces persistent invalid rows, add a rejects table:

| Column | Type |
|---|---|
| `run_id` | text |
| `batch_key` | text |
| `sku` | text |
| `reason` | text |
| `created_at` | text |

This requires a small parallel branch from the normalize Code node and is not needed while `rejected_count` is zero.

---

## 8. Exact node JSON (copy/paste targets)

### Aggregate

```json
{
  "id": "aggregate_1",
  "name": "Batch eligible products",
  "type": "aggregate",
  "version": 1,
  "parameters": { "field": "items", "batch_size": 50 },
  "settings": {}
}
```

### If sendable

```json
{
  "id": "if_sendable",
  "name": "Sendable?",
  "type": "if_condition",
  "version": 1,
  "parameters": {
    "combinator": "AND",
    "convertTypes": false,
    "conditions": [
      {
        "id": "sendable",
        "left": "{{ $json['sendable'] }}",
        "operator": "is true",
        "right": "",
        "combinator": "AND"
      }
    ]
  },
  "settings": {}
}
```

### HTTP Request

See Step 6. The critical fields are `rawBody`, `auth_type: api_key`, `api_key_name: AuthKey`, `credentials.http`, `on_error_action: fail`, and the node settings `retry_max_attempts`, `retry_backoff_seconds`, `continue_on_error`, `item_concurrency`.

### Reconcile Code

```json
{
  "id": "code_reconcile",
  "name": "Reconcile batch",
  "type": "code",
  "version": 1,
  "parameters": {
    "mode": "runOnceForEachItem",
    "language": "javascript",
    "max_memory_mb": 256,
    "code": "/* paste docs/blueprints/emmas-diary/reconcile_batch.js */"
  },
  "settings": {}
}
```

### Stop and Error

```json
{
  "id": "stop_partial",
  "name": "Fail partial run",
  "type": "stop_and_error",
  "version": 1,
  "parameters": {
    "error_type": "errorMessage",
    "error_message": "{{ $json['error_message'] }}"
  },
  "settings": {}
}
```

---

## 9. Required platform patches

### 9.1 Data Load: expose truncation and make the cap configurable

File: `backend/app/nodes/dataload.py`

Add a parameter:

```python
max_in_memory_records: int = Field(
    default=10000,
    ge=1,
    le=100000,
    description="Maximum parsed records kept in memory and emitted downstream.",
)
```

Replace the hardcoded constant:

```python
MAX_IN_MEMORY_RECORDS = params.max_in_memory_records
```

Add to the summary output:

```python
"emitted_records": len(accumulated_records),
"truncated": total_parsed > len(accumulated_records),
```

Optional but recommended: when `truncated` is true, raise `NodeExecutionError` with code `DATALOAD_TRUNCATED` instead of returning a partial result. That makes the failure impossible to ignore, even if a workflow forgets the guard.

### 9.2 HTTP Request: honor `Retry-After` on 429

File: `backend/app/nodes/http_request.py`, in the `response.status_code >= 400` branch:

```python
if response.status_code == 429:
    retry_after = response.headers.get("retry-after")
    err = NodeExecutionError(
        f"HTTP 429 Too Many Requests: {body_summary}",
        code="HTTP_429",
        node_id=self.node_type,
        retryable=True,
        details={
            "statusCode": 429,
            "url": str(getattr(response, "url", url) or url),
            "method": params.method,
            "headers": safe_headers,
            "body": resp_body,
        },
    )
    if retry_after:
        try:
            err.retry_after = float(retry_after)
        except (TypeError, ValueError):
            pass
    raise err
```

The engine's retry loop already reads `retry_after` and caps it at `MAX_RETRY_BACKOFF_S` (60s).

### 9.3 Optional: Data Load `raise_on_error`

Data Load currently returns `success:false` instead of raising. Add a setting:

```python
raise_on_error: bool = Field(
    default=False,
    description="Raise instead of returning success=false so engine retries apply.",
)
```

Then in the `except NodeExecutionError` block, re-raise when `params.raise_on_error` is true. This is the cleanest way to get automatic retries for transient downloads. Until then, the explicit guard is mandatory.

### 9.4 HTTP Request: raw body, credential header name, header coercion

Implemented in `backend/app/nodes/http_request.py`:

- `headers` and `on_init_headers` values are coerced to strings. Expressions such as `{{ $json['eligible_count'] }}` resolve to integers, and Pydantic previously rejected them.
- A `rawBody`-only node now implies `jsonBodyMode: "raw"` when no `body`/`bodyParameters` are provided, so the raw JSON is actually sent instead of an empty object.
- With an `http` credential and `auth_type: api_key`, the node now uses its own `api_key_name` (for example `AuthKey`) instead of the generic provider default `X-API-Key`.
- `wants_body` also considers `rawBody`, so raw-body-only configurations work.

### 9.5 Executor: preserve batch metadata on parameter validation errors

Implemented in `backend/app/engine/executor.py`: per-item parameter resolution and `build_params` now happen inside the retry/error boundary. A validation failure in one batch becomes an `$error` item with `success: false` and the original `item`, so reconciliation can still record its `batch_key`, `run_id`, and SKU counts. Previously the error escaped before the item was attached, producing an empty ledger row.

---

## 10. Validation evidence

The normalize, reconcile, and summary scripts were executed locally through the real Flowsmith Code sandbox (`_exec_javascript`):

- **Normalize across the full catalog:** 187 batches, 9,327 source rows, 8,284 eligible, 1,043 out of stock, 0 rejected, 187 unique batch keys, 0 JS errors.
- **Payload size:** max 229,263 bytes; max 50 products; min 16 eligible in a batch.
- **Warnings:** 98 descriptions truncated at 4,000; 2,753 eligible rows missing RRP; 8,284 affiliate URLs; 8,284 category-unmapped rows; 0 zero-price.
- **Reconcile:** success item → `status: success`, `http_status: 201`, `response_statuses: "201"`; error item → `status: failed`, `http_status: 500`, `error_code: HTTP_500`, batch metadata preserved; skipped item → `status: skipped`, `error_code: no_eligible_products`.
- **Summary:** success rows → `status: success`, `action_required: false`, 84 products sent; mixed rows → `status: partial`, `action_required: true`, failed key preserved.

Production-workflow verification (2026-12-10, local API + worker):

- Live catalog: 9,322 rows parsed, 9,322 emitted, `truncated: false`.
- Normalize: 187 batches, 8,313 eligible products, 0 rejected JS errors.
- HTTP: 187/187 batches returned 201; ledger has 187 `success` rows.
- Step Data: HTTP node total 187 with `has_more`; Loop node total 9,322 with `has_more`.
- Run summary: `success_batches: 187`, `failed_batches: 0`, `products_sent: 8,313`, status `success`.
- Duration: 229 seconds.
- The HTTP Request test suite also verifies 429 `Retry-After`, numeric header coercion, raw-body-only JSON, and credential `AuthKey` naming.

The current 166-request production-shaped run is also verified: 3.1 minutes, all 201, 166 request transactions visible in Step Data, full loop iteration expansion working.

---

## 11. Go-live runbook

### Before the canary

1. Merge PR #173 (`main → staging`) and let Jenkins deploy. Verify the server serves the current frontend asset and `/readyz` uptime.
2. Apply the Data Load truncation patch (Section 9.1) if the catalog is near 10,000 rows. At 9,327 it is already close.
3. Create the `http` credential `Emma's Diary - staging` with the AuthKey as `api_key`.
4. Create `IMPACT_CATALOG_URL` and `SLACK_ALERTS_WEBHOOK` in the workspace environment.
5. Create `dt_sync_batches` and `dt_sync_runs` with the schemas in Section 7.
6. Create the error workflow and set `settings.on_error_workflow_id` on the main workflow.
7. Rotate the old AuthKey and remove it from `My_Workflow_Batched.json` and any shared exports.

### Canary

8. Set `row_limit: 300` on Data Load; activate the workflow; run once.
9. Verify: 6 HTTP requests (or 7 with post-filter batching), all 201, 6 ledger rows, `sync_runs` status `success`, Step Data shows the batch payloads.
10. Check the partner response body and the custom headers in the Step Data request metadata.
11. Confirm the partner accepts the extra `X-Flowsmith-*` headers. If a WAF rejects them, remove all except `X-Flowsmith-Batch` and `X-Flowsmith-Run-Id`, or switch to a single compact header.

### Full run

12. Set `row_limit: 0`; run once.
13. Verify: 187 requests, 8,284 products, all 201, 187 ledger rows, run summary `success`, ~3–4 minutes.
14. Verify Step Data: HTTP node shows 187 request transactions; Loop Over Items expands 9,327 iterations; pagination auto-loads.
15. Activate the schedule. Deactivate the old single-item demo workflow or keep it inactive for demos.

### Server cutover

16. Allowlist the server egress IP with Emma's Diary.
17. Run the canary on the server; expect 201, not 403.
18. Run the full catalog; verify `sync_runs` and the partner's staging data.
19. Only then point the production URL/credential at the production endpoint.

### First-week monitoring

- 401 rate: key/credential issue.
- 403 rate: egress IP or WAF rule changed.
- 429 rate: lower `item_concurrency`.
- `payload_too_large` skips: lower Aggregate `batch_size`.
- `rejected_count` > 0: inspect `rejected_samples` in Step Data; likely schema drift.
- `category_unmapped` near 100%: populate `CATEGORY_MAP` before the catalog is considered production-ready.
- Run duration > 10 minutes: partner latency or retries; check `responseTime`.

---

## 12. Open partner questions (blockers for a fully production-grade listing)

| # | Question | Why it matters |
|---|---|---|
| 1 | What is the exact `EmmasDiaryCategory` / `EmmasDiarySubCategory` taxonomy, and can we map by CSV `Category` / `Category ID`? | 4,970 eligible rows are `Uncategorized`; empty categories may be accepted but will not list correctly |
| 2 | What is the maximum number of products per `pushproducts` request and maximum body size? | 50/229 KB is verified; the guard is 950 KB |
| 3 | Is `pushproducts` idempotent by `ProductMerchantID`? | retries, reruns, and crash recovery depend on it |
| 4 | Does the API ever return per-SKU results or error details? | current response is request-level `[{"status":"201"}]`; reconciliation is coarse |
| 5 | Is `StockStatus` `Y`/`N`, or a textual status? | current code sends `Y`; 201 suggests accepted, but the stored value is unverified |
| 6 | Should `ExternalMerchantURL` be the direct `ebebek.co.uk` URL or the Impact affiliate redirect? | all 8,284 URLs are affiliate redirects |
| 7 | Is `RRP` required? What should we send when `Original Price` is empty (2,753 rows)? | blank RRP is accepted today, but listing quality may suffer |
| 8 | What are the field length limits for Title, Description, Features, and URLs? | 4,000-character description truncation is an assumption |
| 9 | What is the exact `ProductMerchantName` value for the account? | currently `"eBebek"` |
| 10 | What are the rate limits (requests/minute, concurrency) and does 429 return `Retry-After`? | 5 concurrent is verified; no written limit |
| 11 | What is the production endpoint and key rotation process? | staging URL/key must not be promoted blindly |
| 12 | Is there a health/ping endpoint or a safe canary SKU? | a preflight could stop a full run on 401/403 before 187 failures |
| 13 | Is the server egress IP allowlisted, and is it static? | current 403 is IP/WAF-level, not credential-level |
| 14 | Does the partner accept custom `X-Flowsmith-*` headers? | needed for post-response reconciliation |

---

## 13. Appendix: code files

- `docs/blueprints/emmas-diary/normalize_batch.js` — tested normalize/validate/batch-key/payload builder.
- `docs/blueprints/emmas-diary/reconcile_batch.js` — tested success/error/skipped reconciliation.
- `docs/blueprints/emmas-diary/summarize_run.js` — tested run summary and failure message.

These files are the exact source for the Code nodes. Paste them into the node editor; do not retype or reformat. The `{{ $execution.id }}` and `{{ $now }}` placeholders are resolved by the Flowsmith expression engine before the sandbox runs.

---

## 14. Decision log

- **Batch before Code, not after.** The JS runtime is the constraint; 50-row batches are safe and verified.
- **All-row batching (187) over pre-filtering (166).** Full validation and out-of-stock accounting are worth ~30 seconds. The pre-filter remains a documented performance variant.
- **Content-addressed `batch_key`.** Makes reruns update the ledger instead of duplicating it. The key includes all source SKUs, so batches with zero eligible products still get a unique key.
- **Fail at the end, not on the first batch.** `continue_on_error` plus a final `Stop and Error` preserves the batches that succeeded and produces a complete audit trail.
- **Request-level reconciliation only.** The partner response does not expose per-SKU results; pretending otherwise would be false precision. Batch-level status is the honest contract until the partner provides more.
- **No secrets in workflow JSON.** AuthKey → `http` credential; Impact URL → env; Slack webhook → env.
- **Empty categories are not invented.** The category map is the single controlled mapping point; unmapped rows are counted, not guessed.
