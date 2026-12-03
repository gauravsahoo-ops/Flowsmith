# Connector Certification — 2026-11-19

## Final counts

| Tier | Count |
|---|---:|
| **Live API validated** | **13** |
| **Contract validated** | **61** |
| **Mock validated** | **455** |
| **Total connectors** | **529** |

Above mock validation: **74 of 529** (14%).

Contract breakdown:

```text
Stable native   39
Beta native     22
```

Live:

```text
Universal HTTP Connector
HubSpot
PostgreSQL
Redis
SQLite
AWS S3 / Object Storage
RabbitMQ
MQTT
MySQL
MongoDB
Microsoft SQL Server
Apache Kafka
Oracle Database
```

## Fixed in the runtime audit

| Connector | Fix |
|---|---|
| **RabbitMQ** | Installed `aio-pika`, started a real RabbitMQ broker, live-tested declare/publish/consume/cleanup |
| **MQTT** | Replaced the hardcoded stub with a real `paho-mqtt` client, live-tested publish/consume against Mosquitto |

## Demotions resolved on 2026-11-20

The three connectors demoted on 2026-11-19 now have real clients and live
evidence from local services:

| Connector | Fix | Live check |
|---|---|---|
| **Apache Kafka** | Replaced the hardcoded stub with a real `aiokafka` producer/consumer/admin client | Apache Kafka 3.9 KRaft: produce keyed/unkeyed, consume both, list topics, delete topic |
| **Oracle Database** | Replaced hardcoded rows with the real `oracledb` thin driver | Oracle Database Free 23ai: create, insert, select, update, bind insert, table list, delete, drop |
| **Microsoft SQL Server** | `pymssql` driver verified against a real server | SQL Server 2022: create, insert, select, update, describe, delete, drop |

The same pass also promoted two existing contract connectors after live
verification:

| Connector | Live check |
|---|---|
| **MySQL** | MySQL 8.4: create, insert, select, update, describe, list, delete, drop |
| **MongoDB** | MongoDB 7: ping, insert, find, update, aggregate, count, list, delete, drop |

A real MySQL identifier-quoting bug was found and fixed during this pass:
the shared SQL provider quoted identifiers with double quotes, which MySQL
treats as string literals. It now uses backticks for MySQL/MariaDB.

## Test evidence

All of these passed:

| Suite group | Tests |
|---|---:|
| Mapped connector contract suites (Airtable … Zendesk) | 115 |
| Dedicated suites (Google, Microsoft, Box, Typeform, SAP, Workday, NetSuite) | 56 |
| Depth rounds 2–10 | 71 |
| Shared suites (MSSQL, SQLite, RabbitMQ, Kafka, Oracle, MQTT) | 21 |
| **Total contract tests** | **263** |

Salesforce dedicated suite: **219 passed**.
HubSpot suite: **41 passed**.
CSV Parser suite: **26 passed** (included above).
Certification consistency tests: **2 passed**.

Local-service live checks also passed for **PostgreSQL, Redis, SQLite, and S3/MinIO**
(no vendor account required).

## Connectors promoted in this pass

- **20 mapped connectors**: Airtable, Brevo, ClickUp, Discord, Dropbox, Freshdesk,
  Mailchimp, Monday.com, MongoDB, MySQL, Notion, PagerDuty, Pipedrive, QuickBooks,
  Redis, ServiceNow, Shopify, Todoist, WhatsApp, Zendesk.
- **12 dedicated connectors**: Gmail, Google Sheets, Google Calendar, Google Docs,
  Google Drive, Microsoft Outlook, Microsoft Teams, Box, Typeform, SAP S/4HANA,
  Workday, Oracle NetSuite ERP.
- **27 depth/shared connectors**: AWS S3, Asana, Trello, Calendly, Zoom, Freshsales,
  Xero, ActiveCampaign, Google BigQuery, Bitbucket, Coda, DocuSign, Intercom,
  Zoho CRM, GitLab, Linear, Supabase, Resend, Pinecone, Twilio, Sentry,
  Microsoft SQL Server, SQLite, RabbitMQ, Apache Kafka, Oracle Database, MQTT.

HubSpot was promoted to **Live API validated** with real portal evidence.

On **2026-11-20**, MySQL, MongoDB, Microsoft SQL Server, Apache Kafka, and
Oracle Database were promoted to **Live API validated** with local-service
evidence (real database/broker processes, no vendor account required).

## What remains

The other **455 connectors** are Mock validated only:

- **311 catalog-only** generic HTTP adapters — no native vendor implementation;
  they need per-vendor contract suites before contract validation.
- **17 generated beta** connectors — no vendor-specific contract suite yet.
- **127 native** connectors without a contract suite — need dedicated tests for
  auth, request shapes, pagination, and error mapping.

Live certification for the rest requires real vendor credentials. Salesforce is
reconnected: live reads pass, but writes are blocked by the org's 0/5 MB data
storage (`STORAGE_LIMIT_EXCEEDED`); it remains Contract validated.

## Regenerate

```powershell
.venv\Scripts\python.exe scripts\generate_connector_manifest.py
.venv\Scripts\python.exe scripts\generate_connectors_status_csv.py
$env:PYTHONPATH='backend'
.venv\Scripts\python.exe -m app.integrations.catalog.certification_v2
```

The authoritative status file is `CONNECTORS_STATUS.csv`.
