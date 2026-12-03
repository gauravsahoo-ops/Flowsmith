# Salesforce → HubSpot contact sync workflow

This example is a realistic, idempotent CRM sync built from two Flowsmith
workflows:

| File | Role |
| --- | --- |
| `docs/examples/salesforce_to_hubspot_contact_sync.json` | Batch parent: query Salesforce, normalise and score contacts, skip incomplete records, run the child once per eligible contact, summarise. |
| `docs/examples/salesforce_hubspot_contact_upsert.json` | Per-contact child: dedupe/upsert the HubSpot company, dedupe/upsert the contact, associate them, and create/update a deal for high-value accounts. |

Import the **child first**, then the parent. The parent references the child by
the stable workflow id `wf_salesforce_hubspot_contact_upsert`.

---

## Why two workflows?

The engine resolves node parameters in the workflow that owns the node. Keeping
the per-contact logic in a database sub-workflow means its expressions
(`{{ $node.start.json... }}`, `{{ $json.id }}`) are evaluated with that contact's
run context, not the parent's batch context. It also makes the sync modular:
the child can be tested or reused independently.

---

## Graph

### Parent — `Salesforce to HubSpot Contact Sync`

```
Manual Trigger
  → Fetch Salesforce Contacts (SOQL)
  → Normalize and Score (Python Code)
  → One Item Per Contact (Split)
  → Eligible for Sync? (IF)
      true  → Sync Contact to HubSpot (Sub-workflow, onceForEach, awaited)
      false → Record Skipped Contact (Set Data)
  → Collect Sync Results (Merge)
  → Batch Metadata (Set Data)
  → Aggregate Results (Aggregate)
  → Summarize Sync (Python Code)
  → Any Failures? (IF)
      true  → Stop on Sync Failures (Stop and Error)
      false → Sync Complete (NoOp)
```

The sub-workflow node has `continue_on_error: true`, so one bad contact does not
hide the rest of the batch. The final summary still records the failure, and the
failure branch stops the run with a clear error after the summary is written.

### Child — `HubSpot Contact Upsert (Salesforce Contact)`

```
Contact Input
  → Find Company by Domain (HubSpot search)
  → Company Exists? (IF)
      true  → Update Company
      false → Create Company
  → Company Upserted (Merge)
  → Carry Company Context (Set Data)
  → Find Contact by Email (HubSpot search)
  → Contact Exists? (IF)
      true  → Update Contact
      false → Create Contact
  → Contact Upserted (Merge)
  → Carry Contact Context (Set Data)
  → Associate Contact to Company (type 1 = primary company)
  → Carry Association Context (Set Data)
  → High-Value Account? (IF)
      true  → Find Deal by Name → Deal Exists?
                  true  → Update Deal
                  false → Create Deal
              → Associate Deal to Company (type 5 = primary company)
      false → No Deal Required
  → Collect Deal Path (Merge)
  → Contact Sync Result (Set Data)
```

---

## What is normalised

### Company identity

- `Account.Website` is lower-cased and stripped of protocol, `www.`, path,
  query, fragment, port, and trailing dots.
  - `https://www.acme.com/about?ref=sf` → `acme.com`
- A contact without an email or a usable company domain is marked ineligible
  instead of creating a malformed HubSpot company. The skip reason is
  `missing_email`, `missing_company_domain`, or both.

### Industry

Common Salesforce industries are mapped to HubSpot's industry enum values:

