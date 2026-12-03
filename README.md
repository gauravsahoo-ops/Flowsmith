# Flowsmith

Source-available iPaaS (Integration Platform as a Service) - design, run, and monitor automation workflows on a visual canvas, with 309 native connectors, 212 native aliases, 0 OpenAPI-generated connectors, 1 internal catalog-only fixture, 5 deprecated compatibility entries (527 registered names and 1,847 declared operations), an embedded AI agent runtime, and a hardened execution engine.

**Stack**: FastAPI · PostgreSQL (pgvector) · Redis · React (Vite) · Docker

> **Release status:** application version **1.6.0**, with post-1.6.0
> orchestration, MCP sandbox, durable approval, and HubSpot discovery work in
> the current tree. This is not yet a production certification. See the
> [current project status](docs/PROJECT_STATUS_2026-11-17.md) and
> [launch checklist](docs/LAUNCH_READINESS_CHECKLIST.md) before making release
> claims.

## Features

- **Visual workflow canvas** — drag-and-drop nodes, branching, sub-workflows, versioned history.
- **Connectors** - 309 native, 212 native aliases, 0 OpenAPI-generated, 1 internal catalog-only fixture, and 5 deprecated compatibility entries. No product connector requires an explicit `endpoint_url`; see [Connector Status](docs/CONNECTOR_STATUS.md). Admins can install [connector packs](docs/CONNECTOR_PACKS.md) that bundle an OpenAPI connector with starter templates; remote manifests and registry indexes support Ed25519 signatures, pack dependencies are enforced, changes propagate across API/worker processes, and packs can be upgraded or uninstalled.
- **Triggers** - webhooks, GitHub/Stripe/Shopify/Slack/Typeform signed inbound presets, automatic provider registration for GitHub/GitLab/Stripe/Shopify/Typeform, generic HTTP polling, schedules (cron), forms, chat, Salesforce, SFTP, error workflows, manual runs, environment promotion (dev → staging → production).
- **Templates** - 330 built-in, importable workflows: 322 connector-backed templates (92 starter + 30 curated multi-step scenarios + 200 schema-derived starters) plus 8 generic platform templates, across CRM, support, DevOps, data, storage, AI, and communication.
- **AI agent runtime** — multi-provider LLM gateway (OpenAI, Anthropic, Gemini, Ollama, …), ReAct tool-loop, MCP support, multi-tier memory, RAG over pgvector.
- **Execution engine** — step traces, retries, streaming over WebSocket, durable event log, secret redaction in traces.
- **Platform** — SAML 2.0, OIDC and LDAP authentication, TOTP MFA with recovery codes, WebAuthn/passkeys, and organization MFA policy, SCIM 2.0 user and group provisioning, RBAC + shares, environments, encrypted credentials, audit log, rate limiting, backup/restore.

## Quick start (Docker)

```bash
cp .env.example .env       # then edit secrets — see below
docker compose up -d --build
```

- App: http://localhost:8000 (API + built frontend)
- **Required in `.env`**: `GRAFANA_USER` and `GRAFANA_PASSWORD` (compose refuses default
  admin/admin credentials — the example file ships placeholders you must change).
- For local/production secrets set `JWT_SECRET` and `CREDENTIALS_ENCRYPTION_KEY` in `backend/.env`
  (production boot fails without them; see `docs/DEPLOYMENT.md`).
- Optional profiles: `--profile monitoring` (Prometheus + Grafana on loopback),
  `--profile s3` (MinIO).

Windows one-click: double-click `start.bat` (stop with `stop.bat`).

## Kubernetes (Helm)

A production-oriented chart is in `deploy/helm/flowsmith`. It includes the
API/UI, external workers, a migration hook, optional pgvector PostgreSQL and
Redis, ingress, HPA, and a PodDisruptionBudget.

```bash
helm upgrade --install flowsmith deploy/helm/flowsmith \
  --namespace flowsmith --create-namespace \
  --set secrets.jwtSecret="$(openssl rand -hex 32)" \
  --set secrets.credentialsEncryptionKey="$(python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')" \
  --set postgresql.password="$(openssl rand -hex 24)" \
  --set redis.password="$(openssl rand -hex 24)" \
  --set config.publicUrl="https://flowsmith.example.com"
```

