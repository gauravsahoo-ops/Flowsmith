# Flowsmith Core Stability - Verified 2026-11-19

> **HISTORICAL (2026-11-19).** Retained as the targeted-stability record. Full
> backend and E2E results have moved since; see
> [PROJECT_STATUS_2026-11-23.md](PROJECT_STATUS_2026-11-23.md) and the
> [launch checklist](LAUNCH_READINESS_CHECKLIST.md) for current evidence.

Scope: the platform engine (API, queue, worker, execution runtime), not the
connector catalog. Every result below was produced on the local Docker stack
against the real PostgreSQL and Redis services.

## 1. Runtime topology

```text
mat-app       healthy   /api/readyz -> ready
mat-worker    healthy   queue=redis, single consumer during the drill
mat-postgres  healthy
mat-redis     healthy
outbox_relay  ok
```

`/api/readyz` result:

```json
{
  "status": "ready",
  "stage": "READINESS_ENABLED",
  "checks": {
    "postgres": "ok",
    "schema": "ok (e7f8a9b0c1d2)",
    "redis": "ok",
    "outbox_relay": "ok"
  }
}
```

## 2. Concurrent execution burst

Workflow: `manual_trigger -> set_data -> noop`.

```text
queued 20 executions in 1.06s
completed 20/20
statuses: success=20
duration_ms: min 3, max 27, avg 6
cleanup: HTTP 204
```

No lost jobs, no duplicate terminal states, no queue stall.

Post-fix re-verification on the rebuilt image:

```text
burst queued: 10 executions in 0.86s
statuses:     10/10 success
cleanup:      HTTP 204
```

## 3. Crash recovery (hard kill)

The worker was killed mid-execution from the host PID namespace
(`SIGKILL`), which is the same failure shape as an OOM kill or a node crash.

```text
execution running          -> worker SIGKILLed
container restarted        -> 1.2s (RestartCount 3 -> 4)
execution after restart    -> still "running" (orphaned, as expected)
recovery                   -> stale-claim sweep re-queued the job
final status               -> success
duration_ms                -> 122,567 (full re-run, not a partial resume)
time crash -> terminal     -> 191.9s
```

Breakdown: ~60s stale-heartbeat threshold + retry backoff + the 120s job.
No manual intervention was required.

Re-verified on the rebuilt image with a 60s job:

```text
container restart          -> 0.8s
execution after restart    -> still "running"
final status               -> success
duration_ms                -> 60,836 (full re-run)
time crash -> terminal     -> 127.4s
```

## 4. Graceful shutdown (SIGTERM)

A 120s job was running when the worker received `SIGTERM`.

```text
13:30:00  worker: shutdown requested
13:32:03  worker: stopping cleanly   (job completed first)
13:32:04  container restarted
```

In-flight work is drained before exit; nothing was lost.

## 5. Liveness gap found and fixed

Before the fix, `/app/backend/tmp/worker_alive` was written only by the idle
loop. During a long job the main loop is blocked inside `run_job`, so the
marker froze at job start:

```text
first : 13:27:06
second: 13:27:06   (20s later, job still running)
```

The old healthcheck only checked that the file existed, so a hung worker
would have reported healthy forever.

Fix:

- The job heartbeat task now refreshes the marker every heartbeat interval.
- Docker healthchecks require `mtime < 90s`, not mere existence.
- Kubernetes worker readiness/liveness probes use the same freshness check.
- Worker `start_period` raised to 60s to cover production schema checks.

Verified on the rebuilt image by freezing the worker with `SIGSTOP`:

```text
health before        -> healthy
SIGSTOP              -> Docker health: unhealthy after 112.2s
SIGCONT              -> healthy again 15.8s after resume
```

## 6. Redis I/O is now bounded

The Redis queue and the shared client had no socket timeouts. A stalled
connection could freeze the worker loop indefinitely.

```text
socket_timeout         5s
socket_connect_timeout 5s
health_check_interval  30s
```

## 7. Dependency and configuration checks

```text
pip check (app)     -> No broken requirements found
pip check (worker)  -> No broken requirements found
DB pool             -> 10 + 20 overflow, pre-ping, 30 min recycle
statement timeout   -> 30s
lock timeout        -> configured
restart policy      -> unless-stopped (app, worker, postgres, redis)
stop grace period   -> 30s
memory limits       -> app 1G, worker 1G, postgres 1G, redis 768M
log rotation        -> json-file, max-size/max-file set
```

## 8. Regression tests run

```text
tests/test_queue/test_worker.py
tests/test_queue/test_redis_queue.py
                                         21 passed (includes new marker test)
tests/test_performance_and_reliability_audit.py::test_09
                                         1 passed (graceful shutdown)
tests/test_target_connector_certification.py
tests/test_kafka_oracle_mqtt_connectors.py
                                         7 passed
tests/test_api/test_mysql_connector.py
tests/test_api/test_mongodb_connector.py
tests/test_api/test_postgres_connector.py
                                         14 passed
Full Playwright E2E suite                65 passed, 1 flaky
                                         (flaky test passed on retry)
                                         0 failed, 66 tests, 6.0m
```

## 9. Honest limits

- This certifies the core engine paths above, not every connector.
- Connector coverage is **13 Live / 61 Contract / 455 Mock** (529 total).
  The remaining mock-only connectors need contract suites or live accounts.
- Salesforce reads pass live, but writes are blocked by the org's 0/5 MB
  storage; it remains Contract validated.
- The full 3,115-test backend suite was not run locally; targeted suites,
  live drills, and the full 66-test E2E suite were used because the full run
  stalls on local Postgres I/O.
- A hung worker is now detected as unhealthy. Docker Compose does not restart
  unhealthy containers by itself; Kubernetes liveness probes do.
