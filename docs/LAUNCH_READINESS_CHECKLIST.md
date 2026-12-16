# Launch Readiness Checklist

Use this checklist before promoting a Flowsmith release. Update evidence
links and owner sign-off for each release candidate.

## Engineering Gates

- [ ] Backend lint/type gates pass (`ruff`, `pyright`).
- [ ] Backend targeted and regression pytest suites pass.
- [ ] Frontend lint, typecheck, Vitest, and production build pass, including
      the bundle budget check.
- [ ] Schema parity gate passes (`backend/scripts/check_schema_parity.py`).
- [ ] Documentation gate passes (`scripts/check_docs.py`).
- [ ] Startup checks pass: database connectivity, schema head revision,
      connector registry initialization, Redis connectivity when enabled, and
      worker/consumer startup.
- [ ] Migration and rollback procedure reviewed for the release.

## Security and Data Protection

- [ ] Production secrets configured outside source control; default local
      superadmin credentials are not present in production.
- [ ] `PUBLIC_URL`, `CORS_ORIGINS`, and cookie/session settings match the
      deployment hostname.
- [ ] TLS terminates at the proxy/ingress and security headers are enabled.
- [ ] Metrics/health endpoints are restricted appropriately.
- [ ] Backup and restore drill completed for PostgreSQL and object storage.
- [ ] Access review completed for superadmin, tenant admin, and workspace
      roles.

## Operations and Support

- [ ] Health/readiness probes verified for API and workers.
- [ ] Queue depth, stale-claim recovery, orphan reconciliation, and error
      rate alerts observed in staging.
- [ ] Log retention and telemetry storage growth sized for launch volume.
- [ ] On-call escalation path and incident contact list approved.
- [ ] Customer support mailbox and severity response targets confirmed.
- [ ] Privacy/data-processing review and subprocessor list approved.
- [ ] Capacity sizing assumption recorded and benchmark triggers defined.

## Launch Day

- [ ] Final smoke test: sign in, create a workflow, run it, inspect trace
      and step data, activate a trigger, and verify execution streaming.
- [ ] Confirm background schedulers, trigger pollers, and worker heartbeats.
- [ ] Confirm backups run on schedule and logs are shipping.
- [ ] Record the deployed revision and migration head revision.
- [ ] Rollback owner and communication channel confirmed.
