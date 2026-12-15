# Flowsmith Administrator Guide

This guide covers day-to-day operation of a Flowsmith deployment. For
installation details see [DEPLOYMENT.md](DEPLOYMENT.md) and
[DEPLOYMENT_REQUIREMENTS.md](DEPLOYMENT_REQUIREMENTS.md); for security posture
see [SECURITY_MODEL.md](SECURITY_MODEL.md).

## Runtime Components

- **API** — FastAPI application (`backend/app/main.py`), serving REST,
  WebSocket streaming, and optionally the built frontend.
- **Worker** — embedded consumer or standalone `python -m app.queue.worker`
  processes that claim queued execution jobs.
- **PostgreSQL** — system of record for workflows, executions, steps,
  telemetry, credentials, and durable queue state.
- **Redis** — optional queue backend, rate limiting, and live event fan-out.
- **Object store** — local filesystem or configured backend for spilled
  large node outputs.

## Configuration and Secrets

Settings are loaded from environment variables (see `backend/app/config.py`).
Production deployments must provide `DATABASE_URL`, a strong application
secret, and `PUBLIC_URL`/`CORS_ORIGINS`; peers such as Redis are configured
with `REDIS_URL` and `QUEUE_BACKEND=redis`.

Use `/api/health`, `/api/readyz`, and `/api/metrics` for probes and scraping.
Restrict metrics access with `METRICS_TOKEN` when exposed outside the trusted
network.

## Schema and Migrations

Alembic migrations live in `backend/alembic/versions`. Startups verify the
database is at the expected head revision; apply migrations before rolling
workers. The schema parity gate compares `alembic upgrade head` against ORM
metadata:

```bash
.venv/Scripts/python.exe backend/scripts/check_schema_parity.py
```

## Monitoring and Incident Response

Operational logs and telemetry live in execution records, execution steps,
API request telemetry, and execution events. See
[LOGS_MONITORING_OPERATIONS.md](LOGS_MONITORING_OPERATIONS.md),
[LOGS_MONITORING_ARCHITECTURE.md](LOGS_MONITORING_ARCHITECTURE.md), and
[LOGS_MONITORING_SECURITY.md](LOGS_MONITORING_SECURITY.md).

Health checks should cover:

1. API readiness (`/api/readyz`) and database connectivity.
2. Worker liveness and queue depth (stale-claim recovery and orphan sweeps).
3. Disk headroom for PostgreSQL, Redis, object storage, and logs.
4. Background schedulers: polling triggers, stream triggers, outbox relay
   (when enabled), and provider webhook maintenance.

## Backup and Recovery

Back up PostgreSQL with logical dumps or continuous archiving, and back up
the object store together with the database so spilled node outputs stay
paired with execution rows. Restore drills should verify:

- migrations apply cleanly to the restored database;
- queued/running executions are reconciled or cancelled safely;
- credentials decrypt with the restored application secret/key material.

## Credentials and Tenant Controls

Credentials are encrypted at rest; only non-secret metadata is exposed in the
API. Workspace-owned credentials, shares, and end-user connection templates
are managed through the credential endpoints. Tenant administrators manage
workspace membership and sharing; superadmins manage installation-wide
resources.

## Troubleshooting Checklist

- **502/timeouts at the proxy** — verify API workers, database latency, and
  request body/proxy limits.
- **Executions stuck in queued** — check Redis/DB queue connectivity, worker
  heartbeats, and orphan reconciliation logs.
- **Schema drift warnings** — run `alembic upgrade head` and confirm the
  expected head revision in `backend/app/db.py`.
- **Large execution payloads** — inspect object store availability and
  retention; results that exceed DB checkpoint caps spill to object storage.