For production, use a private values file or an existing Kubernetes Secret
(`secrets.create=false`, `secrets.existingSecret`) instead of command-line
secrets. See `deploy/helm/flowsmith/README.md` for external PostgreSQL/Redis,
scaling, and upgrade guidance.

## Local development

Backend (Python 3.12+, from `backend/`):

```bash
pip install -r requirements.txt
alembic upgrade head        # create/update schema
python -m app.serve         # API on :8000
```

Frontend (Node 20+, from `frontend/`):

```bash
npm install
npm run dev                 # Vite dev server on :5173 (proxies /api to :8000)
```

## Testing & quality

| Check | Command |
| :--- | :--- |
| Backend tests | `cd backend && pytest -q -m "not timing"` |
| Backend lint | `cd backend && ruff check app` |
| Backend types | `cd backend && pyright` |
| Schema parity (migrations == models) | `cd backend && python scripts/check_schema_parity.py` |
| Connector status (native/generated/catalog-only) | `cd backend && python scripts/connector_status.py` |
| Frontend unit tests | `cd frontend && npx vitest run` |
| Frontend lint | `cd frontend && npm run lint` (oxlint) |
| E2E tests | `cd frontend && npx playwright test` |

CI (`.github/workflows/ci.yml`) runs all of the above. It requires these repository
secrets: `CI_JWT_SECRET` and `CI_CREDENTIALS_ENCRYPTION_KEY`.

> Run backend tests against a dedicated test database. The suite truncates
> tables during setup; pointing it at the development database will terminate
> live app/worker connections and produce false test errors.

## Project structure

```
backend/            FastAPI app (app/api, app/engine, app/nodes, app/ai, …)
  alembic/          DB migrations
  scripts/          schema parity check, maintenance utilities
  tests/            pytest suites
frontend/           React app (src/components, src/stores, src/api, …)
deploy/             Helm chart, Prometheus + Grafana provisioning
docs/               Architecture, API, security, deployment guides
docker-compose.yml  app + worker + postgres + redis (+ optional profiles)
Jenkinsfile         staging rsync deploy
.github/workflows/  CI (lint, tests, parity, e2e, docker)
```

## Documentation

Start at the [Documentation Hub](docs/README.md). It identifies the current,
generated, and historical documents and gives role-based reading paths.

- [Project status](docs/PROJECT_STATUS_2026-11-17.md) · [Documentation verification](docs/DOCUMENTATION_VERIFICATION_2026-11-18.md) · [Launch checklist](docs/LAUNCH_READINESS_CHECKLIST.md) · [Demo plan](docs/DEMO_PLAN_2026-11-17.md)
- [User manual](USER_MANUAL.md) · [Administrator guide](docs/ADMINISTRATOR_GUIDE.md) · [Changelog](CHANGELOG.md)
- [Architecture](docs/ARCHITECTURE.md) · [Orchestration runtime](docs/ORCHESTRATION_RUNTIME.md) · [API guide](docs/API_GUIDE.md) · [Generated API reference](docs/API_REFERENCE.md) · [Execution engine](docs/EXECUTION_ENGINE.md)
- [Deployment](docs/DEPLOYMENT.md) · [Database](docs/DATABASE_GUIDE.md) · [Security model](docs/SECURITY_MODEL.md) · [SAML](docs/SAML.md) · [SCIM](docs/SCIM.md), [MFA](docs/MFA.md), [WebAuthn](docs/WEBAUTHN.md), [LDAP](docs/LDAP.md), [Triggers](docs/TRIGGERS.md) · [Templates](docs/TEMPLATES.md) · [Connector Packs](docs/CONNECTOR_PACKS.md) · [Benchmark](docs/BENCHMARK.md)
- [Product audit (historical)](docs/archive/PRODUCT_AUDIT.md) · [Historical audits](docs/audit/)

## License

Business Source License 1.1 — see [LICENSE](LICENSE).
