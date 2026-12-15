# API Reference

The Flowsmith HTTP API is served by the FastAPI application in
`backend/app/main.py`. Interactive OpenAPI documentation is available at
`/docs` and `/openapi.json` when `API_DOCS_ENABLED` is enabled; the committed
machine-readable contract is [openapi.json](openapi.json).

## Conventions

- Base path: `/api` for application endpoints; WebSocket streaming lives
  under `/api/ws`.
- Authentication: `Authorization: Bearer <jwt>` using tokens issued by
  `/api/auth/login` (or OAuth/SSO flows enabled by configuration).
- Response envelope: most JSON endpoints return
  `{"data": ..., "meta": ...}` where `meta` carries pagination or context.
- Pagination: `page` (1-based) and `pageSize` query parameters; list
  responses include total counts in `meta`.
- Errors: non-2xx responses include `detail` (string or structured object
  with `code`/`message`). Validation failures use HTTP 422.
- Tenancy: list/detail endpoints scope results to workflows accessible to the
  caller (owner, shared, tenant admin, or superadmin scope).

## Key Resource Groups

- **Auth and identity** — login, registration, refresh/session, MFA, OAuth,
  SAML/SCIM, password reset, WebAuthn.
- **Workflows** — CRUD, versions, activation, sharing, tests, import/export,
  and run triggers (`POST /api/workflows/{id}/run`).
- **Executions** — list/detail, status polling, trace, steps, timeline,
  transaction views, API requests, retries, cancel/resume, items, exports,
  per-node full output, and step data.
- **Monitoring** — `/api/monitoring/summary`, `/stats`, `/metrics`, and the
  dead-letter queue.
- **Connectors and nodes** — node catalog (full and `compact=true`), per-node
  parameter schemas, connector discovery/certification, invocation, and
  credential tests.
- **Credentials** — encrypted credential CRUD, sharing, workspace ownership,
  end-user connection templates, and vault configuration.
- **Platform administration** — organizations, tenants, workspaces,
  environments, audit logs, connector packs, source control, secret vaults,
  trigger subscriptions, and approvals.

See [API_GUIDE.md](API_GUIDE.md) for usage examples, and
[LOGS_MONITORING_API.md](LOGS_MONITORING_API.md) for the monitoring and
telemetry endpoint details.
