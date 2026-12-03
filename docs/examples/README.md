# Example workflows

## Simple Salesforce → HubSpot contacts sync

A smaller pair without deals or scoring:

| File | Workflow id | Purpose |
| --- | --- | --- |
| `salesforce_hubspot_upsert_simple.json` | `wf_salesforce_hubspot_simple_child` | Per-contact HubSpot company/contact upsert and association. Import this **first**. |
| `salesforce_to_hubspot_simple.json` | `wf_salesforce_to_hubspot_simple` | Salesforce query, normalisation, one child run per contact, and summary. |

These two files intentionally contain **empty credentials**. Attach your Salesforce
credential to the query node and your HubSpot credential to the child workflow's
HubSpot nodes. Setup notes are in
[`SALESFORCE_TO_HUBSPOT_SIMPLE.md`](SALESFORCE_TO_HUBSPOT_SIMPLE.md).

## Full Salesforce → HubSpot example

| File | Workflow id | Purpose |
| --- | --- | --- |
| `salesforce_hubspot_contact_upsert.json` | `wf_salesforce_hubspot_contact_upsert` | Per-contact HubSpot company/contact/deal upsert and associations. Import this **first**. |
| `salesforce_to_hubspot_contact_sync.json` | `wf_salesforce_to_hubspot_contact_sync` | Batch query, normalisation/scoring, eligibility gate, per-contact child runs, summary, and failure gate. |

The full example files contain credential placeholders:

- `REPLACE_WITH_SALESFORCE_CREDENTIAL_ID`
- `REPLACE_WITH_HUBSPOT_CREDENTIAL_ID`

The full explanation, field mapping, idempotency model, and test command are in
[`docs/SALESFORCE_TO_HUBSPOT_WORKFLOW.md`](../SALESFORCE_TO_HUBSPOT_WORKFLOW.md).

Regenerate both full-example files after editing the builder:

```powershell
.venv\Scripts\python.exe scripts\generate_salesforce_hubspot_example.py
```