| Salesforce | HubSpot |
| --- | --- |
| Technology / Software | `COMPUTER_SOFTWARE` |
| Information Technology | `INFORMATION_TECHNOLOGY_AND_SERVICES` |
| Financial Services / Finance / Banking | `FINANCIAL_SERVICES` |
| Healthcare / Health Care | `HOSPITAL_HEALTH_CARE` |
| Retail / E-commerce | `RETAIL` |
| Education | `EDUCATION_MANAGEMENT` |
| Marketing / Advertising | `MARKETING_AND_ADVERTISING` |
| Telecommunications | `TELECOMMUNICATIONS` |
| Internet | `INTERNET` |
| Construction | `CONSTRUCTION` |
| Real Estate | `REAL_ESTATE` |
| Nonprofit | `NON_PROFIT_ORGANIZATION_MANAGEMENT` |
| Government / Public Sector | `GOVERNMENT_ADMINISTRATION` |
| Legal | `LEGAL_SERVICES` |
| Accounting | `ACCOUNTING` |
| Staffing / Recruiting | `STAFFING_AND_RECRUITING` |
| Transportation / Logistics | `TRANSPORTATION_TRUCKING_RAILROAD` / `LOGISTICS_AND_SUPPLY_CHAIN` |
| Food / Beverage | `FOOD_BEVERAGES` |
| Consumer Goods | `CONSUMER_GOODS` |
| Entertainment | `ENTERTAINMENT` |
| Utilities | `UTILITIES` |
| Semiconductors | `SEMICONDUCTORS` |
| Research | `RESEARCH` |
| Design | `DESIGN` |

Unmapped industries are omitted rather than sending a value HubSpot may reject.
If your portal has a restricted or custom industry option set, verify the
mapping with the HubSpot **Get Object Properties** operation before a live run.

### Country

`USA`, `US`, `U.S.`, `United States of America` → `United States`; `UK`,
`Great Britain` → `United Kingdom`; other known names are title-cased as-is.

### Lead score and tier

The score is capped at 100:

| Signal | Points |
| --- | --- |
| Email present | +10 |
| Title present | +10 |
| Phone present | +5 |
| Annual revenue ≥ $1M / ≥ $250K / > 0 | +30 / +20 / +10 |
| Employees ≥ 500 / ≥ 50 | +20 / +10 |
| Target industry | +15 |
| Target country | +10 |
| Salesforce account type is `Customer` | +20 |
| Lead source is Web / Partner / Referral | +10 |

- Tier A: score ≥ 75
- Tier B: score ≥ 45
- Tier C: below 45
- High value: score ≥ 75 **or** annual revenue ≥ $1M

### HubSpot properties written

**Company** (standard properties only):

- `name`, `domain`, `industry`, `city`, `country`
- `annualrevenue`, `numberofemployees`
- `lifecyclestage`
- `description` includes the Salesforce account id, owner, score, and tier

**Contact** (standard properties only):

- `email`, `firstname`, `lastname`, `jobtitle`, `phone`, `company`, `city`
- `lifecyclestage`
- `hs_lead_status`

Lifecycle stage:

- Salesforce account type `Customer` → `customer`
- Score ≥ 80 → `salesqualifiedlead`
- Score ≥ 50 → `marketingqualifiedlead`
- Otherwise → `lead`

Lead status: `OPEN` (score ≥ 75), `IN_PROGRESS` (≥ 45), otherwise `NEW`.

**Deal** (only for high-value contacts):

- `dealname`: `Flowsmith Sync | <account> | <salesforce contact id>`
- `amount`: annual revenue
- `dealstage`: `appointmentscheduled`
- `pipeline`: `default`
- `dealtype`: `newbusiness`
- `description`: contact, score, and account context

The deterministic deal name is the deal dedupe key, so reruns update the same
deal instead of creating another one.

---

## Dedupe and idempotency

| Object | Dedupe key | Rerun behaviour |
| --- | --- | --- |
| Company | `domain` (normalised) | Search first; update when found, create only when missing. |
| Contact | `email` (lower-cased) | Search first; update when found, create only when missing. |
| Deal | exact `dealname` | Search first; update when found, create only when missing. |
| Contact ↔ company | HubSpot association PUT | Idempotent; re-running keeps one association. |
| Deal ↔ company | HubSpot association PUT | Idempotent; re-running keeps one association. |

The local test runs the same batch twice and asserts the second run creates **zero**
companies, contacts, and deals.

### Live search-indexing caveat

HubSpot's CRM search endpoint is eventually consistent. In a live test against
a disposable developer test account:

- A **second run after 60 seconds** found the existing records and updated the
  same company, contact, and deal IDs.
- A **back-to-back second run** could not see the newly created company/deal in
  search yet and created duplicates. The contact (email search) was already
  visible and updated correctly.

For production, space scheduled syncs far enough apart for search to index
(e.g., 15+ minutes), or add a durable Salesforce-id → HubSpot-id mapping table
and update by HubSpot id instead of searching every run. A unique-property
upsert is another option if the portal has unique custom properties.

