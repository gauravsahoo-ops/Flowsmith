# Billing & Usage Removal — 2026-11-20

The billing and usage system was removed from the product. The existing
`subscriptions` table and its data were intentionally kept dormant so the
feature can be restored later without a data migration.

## Removed

### Backend

- `backend/app/billing/` — Stripe client, plans, subscriptions, usage,
  quota enforcement, webhook application.
- `backend/app/api/billing.py` — `/api/billing/*` routes.
- `backend/app/models/subscription.py` — model registration (the table
  itself remains in PostgreSQL).
- Quota gates from:
  - manual/node/workflow runs and retries
  - webhooks, forms, chat triggers
  - scheduler and polling triggers
  - MCP `trigger_workflow`
  - workflow API runs
  - workflow/test creation
  - AI-agent workflow execution
- `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, and `BILLING_ENFORCEMENT`
  from `Settings`, production validation, and both compose files.

### Frontend

- Settings → **Billing & Usage** section, plan cards, checkout handler,
  usage/quota state.
- `api.js` billing methods.
- Billing empty-state icon.
- Billing API tests.

### Tests / docs

- `backend/tests/test_api/test_billing.py` deleted.
- Billing assertions removed from MCP, audit-regression, security, and
  deployment-hardening suites.
- API reference and OpenAPI regenerated without `/api/billing/*`.
- Historical docs updated where they described billing as active.

## Preserved

- The `subscriptions` table and all existing rows in PostgreSQL.
- The Stripe **connector** (integration), Stripe node, and Stripe webhook
  trigger — only the platform's own billing system was removed.
- `backend/scripts/check_schema_parity.py` explicitly treats
  `subscriptions` as a dormant table, so schema parity stays green.

## Verification

```text
GET /api/billing/plans                  -> 404
Workflow create / run / cleanup         -> 201 / 202 / success / 204
Affected backend suites                 64 passed
Frontend tests                          73 passed
Frontend build + lint                   PASS
Schema parity                           OK (57 tables; subscriptions dormant)
App + worker + Postgres + Redis         healthy
/api/readyz                             ready
```

## Restoring later

Restore the deleted files from git history, re-add the router/model/config
fields, and rebuild. The `subscriptions` table is already present with its
data, so no backfill is required.
