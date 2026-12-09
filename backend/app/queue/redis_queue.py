"""Redis-backed job queue (Phase 15, spec 13/34/58).

Design mirrors the DB backend so workers are interchangeable:

- ``queue:jobs``            — FIFO list of pending job ids
  (LPUSH enqueue, LMOVE claim)
- ``queue:jobs:scheduled``  — zset of jobs waiting out a retry backoff
  (score = ready epoch; claim() promotes due entries back onto the FIFO)
- ``queue:jobs:processing`` — ids currently being worked on
  (crash-safe: a worker that dies mid-run leaves its job here, and the
  stale sweep re-queues it or terminally fails it after the configured
  max attempts)
- ``queue:meta:{job_id}``   — hash: status, payload, attempts, claimed_by,
  claimed_at, heartbeat_at, error. Terminal jobs carry a TTL
  (QUEUE_REDIS_JOB_META_TTL_S): the executions table stays authoritative,
  so Redis bookkeeping is evictable.
- ``queue:execs``           — set of already-queued execution ids
  (idempotency guard for retried deliveries); entries are removed when
  their job reaches a terminal state

Claiming publishes the list move and lease metadata in a single Redis
transaction. Recovery rechecks the lease before requeueing abandoned jobs.

Requires ``REDIS_URL`` and the optional ``redis`` package
(requirements.txt). The DB backend remains the zero-infra default.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from typing import Any, TypeVar, cast

from app.config import get_settings
from app.queue import QueueBackend, QueueJob, register_queue
from app.security.jwt import get_worker_id

_T = TypeVar("_T")

logger = logging.getLogger("queue.redis")

QUEUE_KEY = "queue:jobs"
PROCESSING_KEY = "queue:jobs:processing"
META_PREFIX = "queue:meta:"
EXECS_KEY = "queue:execs"
SCHEDULED_KEY = "queue:jobs:scheduled"  # zset of job_id -> ready epoch (retry backoff)

_CLAIMED = "claimed"
_QUEUED = "queued"
_DONE = "done"
_FAILED = "failed"


def _now() -> str:
    return str(time.time())


def _meta_key(job_id: str) -> str:
    return f"{META_PREFIX}{job_id}"


@register_queue
class RedisJobQueue(QueueBackend):
    name = "redis"

    def __init__(self) -> None:
        settings = get_settings()
        if not settings.redis_url:
            raise ValueError("RedisJobQueue requires REDIS_URL (set queue_backend=redis + REDIS_URL).")
        try:
            import redis
        except ImportError as exc:  # pragma: no cover - guarded by requirements
            raise RuntimeError(
                "The redis package is required for the redis queue backend: "
                "pip install redis"
            ) from exc
        kwargs: dict[str, Any] = {"decode_responses": True}
        if settings.redis_password:
            kwargs["password"] = settings.redis_password
        kwargs.update({
            "socket_timeout": settings.redis_socket_timeout_s,
            "socket_connect_timeout": settings.redis_connect_timeout_s,
            "health_check_interval": 30,
        })
        self._conn = redis.Redis.from_url(settings.redis_url, **kwargs)
        self.verify_eviction_policy()

    def verify_eviction_policy(self) -> dict[str, Any]:
        """Verify Redis eviction policy and persistence configuration.

        An eviction policy of allkeys-lru/lfu/random or volatile-* will silently
        evict critical queue keys (queue:jobs, queue:jobs:processing, queue:meta)
        under memory pressure. The recommended policy for durable job queues is 'noeviction'.
        """
        result: dict[str, Any] = {"policy": "unknown", "safe": True, "appendonly": "unknown"}
        try:
            cfg = self._conn.config_get("maxmemory-policy")
            policy = cfg.get("maxmemory-policy") if isinstance(cfg, dict) else None
            if policy:
                result["policy"] = str(policy)
                if str(policy).startswith("allkeys-") or str(policy).startswith("volatile-"):
                    result["safe"] = False
                    logger.warning(
                        "DANGEROUS REDIS CONFIGURATION: Redis maxmemory-policy is '%s'. "
                        "Under memory pressure, Redis may silently evict queued job keys "
                        "(queue:jobs, queue:jobs:processing, queue:meta). "
                        "Configure maxmemory-policy to 'noeviction' to prevent silent data loss.",
                        policy,
                    )
            aof_cfg = self._conn.config_get("appendonly")
            if isinstance(aof_cfg, dict) and "appendonly" in aof_cfg:
                result["appendonly"] = aof_cfg["appendonly"]
        except Exception as exc:
            # CONFIG GET may be disabled or restricted in hosted environments
            logger.debug("Could not verify Redis maxmemory-policy: %s", exc)
        return result

    def enqueue(self, job_id: str, execution_id: str, payload: dict[str, Any]) -> bool:
        return self._enqueue_side(job_id, execution_id, payload, front=False)

    def enqueue_priority(self, job_id: str, execution_id: str, payload: dict[str, Any]) -> bool:
        return self._enqueue_side(job_id, execution_id, payload, front=True)

    def _enqueue_side(
        self, job_id: str, execution_id: str, payload: dict[str, Any], *, front: bool = False
    ) -> bool:
        from app.telemetry.tracer import inject_trace_context
        payload_to_store = dict(payload)
        inject_trace_context(payload_to_store)
        meta = {
            "status": _QUEUED,
            "execution_id": execution_id,
            "payload": json.dumps(payload_to_store),
            "attempts": "0",
            "claimed_by": "",
            "claimed_at": "",
            "heartbeat_at": "",
            "error": "",
        }
        def enqueue_if_new(pipe: Any) -> bool:
            if pipe.sismember(EXECS_KEY, execution_id):
                return False
            pipe.multi()
            pipe.sadd(EXECS_KEY, execution_id)
            pipe.hset(_meta_key(job_id), mapping=meta)
            pipe.hset(f"{META_PREFIX}exec_to_job", execution_id, job_id)
            if front:
                pipe.rpush(QUEUE_KEY, job_id)
            else:
                pipe.lpush(QUEUE_KEY, job_id)
            return True

        try:
            return bool(self._run_transaction(enqueue_if_new, EXECS_KEY))
        except Exception:
            # EXEC may have succeeded before its reply was lost. Removing the
            # guard here would allow a retry to publish a duplicate delivery.
            logger.exception("queue.redis: enqueue was not confirmed for %s", execution_id)
            return False

    def cancel_queued(self, execution_id: str) -> bool:
        mapping = f"{META_PREFIX}exec_to_job"

        def remove_if_queued(pipe: Any) -> bool:
            job_id = pipe.hget(mapping, execution_id)
            if not job_id:
                return False
            key = _meta_key(job_id)
            pipe.watch(key)
            if pipe.hget(key, "status") != _QUEUED:
                return False
            pipe.multi()
            pipe.lrem(QUEUE_KEY, 0, job_id)
            pipe.zrem(SCHEDULED_KEY, job_id)
            pipe.hset(key, mapping={
                "status": _FAILED,
                "finished_at": _now(),
                "error": json.dumps({"code": "CANCELLED_IN_QUEUE", "message": "Execution cancelled before starting."}),
            })
            pipe.expire(key, max(int(get_settings().redis_job_meta_ttl_s), 1))
            pipe.srem(EXECS_KEY, execution_id)
            pipe.hdel(mapping, execution_id)
            return True

        try:
            return bool(self._run_transaction(remove_if_queued, mapping))
        except Exception:
            logger.debug("queue.redis: cancel_queued failed for %s", execution_id, exc_info=True)
            return False

    def _run_transaction(
        self,
        func: Callable[[Any], _T],
        *watches: str,
    ) -> _T:
        """Run a Redis WATCH/MULTI/EXEC callback returning its computed value."""
        # redis-py's type stub omits the value_from_callable=True return overload.
        return cast(
            _T,
            self._conn.transaction(cast(Any, func), *watches, value_from_callable=True),
        )

    def requeue(self, execution_id: str, payload: dict[str, Any]) -> bool:
        """Reset the existing job's payload and publish exactly one pending delivery."""
        mapping = f"{META_PREFIX}exec_to_job"
        encoded = json.dumps(payload)

        def reset_existing(pipe: Any) -> bool:
            job_id = pipe.hget(mapping, execution_id)
            if not job_id:
                return False
            key = _meta_key(job_id)
            pipe.watch(key)
            if pipe.hget(key, "execution_id") != execution_id:
                return False
            pipe.multi()
            pipe.hset(key, mapping={
                "status": _QUEUED, "payload": encoded, "claimed_by": "", "claimed_at": "",
                "heartbeat_at": "", "error": "", "finished_at": "", "next_retry_at": "",
            })
            pipe.lrem(PROCESSING_KEY, 0, job_id)
            pipe.zrem(SCHEDULED_KEY, job_id)
            pipe.lrem(QUEUE_KEY, 0, job_id)
            pipe.lpush(QUEUE_KEY, job_id)
            return True

        return bool(self._run_transaction(reset_existing, mapping))

    def _record_exec_job(self, execution_id: str, job_id: str) -> None:
        self._conn.hset(f"{META_PREFIX}exec_to_job", execution_id, job_id)

    def _promote_due_scheduled(self) -> None:
        """Move scheduled (backoff-delayed) jobs whose retry time has
        passed back onto the FIFO queue."""
        from redis.exceptions import WatchError

        now = time.time()
        if not self._conn.zcount(SCHEDULED_KEY, "-inf", now):
            return
        with self._conn.pipeline() as pipe:
            pipe.watch(SCHEDULED_KEY)
            # Redis returns retries in due-time order. Bound each promotion
            # so a long outage cannot produce an unbounded transaction.
            due = cast(list[str], pipe.zrangebyscore(SCHEDULED_KEY, "-inf", now, start=0, num=500))
            if not due:
                return
            pipe.multi()
            pipe.zrem(SCHEDULED_KEY, *due)
            pipe.lpush(QUEUE_KEY, *due)
            try:
                pipe.execute()
            except WatchError:
                # Another worker changed the schedule. The next poll picks
                # up any due entries that remain.
                return

    def claim(self) -> QueueJob | None:
        self._promote_due_scheduled()
        discarded = object()

        def claim_oldest(pipe: Any) -> QueueJob | object | None:
            job_id = pipe.lindex(QUEUE_KEY, -1)
            if job_id is None:
                return None
            key = _meta_key(job_id)
            pipe.watch(key, PROCESSING_KEY)
            meta = pipe.hgetall(key)
            already_processing = not meta and pipe.lpos(PROCESSING_KEY, job_id) is not None
            pipe.multi()
            if (meta and meta.get("status") != _QUEUED) or already_processing:
                # Discard a dangling or duplicate ready entry without disturbing
                # an already running job. Its execution record stays authoritative.
                pipe.rpop(QUEUE_KEY)
                return discarded
            now = _now()
            worker = get_worker_id()
            attempts = int(meta.get("attempts", "0") or 0) + 1
            pipe.lmove(QUEUE_KEY, PROCESSING_KEY, "RIGHT", "LEFT")
            pipe.hset(key, mapping={
                "status": _CLAIMED, "claimed_by": worker, "claimed_at": now,
                "heartbeat_at": now, "attempts": str(attempts),
            })
            payload: dict[str, Any] = {}
            if "payload" in meta:
                try:
                    payload = json.loads(meta["payload"])
                except json.JSONDecodeError:
                    logger.exception("queue: job %s has an unreadable payload", job_id)
            return QueueJob(
                id=job_id, execution_id=meta.get("execution_id", ""), payload=payload,
                status=_CLAIMED, attempts=attempts, claimed_by=worker, claimed_at=now,
            )

        while True:
            result = self._run_transaction(claim_oldest, QUEUE_KEY)
            if result is not discarded:
                return cast(QueueJob | None, result)

    def complete(self, job_id: str, status: str = _DONE, error: dict | None = None) -> None:
        self._update_owned_claim(job_id, status=status, error=error)

    def heartbeat(self, job_id: str) -> None:
        self._update_owned_claim(job_id)

    def _update_owned_claim(self, job_id: str, *, status: str | None = None, error: dict | None = None) -> None:
        key = _meta_key(job_id)
        worker = get_worker_id()

        def write(pipe):
            current_status, owner, execution_id = pipe.hmget(key, "status", "claimed_by", "execution_id")
            if current_status != _CLAIMED or owner != worker:
                return
            pipe.multi()
            if status is None:
                pipe.hset(key, "heartbeat_at", _now())
                return
            pipe.lrem(PROCESSING_KEY, 0, job_id)
            pipe.zrem(SCHEDULED_KEY, job_id)
            pipe.hset(key, mapping={
                "status": status, "finished_at": _now(),
                "error": json.dumps(error) if error else "",
            })
            if status in (_DONE, _FAILED):
                pipe.expire(key, max(int(get_settings().redis_job_meta_ttl_s), 1))
                if execution_id:
                    pipe.srem(EXECS_KEY, execution_id)
                    pipe.hdel(f"{META_PREFIX}exec_to_job", execution_id)

        # Redis retries the read and the ownership check if recovery or a
        # new owner changes this job before the transaction commits.
        self._conn.transaction(write, key)

    def recover_stale(self, stale_after_s: float) -> int:
        from redis.exceptions import WatchError

        from app.maintenance import mark_execution_failed
        from app.queue import retry_delay_s

        settings = get_settings()
        recovered = 0
        for raw in self._conn.lrange(PROCESSING_KEY, 0, -1):
            job_id = str(raw)
            key = _meta_key(job_id)
            with self._conn.pipeline() as pipe:
                pipe.watch(key)
                meta = cast(dict[str, str], pipe.hgetall(key))
                if meta.get("status") != _CLAIMED:
                    # Older workers could crash after LMOVE and before setting
                    # the claim. Recover only if that item is still processing.
                    if meta.get("status") != _QUEUED or pipe.lpos(PROCESSING_KEY, job_id) is None:
                        continue
                now = time.time()
                heartbeat = meta.get("heartbeat_at")
                if heartbeat and 0 <= now - float(heartbeat) <= stale_after_s:
                    continue
                attempts = int(meta.get("attempts", "0") or 0)
                execution_id = meta.get("execution_id", "")
                error = None
                pipe.multi()
                pipe.lrem(PROCESSING_KEY, 0, job_id)
                if attempts >= settings.queue_max_attempts:
                    error = {
                        "code": "MAX_ATTEMPTS_EXCEEDED",
                        "message": f"Job exceeded {settings.queue_max_attempts} claim attempts "
                                   "without completing (worker crashes or stalled execution).",
                    }
                    pipe.zrem(SCHEDULED_KEY, job_id)
                    pipe.hset(key, mapping={"status": _FAILED, "finished_at": _now(), "error": json.dumps(error)})
                    pipe.expire(key, max(int(settings.redis_job_meta_ttl_s), 1))
                    if execution_id:
                        pipe.srem(EXECS_KEY, execution_id)
                        pipe.hdel(f"{META_PREFIX}exec_to_job", execution_id)
                else:
                    delay = retry_delay_s(attempts)
                    ready = now + delay if delay > 0 else None
                    if ready is None:
                        pipe.lpush(QUEUE_KEY, job_id)
                    else:
                        pipe.zadd(SCHEDULED_KEY, {job_id: ready})
                    pipe.hset(key, mapping={
                        "status": _QUEUED, "claimed_by": "", "claimed_at": "", "heartbeat_at": "",
                        "next_retry_at": str(ready) if ready is not None else "",
                    })
                try:
                    pipe.execute()
                except WatchError:
                    # A heartbeat, another recovery, or completion won the race.
                    continue
            if error is None:
                recovered += 1
            elif execution_id:
                mark_execution_failed(execution_id, error)
                logger.warning("queue.redis: job %s terminally failed after %d attempts", job_id, attempts)
        return recovered
