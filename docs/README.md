# Flowsmith Documentation Hub

Flowsmith is a multi-tenant workflow automation platform with a FastAPI
backend, React/Vite editor, PostgreSQL system of record, Redis-backed queue,
and pluggable connector runtime.

## Start Here

- [User manual](../USER_MANUAL.md) — end-user and builder guide.
- [Architecture](ARCHITECTURE.md) — backend/frontend boundaries and data flow.
- [Execution engine](EXECUTION_ENGINE.md) — graph scheduling, node contracts,
  retries, branches, and loops.
- [Orchestration runtime](ORCHESTRATION_RUNTIME.md) — run coordinator, workers,
  event streaming, checkpoints, pause/resume.
- [API guide](API_GUIDE.md) and [API reference](API_REFERENCE.md) — REST
  conventions, authentication, and the generated contract in
  [openapi.json](openapi.json).
- [Administrator guide](ADMINISTRATOR_GUIDE.md) — deployment, observability,
  backups, and operational controls.
- [Deployment](DEPLOYMENT.md) and
  [deployment requirements](DEPLOYMENT_REQUIREMENTS.md).
- [Security model](SECURITY_MODEL.md) and [security guide](SECURITY_GUIDE.md).
- [Logs and monitoring operations](LOGS_MONITORING_OPERATIONS.md).
- [Connector platform](CONNECTOR_PLATFORM.md) and
  [connector packs](CONNECTOR_PACKS.md).
- [Benchmarks](BENCHMARK.md) and [roadmap](ROADMAP.md).

## Project Tracking

- [Project status snapshot (2026-11-17)](PROJECT_STATUS_2026-11-17.md)
- [Documentation verification (2026-11-18)](DOCUMENTATION_VERIFICATION_2026-11-18.md)
- [Launch readiness checklist](LAUNCH_READINESS_CHECKLIST.md)
- [Demo plan (2026-11-17)](DEMO_PLAN_2026-11-17.md)
- [Client reply (2026-11-17)](CLIENT_REPLY_2026-11-17.md)

## Architecture Decision Records

The ADR index is the numbered files under [`adr/`](adr/), starting with
[ADR-001 modular monolith](adr/ADR-001-modular-monolith.md) and
[ADR-002 PostgreSQL system of record](adr/ADR-002-postgres-system-of-record.md).

## Verification

Run the documentation gate from the repository root:

```bash
.venv/Scripts/python.exe scripts/check_docs.py
```