---

## Error handling

1. A child failure becomes a `$error` item on the parent's sub-workflow node
   (`continue_on_error: true`), so the workflow still reaches the summary
   instead of failing at the child's node.
2. The summary counts successful, skipped, and failed contacts. Because the
   sub-workflow runs with `onceForEach`, a failure stops that child batch at the
   failed item; already-completed child runs remain persisted as child execution
   checkpoints, while the parent summary records the failed outcome.
3. If `summary.failed > 0`, the `Any Failures?` branch calls **Stop and Error**
   with a message that points at the execution trace. The execution status is
   `failed` and the summary is still available in the run results.
4. HubSpot search, update, and association nodes have
   `retry_max_attempts: 2` with a one-second backoff for transient errors.
   Creates do **not** retry, because HubSpot 429/5xx errors are marked
   retryable and a retried create can duplicate a record. Non-retryable 4xx
   responses fail fast.

---

## Credentials

Create two Flowsmith credentials:

1. **Salesforce** — username/password or OAuth refresh token, with read access
   to `Contact`, `Account`, and the fields used by the SOQL query.
2. **HubSpot** — a private-app token (preferred for local testing) or the
   “Connect HubSpot” OAuth flow.

The HubSpot private app needs CRM read/write scopes for companies, contacts,
and deals. The example only uses standard objects and properties, so no custom
schema setup is required.

Replace the placeholders in both JSON files before importing:

- `REPLACE_WITH_SALESFORCE_CREDENTIAL_ID`
- `REPLACE_WITH_HUBSPOT_CREDENTIAL_ID`

The local test does this replacement automatically with the credential ids
created by the test.

### Importing into a local Flowsmith instance

1. Create the Salesforce and HubSpot credentials in Flowsmith and copy their
   credential ids.
2. Replace the placeholders in both JSON files.
3. Import `salesforce_hubspot_contact_upsert.json` **first**, then
   `salesforce_to_hubspot_contact_sync.json`, through the workflow import/editor
   UI or `POST /api/workflows` with an authenticated request.
4. Run the parent workflow manually. The child runs once per eligible contact.

### Live vendor certification

Live write certification against the production portal is still pending a
CRM-write-scoped private-app token. A full create/update/associate/delete run
was validated in a disposable HubSpot developer test account (see below); the
connected production portal token was read-only.

For HubSpot, copy `backend/.env.hubspot-live-acceptance.example` to
`backend/.env.hubspot-live-acceptance`, fill in a write-scoped private-app
token, then run:

```powershell
cd backend
..\.venv\Scripts\pytest.exe -m live tests/test_live_vendor_smoke.py -q
```

The mock-backed workflow test does **not** claim vendor certification.

### Production app installed (2026-11-17)

A project-based static-auth app was deployed and installed in the production
portal:

- Project: `flowsmith-prod-app`
- App: `Flowsmith Production Sync`
- App id: `62309400`
- Portal: `248020517`
- Auth: static/private
- Scopes: contacts/companies/deals read + write, plus standard-object
  schema read, `crm.schemas.custom.read`, and `oauth` (build 5)

HubSpot masks static access tokens in API responses. To finish setup, open the
project page and copy the app's static access token from the Auth tab:

<https://app.hubspot.com/developer-projects/248020517/project/flowsmith-prod-app>

Paste it into `backend/.env.hubspot-live-acceptance`:

```env
HUBSPOT_ACCEPTANCE_PRIVATE_TOKEN=pat-...
```

Then the token can be validated and stored as a Flowsmith credential; the
workflow can use that credential for production writes.

### Production binding

- Credential: **HubSpot Production Sync (static app)** —
  `cred_ad80b2f9850c`
- Parent workflow `wf_salesforce_to_hubspot_contact_sync` is bound to the
  Salesforce credential `cred_47ccbf20866a` and version 4. Its trigger is an
  hourly schedule (moved from the child, where it broke the contact hand-off).
- Child workflow `wf_salesforce_hubspot_contact_upsert` is bound to
  `cred_ad80b2f9850c` and version 8. Its trigger is a manual contact input used
  by the parent sub-workflow.
