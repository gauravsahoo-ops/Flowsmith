# Live Connector Certification — 2026-11-19

## 2026-11-20 update — five more live connectors

Local-service live tests passed end-to-end through the connector layer:

| Connector | Service | Checks |
|---|---|---|
| **MySQL** | MySQL 8.4 | connect, create, insert, select, update, describe, list, delete, drop |
| **MongoDB** | MongoDB 7 | ping, insert, find, update, aggregate, count, list, delete, drop |
| **Microsoft SQL Server** | SQL Server 2022 | connect, create, insert, select, update, describe, delete, drop |
| **Apache Kafka** | Apache Kafka 3.9 KRaft | produce keyed/unkeyed, consume both, list topics, delete topic |
| **Oracle Database** | Oracle Database Free 23ai | connect, create, insert, select, update, bind insert, table list, delete, drop |

All checks passed. They are recorded as `local_service` live evidence in
`docs/integration-platform/LIVE_CERTIFICATION_EVIDENCE.json`.

A real bug was fixed during MySQL certification: the shared SQL provider
quoted identifiers with double quotes, which MySQL treats as string literals;
it now uses backticks for MySQL/MariaDB.

Updated totals:

```text
Live API validated    13
Contract validated    61
Mock validated       455
Total connectors     529
```

## HubSpot — LIVE API VALIDATED

Evidence collected against the production HubSpot portal (`248020517`) using
the private-app token.

| Check | Result |
|---|---|
| Authentication + contacts read | PASS |
| Object discovery | PASS — 6 objects |
| Property discovery | PASS — 411 contact properties |
| Create company / contact / deal | PASS |
| Update company / contact / deal | PASS |
| Explicit read-back of updated fields | PASS |
| Search (company / contact / deal) | PASS — 1 / 1 / 1 |
| Contact → company association | PASS |
| Deal → company association | PASS |
| Delete + verify `404` | PASS |
| Child workflow live execution | PASS |

Promoted in the certification engine:

```text
docs/integration-platform/LIVE_CERTIFICATION_EVIDENCE.json
  connector: hubspot
  result: LIVE_SUCCESS
  schema_hash: sha256:c432354aa238aa5f
  cleanup: passed / disposable_record_deleted: true
```

`CONNECTORS_STATUS.csv` now shows:

```text
HubSpot | Stable native | Live API validated
```

## Salesforce — reconnected, reads live, writes blocked

The reconnected credential now authenticates successfully:

```text
org:            Freelauncer (orgfarm-a3163db0ee-dev-ed)
authentication: PASS
reads:          PASS (Organization, object counts, Lead query)
DataStorageMB:  Max 5, Remaining 0
```

Record counts:

```text
Lead 0 | Contact 0 | Account 0 | Opportunity 0 | Case 0
Campaign 4 | EmailTemplate 8
```

A disposable Lead create fails with:

```text
STORAGE_LIMIT_EXCEEDED
```

Deleting a Campaign fails with `insufficient access rights`; the remaining
email templates are in use. The 5 MB org storage is fully consumed, so no
write certification is possible in this org.

Salesforce therefore remains:

```text
Salesforce | Stable native | Contract validated
```

This is a deliberate conservative call: live reads pass, but the sync workflow
also writes, and those writes cannot be certified until the org has free
storage (a new Developer/scratch/sandbox org with headroom).

### Run the live check on the server

A server-side script is ready:

```text
scripts/live_salesforce_certify.py
```

It resolves the server's stored Salesforce credential, checks `DataStorageMB`,
and (with `--apply-writes`) creates, updates, reads back, deletes, and verifies
a disposable Lead.

```bash
docker cp scripts/live_salesforce_certify.py mat-app:/tmp/live_sf.py

# read-only first
docker exec mat-app python /tmp/live_sf.py

# full live write certification + evidence
docker exec mat-app python /tmp/live_sf.py --apply-writes \
  --evidence-out /tmp/salesforce_live_evidence.json
```

If the org still reports `DataStorageMB: Remaining 0`, the write step will
stop and report that instead of attempting a create.

## Local-service live validations

These are real protocol endpoints, not vendor SaaS, and required no account:

| Connector | Live checks |
|---|---|
| **PostgreSQL** | create table, insert, query, describe, update, read-back, delete, drop |
| **Redis** | set, get, incr, publish, delete |
| **SQLite** | create table, insert, query, update, read-back, delete, file cleanup |
| **S3 / MinIO** | create bucket, upload, head, list, download, delete, bucket cleanup |
| **RabbitMQ** | declare queue, publish, consume, delete queue |
| **MQTT** | connect, publish retained JSON, consume, clear retained message |
| **MySQL** | create, insert, select, update, describe, list, delete, drop |
| **MongoDB** | ping, insert, find, update, aggregate, count, list, delete, drop |
| **SQL Server** | create, insert, select, update, describe, delete, drop |
| **Apache Kafka** | produce keyed/unkeyed, consume both, list topics, delete topic |
| **Oracle Database** | create, insert, select, update, bind insert, table list, delete, drop |

All checks passed. They are recorded as `local_service` live evidence.

## Updated certification totals

```text
Live API validated    13
Contract validated    61
Mock validated       455
Total connectors     529
```

Salesforce is reconnected and live reads pass, but writes are blocked by the
org's 0/5 MB data storage (`STORAGE_LIMIT_EXCEEDED`), so it remains Contract
validated until an org with free storage is available.
