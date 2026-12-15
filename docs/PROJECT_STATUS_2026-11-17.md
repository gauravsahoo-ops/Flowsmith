# Flowsmith Project Status — 2026-11-17

This snapshot records the platform state for the 2026-11-17 review cycle.
For architecture and operational details see the linked documents below.

## Summary

Flowsmith provides a workflow editor, durable execution runtime, connector
platform, credential management, multi-tenant workspace controls, execution
telemetry, and administrative/operations tooling. Documentation and release
verification gates are maintained in the repository.

## Core Capabilities

- Workflow authoring with branches, loops, expressions, pinned mock data,
  and version history.
- Asynchronous execution through PostgreSQL or Redis queues with workers,
  heartbeats, cancellation, retries, pause/resume, and error workflows.
- Connector registry and SDK with credential-aware execution, response caps,
  throttling, and redaction.
- Execution inspection: trace, steps, transactions, API request telemetry,
  timeline, export, and node output retrieval.
- Monitoring summary, runtime stats, structured logs/metrics, and health
  probes.
- Multi-tenant access control with workspace and organization roles.

## Architecture and Operations References

- [Architecture](ARCHITECTURE.md)
- [Execution engine](EXECUTION_ENGINE.md)
- [Orchestration runtime](ORCHESTRATION_RUNTIME.md)
- [Administrator guide](ADMINISTRATOR_GUIDE.md)
- [Deployment](DEPLOYMENT.md)
- [Security model](SECURITY_MODEL.md)
- [Logs and monitoring operations](LOGS_MONITORING_OPERATIONS.md)
- [Roadmap](ROADMAP.md)

## Verification and Launch Tracking

- [Documentation verification](DOCUMENTATION_VERIFICATION_2026-11-18.md)
- [Launch readiness checklist](LAUNCH_READINESS_CHECKLIST.md)
- [Benchmarks](BENCHMARK.md)

## Remaining Work Before Launch

Final launch gates are environment and process specific: staging proxy and
TLS validation, production secret/backup configuration, alert tuning,
support/privacy approvals, and the final deployment smoke test on the target
environment.
