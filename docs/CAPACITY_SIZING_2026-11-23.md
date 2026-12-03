# Capacity and Sizing Decision - 2026-11-23

**Decision:** launch on a single host with the Redis queue, **two API
processes**, and **five workers**. Minimum host: **4 vCPU / 16 GB RAM**.
Recommended if launch volume approaches the benchmarked 1M runs/day class:
**8 vCPU / 32 GB RAM** and a dedicated PostgreSQL volume.

## Basis

- `docs/BENCHMARK.md` measured **15.5 executions/second** (~1.34M/day) on the
  `manual_trigger -> set_data` workload with two API processes, five workers,
  PostgreSQL 16 + pgvector, and Redis 7.
- Worker failover was exercised by killing one of three workers during a run;
  remaining workers drained the queue.
- The benchmark host was a development workstation, not a production SLA
  measurement. The topology is proven; absolute numbers will vary.
- Final-image spot check on 2026-11-26 (single app process, single worker,
  `e8c75db` image): 100 `manual_trigger -> set_data` runs at concurrency 10
  completed with **0 errors, 10.2 runs/s, p95 2.0s**. A 300-run burst at
  concurrency 20 immediately after it hit the designed per-user budget
  (300 req/min, `429` retry-after 41s), so single-account bursts are
  admission-controlled before they can saturate the queue. A 10-minute paced
  two-account soak then completed **598 runs with 0 failures** (p50 1.16s,
  p95 1.22s). This is a smoke benchmark, not a replacement for the five-worker
  capacity benchmark.

## Launch assumption

The launch plan assumes **up to 100,000 executions/day** (~1.2/s average,
~10x headroom against the measured plateau). This is an engineering assumption,
not a client-confirmed volume. If the client expects sustained volume above
~500,000/day, use the 8 vCPU / 32 GB profile and re-run the benchmark with the
production database and network.

## Minimum topology

| Component | Setting |
|---|---|
| Host | 4 vCPU, 16 GB RAM, SSD-backed volume |
| PostgreSQL | PostgreSQL 16 + pgvector, separate persistent volume |
| Redis | Redis 7, AOF + `noeviction`, authenticated |
| API | 2 Uvicorn processes behind the reverse proxy |
| Workers | 5 `python -m app.queue.worker` processes |
| Queue | `QUEUE_BACKEND=redis`, `QUEUE_EMBEDDED_CONSUMER=false` |
| Outbox relay | Enabled and monitored (`/api/readyz` shows `outbox_relay: ok`) |

## Capacity triggers

Add capacity or investigate when any of these persists for 10 minutes:

- `queue_jobs_queued > 100` (Prometheus alert);
- queued work with zero completed executions (stalled-worker alert);
- execution failure rate above 10%;
- API p95 latency above 2 seconds or DB connection-pool saturation;
- host CPU above 70% sustained, or PostgreSQL disk above 70%.

Scale workers first, then API processes; add PostgreSQL resources/read replicas
only after measuring the next bottleneck. Do not add workers blindly beyond the
benchmark plateau.

## Known limits

- Multi-host API/worker failover is **not proven**; this decision is for a
  single-host launch.
- 50-node/distributed load is not measured.
- Retention, backup RPO/RTO, and disk growth must be reviewed monthly.