- Production parent smoke execution: `exec_9468edcc9f88` — status `success`,
  fetched `0` contacts (the connected Salesforce org currently has no contacts
  with both `Email` and `AccountId`).
- Production child write test: created company/contact/deal, associated both,
  reran after 60 seconds with the **same IDs** and `updated` actions, then
  deleted all three records (`204`).
- Production child API execution: `exec_3e510e57732e` — status `success`,
  company/contact/deal created, both associations succeeded, records deleted.


### Live schema validation

On 2026-11-17 the workflow was checked against a real HubSpot portal schema:

- `companies`: all written properties exist (`name`, `domain`, `industry`,
  `country`, `city`, `annualrevenue`, `numberofemployees`, `lifecyclestage`,
  `description`).
- `contacts`: all written properties exist. `department` is **not** a standard
  contact property in that portal and was removed from the workflow.
- `deals`: all written properties exist (`dealname`, `amount`, `dealstage`,
  `pipeline`, `dealtype`, `description`).
- Industry enum corrections from the live schema:
  - `NON_PROFIT_ORGANIZATION_MANAGEMENT`
  - `TRANSPORTATION_TRUCKING_RAILROAD`
  - `LOGISTICS_AND_SUPPLY_CHAIN`

A live write test requires CRM **write** scopes. A read-only private-app or CLI
token will fail at company creation with `403` even though reads succeed.

### Live certification status (2026-11-17)

| Area | Status | Evidence |
| --- | --- | --- |
| HubSpot auth + CRM reads | **PASS** | Live contacts read and schema reads |
| HubSpot workflow CRUD | **PASS** | Production company/contact/deal create, update on rerun, associations, delete (`204`) |
| HubSpot vendor smoke | **PASS** | Contacts read PASS; object discovery PASS with `crm.schemas.custom.read`; custom-object read SKIPPED because no custom object API name was configured |
| Salesforce auth + query | **PASS** | Live OAuth, SOQL query, read-back |
| Salesforce workflow CRUD | **BLOCKED** | Two connected Developer Edition orgs both report `DataStorageMB` `0/5`; Lead create fails with `STORAGE_LIMIT_EXCEEDED`. The second org has 0 CRM records and only non-deletable default Campaigns/EmailTemplates. No test Lead was created |
| Salesforce vendor harness | **BLOCKED** | The local acceptance harness uses SQLite, whose job queue does not support `FOR UPDATE SKIP LOCKED` |

To complete full certification:

- Add `crm.schemas.read` to the HubSpot app, redeploy/reinstall, and update the static token.
- Free data storage / empty the Salesforce Recycle Bin, then rerun Salesforce write certification.
- The Salesforce acceptance harness needs a Postgres-backed queue or a SQLite-compatible claim query.

---

## Running the local mocked test

```powershell
cd backend
..\.venv\Scripts\pytest.exe tests/test_api/test_salesforce_hubspot_sync_workflow.py -q
```

The test routes Salesforce and HubSpot HTTP through a stateful fake:

- Salesforce token + SOQL query return four contacts
  (existing/high-value, new/high-value, new/low-value, and one missing a
  company domain).
- HubSpot search/create/update/association calls mutate the fake CRM.
- The first run asserts the full mapping, branching, deal creation, and
  association payloads.
- The second run asserts idempotency (updates, no duplicate creates).
- A failure case forces a company-create 400 and asserts the summary plus the
  `STOP_AND_ERROR` execution result.

---

## Customising for a real portal

- **Pipeline/stage**: `default` + `appointmentscheduled` are HubSpot defaults.
  Replace them with your portal's pipeline and stage internal values.
- **Association type ids**: the child uses `1` (contact → primary company) and
  `5` (deal → primary company). If your portal uses custom labels, query
  `GET /crm/v4/associations/{from}/{to}/labels` and update the ids.
- **SOQL limit**: the example queries the 200 most recently modified contacts.
  Add filters (for example `LastModifiedDate > ...`) or raise the limit for a
  production sync.
- **Property allow-list**: the example avoids custom properties so it works in
  a fresh portal. Add custom property keys only after creating them in HubSpot.
- **Alerting**: replace `Stop and Error` or add a Slack/email node if you prefer
  a non-failing run with an alert.
