"""Queue workers (Phase 15, spec 13/34/58).

Two consumption modes share one loop body:

- **Embedded consumer** — started lazily inside the API process when
  ``queue_embedded_consumer`` is true (dev default). Events stream over
  the in-process bus, so the WebSocket works exactly as before.
- **External worker** — ``python -m app.queue.worker``: a stateless
  process that claims jobs from the shared queue, executes them and
  persists events durably (``execution_events`` table). Run as many
  replicas as you like (spec 58); the claim is atomic so each job runs
  exactly once (recovered after crashes via the stale heartbeat).

Both publish the same ``QueueWorker.consume_once`` body; the only
difference is the event sink and where the loop lives.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
import sys
import threading
import time
from typing import Any

from app.config import get_settings
from app.execution_runtime import run_job
from app.models.job import DONE, FAILED
from app.queue import QueueBackend, QueueJob, get_queue
from app.security.jwt import get_worker_id

logger = logging.getLogger("queue.worker")

_consumer_started = False
_consumer_task: Any = None


def _alive_marker_path() -> Any:
    """Path to the worker liveness marker shared with the container probe."""
    import os
    import pathlib

    return pathlib.Path(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tmp")
    ) / "worker_alive"


def _touch_alive_marker() -> None:
    """Refresh the liveness marker if the standalone worker created it.

    The standalone worker writes the marker at startup. During long-running
    jobs the main loop is blocked inside ``run_job``, so the job heartbeat
    task refreshes the marker as well; otherwise a healthy worker executing a
    long job would look stale to the healthcheck. Embedded consumers and unit
    tests never create the file, so this is a no-op for them.
    """
    import os

    path = _alive_marker_path()
    try:
        if path.exists():
            path.write_text(str(os.getpid()))
    except Exception:
        pass


_IMMEDIATE_FLUSH_EVENTS = frozenset({
    "execution.started",
    "execution.completed",
    "execution.failed",
    "execution.cancelled",
    "execution.waiting_auth",
    "node.waiting_approval",
    "node.failed",
})


class _DbEventSink:
    """Durable event sink that reuses one session for an execution.

    Opening a fresh session/connection for every streamed event dominated
    the external-worker hot path. The sink initializes the sequence once,
    reuses the session, schedules a short async flush timer when an event
    is buffered (so slow steps like Wait/HTTP don't strand prior completed
    steps in memory), and closes the session after ``run_job``.
    """

    def __init__(self, execution_id: str) -> None:
        from app.db import get_session
        from app.models import ExecutionEvent

        self.execution_id = execution_id
        self._execution_event = ExecutionEvent
        self.db = get_session()
        self._lock = threading.RLock()
        self._pending: list[Any] = []
        self._last_flush = time.monotonic()
        self._flush_interval_s = 0.05
        self._batch_size = 50
        self._closed = False
        self._flush_handle: Any = None
        try:
            self._loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
            self._loop_thread_id: int | None = threading.get_ident()
        except RuntimeError:
            self._loop = None
            self._loop_thread_id = None
        try:
            last = (
                self.db.query(ExecutionEvent)
                .where(ExecutionEvent.execution_id == execution_id)
                .order_by(ExecutionEvent.seq.desc())
                .first()
            )
            self.seq = last.seq if last is not None else 0
        except Exception:
            logger.exception("failed to initialize event sink for %s", execution_id)
            self.seq = 0

    def _cancel_timer_unlocked(self) -> None:
        handle = self._flush_handle
        if handle is not None:
            self._flush_handle = None
            try:
                handle.cancel()
            except Exception:
                pass

    def _on_timer(self) -> None:
        with self._lock:
            self._flush_handle = None
            if self._closed or not self._pending:
                return
            self._flush()

    def _arm_timer(self) -> None:
        with self._lock:
            if (
                self._closed
                or not self._pending
                or self._flush_handle is not None
                or self._loop is None
                or self._loop.is_closed()
            ):
                return
            try:
                self._flush_handle = self._loop.call_later(self._flush_interval_s, self._on_timer)
            except RuntimeError:
                pass

    def _flush(self) -> None:
        with self._lock:
            self._cancel_timer_unlocked()
            if not self._pending:
                self._last_flush = time.monotonic()
                return
            try:
                self.db.add_all(self._pending)
                self.db.commit()
                self._pending.clear()
            except Exception:
                self.db.rollback()
                self._pending.clear()
                logger.exception("failed to persist batched events for %s", self.execution_id)
            finally:
                self._last_flush = time.monotonic()

    def __call__(self, event: dict[str, Any]) -> None:
        with self._lock:
            if self._closed:
                return
            self.seq += 1
            event_name = event.get("event", "")
            self._pending.append(self._execution_event(
                execution_id=self.execution_id,
                seq=self.seq,
                event=event_name,
                node_id=event.get("node_id"),
                status=event.get("status"),
                error=event.get("error"),
                payload=event.get("step"),
            ))
            loop = self._loop
            is_immediate = event_name in _IMMEDIATE_FLUSH_EVENTS or loop is None
            if (
                is_immediate
                or len(self._pending) >= self._batch_size
                or time.monotonic() - self._last_flush >= self._flush_interval_s
            ):
                self._flush()
            elif loop is not None and self._flush_handle is None and not loop.is_closed():
                if self._loop_thread_id == threading.get_ident():
                    self._arm_timer()
                else:
                    try:
                        loop.call_soon_threadsafe(self._arm_timer)
                    except RuntimeError:
                        self._flush()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._flush()
            self.db.close()


def _event_sink_to_db(execution_id: str) -> _DbEventSink:
    """Persist events durably (external workers, spec 37)."""
    return _DbEventSink(execution_id)


class QueueWorker:
    """A single worker loop: claim -> execute -> complete, with a
    heartbeat task while a job runs and a stale-claim sweep when idle."""

    def __init__(
        self,
        *,
        queue: QueueBackend | None = None,
        event_sink: Any = None,
        poll_interval_s: float | None = None,
        heartbeat_s: float | None = None,
        stale_seconds: float | None = None,
        sweep_s: float | None = None,
        orphan_sweep_s: float | None = None,
        concurrency: int | None = None,
    ) -> None:
        settings = get_settings()
        self.queue = queue or get_queue()
        self.event_sink = event_sink
        self.poll_interval_s = poll_interval_s if poll_interval_s is not None else settings.worker_poll_interval_s
        self.heartbeat_s = heartbeat_s if heartbeat_s is not None else settings.worker_heartbeat_s
        self.stale_seconds = stale_seconds if stale_seconds is not None else settings.worker_stale_seconds
        self.sweep_s = sweep_s if sweep_s is not None else settings.worker_stale_sweep_s
        self.orphan_sweep_s = (
            orphan_sweep_s if orphan_sweep_s is not None else settings.orphan_sweep_interval_s
        )
        self.concurrency = max(1, int(concurrency if concurrency is not None else 1))
        self._stop = asyncio.Event()
        self._last_sweep = 0.0
        self._last_orphan_sweep = 0.0
        self._last_subscription_sweep = 0.0

    def stop(self) -> None:
        self._stop.set()

    async def recover_stale_once(self, stale_seconds: float | None = None) -> int:
        """One stale-claim recovery sweep; returns the number re-queued."""
        return self.queue.recover_stale(
            stale_seconds if stale_seconds is not None else self.stale_seconds
        )

    def _run_sweeps_if_due(self) -> None:
        if time.monotonic() - self._last_sweep >= self.sweep_s:
            self._last_sweep = time.monotonic()
            try:
                self.queue.recover_stale(self.stale_seconds)
            except Exception:
                logger.exception("stale recovery sweep failed")
        # Orphan reconciliation (audit phase 11): executions whose
        # authoritative row says queued but whose transport job is gone
        # (Redis flush / data loss). Runs only while idle; enqueue
        # idempotency keeps concurrent sweeps safe.
        if time.monotonic() - self._last_orphan_sweep >= self.orphan_sweep_s:
            self._last_orphan_sweep = time.monotonic()
            try:
                from app.config import get_settings as _gs
                from app.maintenance import recover_orphaned_executions

                recovered = recover_orphaned_executions(
                    _gs().execution_queued_grace_s
                )
                if recovered:
                    logger.info("orphan sweep re-enqueued %d execution(s)", recovered)
            except Exception:
                logger.exception("orphan reconciliation sweep failed")

    def _claim_job(self, *, allow_sweeps: bool = True) -> QueueJob | None:
        try:
            job = self.queue.claim()
        except Exception:
            logger.exception("queue claim failed")
            return None
        if job is None and allow_sweeps:
            self._run_sweeps_if_due()
        return job

    async def _run_claimed_job(self, job: QueueJob) -> None:
        job_type = job.payload.get("_job_type") if isinstance(job.payload, dict) else None
        if job_type == "connector_upgrade":
            await self._run_connector_upgrade_job(job)
            return
        sink = self.event_sink
        if sink is None:
            sink = _event_sink_to_db(job.execution_id)

        heartbeat = asyncio.create_task(self._heartbeat(job.id))
        try:
            status = await run_job(job, sink)
        except asyncio.CancelledError:
            self.queue.complete(job.id, FAILED, {"code": "WORKER_STOPPED", "message": "Worker stopped."})
            raise
        except Exception as exc:
            logger.exception("job %s crashed in the worker", job.id)
            self.queue.complete(job.id, FAILED, {"code": "WORKER_ERROR", "message": str(exc)})
            return
        finally:
            heartbeat.cancel()
            close_sink = getattr(sink, "close", None)
            if callable(close_sink):
                close_sink()

        # A waiting_approval execution's job is done: the row stays open
        # until resume/cancel (spec 25.3: executions are authoritative).
        done_statuses = ("success", "cancelled", "timeout", "waiting_approval", "waiting_auth")
        known_statuses = done_statuses + ("failed",)
        if status not in known_statuses:
            # run_job could not advance the execution row (e.g. the job was
            # claimed by a worker pointed at a different database). Surface it
            # instead of silently completing the transport job.
            logger.warning(
                "job %s returned unexpected status %r for execution %s; "
                "the execution row may not have been updated",
                job.id,
                status,
                job.execution_id,
            )
        self.queue.complete(job.id, DONE if status in done_statuses else FAILED)

    async def _run_connector_upgrade_job(self, job: QueueJob) -> None:
        """Dispatch a durable connector upgrade request job."""
        upgrade_id = str((job.payload or {}).get("upgrade_id") or "")
        heartbeat = asyncio.create_task(self._heartbeat(job.id))
        try:
            if not upgrade_id:
                self.queue.complete(
                    job.id, FAILED,
                    {"code": "INVALID_UPGRADE_JOB", "message": "Missing upgrade_id payload."},
                )
                return
            from app.services.connector_upgrades import run_upgrade_request

            status = await run_upgrade_request(upgrade_id)
            # A normal return means the request state machine handled the
            # outcome (including recorded failures and scheduled retries).
            self.queue.complete(job.id, DONE)
            logger.info("connector upgrade job %s finished with status=%s", upgrade_id, status)
        except asyncio.CancelledError:
            self.queue.complete(
                job.id, FAILED, {"code": "WORKER_STOPPED", "message": "Worker stopped."}
            )
            raise
        except Exception as exc:
            logger.exception("connector upgrade job %s crashed in the worker", upgrade_id)
            self.queue.complete(
                job.id, FAILED, {"code": "WORKER_ERROR", "message": str(exc)[:500]}
            )
        finally:
            heartbeat.cancel()

    async def consume_once(self) -> bool:
        """Claim and run one job (or recover stale claims when idle).
        Returns True when a job was processed."""
        job = self._claim_job(allow_sweeps=True)
        if job is None:
            return False
        await self._run_claimed_job(job)
        return True

    async def _heartbeat(self, job_id: str) -> None:
        # Shutdown stops new claims. The active job retains its lease until
        # consume_once finishes it and cancels this task.
        while True:
            _touch_alive_marker()
            try:
                self.queue.heartbeat(job_id)
            except Exception:
                logger.exception("heartbeat failed for %s", job_id)
            await asyncio.sleep(self.heartbeat_s)

    async def run_forever(self, *, mark_alive: bool = True) -> None:
        """Main loop for a standalone (or concurrent embedded) worker."""
        import os

        hb = _alive_marker_path()
        if mark_alive:
            hb.parent.mkdir(parents=True, exist_ok=True)
            try:
                hb.write_text(str(os.getpid()))
            except Exception:
                pass
        last_hb_write = time.monotonic()
        active: set[asyncio.Task[None]] = set()
        try:
            while not self._stop.is_set():
                now = time.monotonic()
                if mark_alive and now - last_hb_write >= 15.0:
                    hb.write_text(str(os.getpid()))
                    last_hb_write = now
                if now - self._last_subscription_sweep >= 300.0:
                    self._last_subscription_sweep = now
                    try:
                        from app.db import get_session
                        from app.services.trigger_subscriptions import renew_due_subscriptions

                        with get_session() as sdb:
                            renewed = await renew_due_subscriptions(sdb)
                        if renewed:
                            logger.info("renewed %d trigger subscriptions", renewed)
                    except Exception:
                        logger.exception("trigger subscription renewal sweep failed")

                if self.concurrency <= 1:
                    had_job = False
                    try:
                        had_job = await self.consume_once()
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.exception("worker iteration failed")
                    if not had_job and not self._stop.is_set():
                        try:
                            await asyncio.wait_for(self._stop.wait(), timeout=self.poll_interval_s)
                        except asyncio.TimeoutError:
                            pass
                    continue

                claimed_any = False
                while len(active) < self.concurrency and not self._stop.is_set():
                    job = self._claim_job(allow_sweeps=not active)
                    if job is None:
                        break
                    claimed_any = True
                    task = asyncio.create_task(self._run_claimed_job(job))
                    active.add(task)
                    task.add_done_callback(active.discard)
                    await asyncio.sleep(0)

                if self._stop.is_set():
                    break
                if active:
                    stop_task = asyncio.create_task(self._stop.wait())
                    wait_set: set[asyncio.Task[Any]] = set(active) | {stop_task}
                    timeout = self.poll_interval_s if (len(active) < self.concurrency and not claimed_any) else None
                    done, _ = await asyncio.wait(wait_set, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
                    if not stop_task.done():
                        stop_task.cancel()
                        with contextlib.suppress(asyncio.CancelledError):
                            await stop_task
                    for t in done:
                        if t is not stop_task and not t.cancelled():
                            exc = t.exception()
                            if exc is not None:
                                logger.exception("worker task failed", exc_info=exc)
                else:
                    try:
                        await asyncio.wait_for(self._stop.wait(), timeout=self.poll_interval_s)
                    except asyncio.TimeoutError:
                        pass
            if active:
                await asyncio.gather(*active, return_exceptions=True)
        except asyncio.CancelledError:
            for t in list(active):
                t.cancel()
            if active:
                await asyncio.gather(*active, return_exceptions=True)
            raise
        finally:
            if mark_alive:
                hb.unlink(missing_ok=True)
            logger.info("worker: stopping cleanly")


async def consume_until_idle(worker: Any) -> int:
    """Drain immediately-available jobs before the consumer sleeps.

    Returns the number of jobs processed. ``QueueWorker.consume_once``
    returns False only when the queue is idle, so a busy queue no longer
    pays one poll interval between consecutive jobs.
    """
    processed = 0
    while True:
        had_job = await worker.consume_once()
        if not had_job:
            return processed
        processed += 1


def ensure_embedded_consumer() -> None:
    """Start the API-process consumer once (spec 13 v1: the API process
    is also a worker unless queue_embedded_consumer is disabled)."""
    global _consumer_started, _consumer_task
    if not get_settings().queue_embedded_consumer:
        return

    from app.runner import runner

    if _consumer_started and _consumer_task is not None and not _consumer_task.done():
        if runner.loop is not None and runner.loop.is_running():
            return
    _consumer_started = True

    from app.eventbus import bus

    settings = get_settings()
    worker = QueueWorker(
        event_sink=lambda ev: bus.publish(ev.get("execution_id", ""), ev),
        concurrency=settings.worker_concurrency,
    )

    async def _loop() -> None:
        global _consumer_started
        try:
            await worker.run_forever(mark_alive=False)
        finally:
            _consumer_started = False

    def _schedule_consumer() -> None:
        global _consumer_task
        _consumer_task = asyncio.ensure_future(_loop())

    runner.on_loop(_schedule_consumer)


def stop_embedded_consumer() -> None:
    """Cancel the embedded consumer (app shutdown / test isolation).

    Once stopped, the next `ensure_embedded_consumer()` call restarts it.
    """
    global _consumer_started, _consumer_task
    task = _consumer_task
    _consumer_task = None
    _consumer_started = False
    if task is None:
        return
    from app.runner import runner

    loop = runner.loop
    if loop is not None:
        loop.call_soon_threadsafe(task.cancel)


def main() -> None:
    """Entry point: python -m app.queue.worker"""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # External workers must enforce the same production config gates as
    # the API process (JWT secret, encryption key, DB, CORS).
    from app.config import validate_production_settings

    validate_production_settings()
    # Connector-only node types must resolve in external workers too.
    from app.connectors import register_builtin_connectors

    register_builtin_connectors()

    # Preload the optional semantic embedding model so RAG nodes do not pay a
    # ~50s first-run cost. Non-fatal when the AI extra is absent.
    try:
        from app.rag import preload_embedding_model

        preload_embedding_model()
    except Exception:
        logging.getLogger("worker").exception("RAG embedding preload failed")

    # In production and staging, ensure schema migrations have reached expected head
    # before claiming jobs from the queue to avoid races against in-flight DDL.
    from app.config import get_settings
    settings = get_settings()
    if settings.app_env in ("production", "staging"):
        from app.db import (
            get_engine,
            verify_schema_state,
            _run_alembic_upgrade,
            _migrate_missing_columns,
            _migrate_missing_indexes,
        )
        eng = get_engine()
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            try:
                state = verify_schema_state(eng)
                if state.get("ok"):
                    logger.info("worker: database schema verified at head revision %s", state.get("current_revision"))
                    _migrate_missing_columns()
                    _migrate_missing_indexes()
                    break
                logger.info(
                    "worker: database schema not at head yet (current=%s, expected=%s); waiting for migrations...",
                    state.get("current_revision"),
                    state.get("expected_revision"),
                )
            except Exception as exc:
                logger.warning("worker: error checking schema state: %s; waiting...", exc)
            time.sleep(2)
        else:
            state = verify_schema_state(eng)
            # Self-healing fallback: if app container did not complete migrations within 30s,
            # execute serialized Alembic upgrade under PostgreSQL advisory lock.
            run_migrations = getattr(settings, "run_migrations_on_startup", True)
            if not state.get("ok") and run_migrations:
                logger.warning(
                    "worker: database schema not at head after 30s wait (current=%s, expected=%s); "
                    "running serialized Alembic migration under PostgreSQL advisory lock...",
                    state.get("current_revision"),
                    state.get("expected_revision"),
                )
                try:
                    _run_alembic_upgrade()
                    _migrate_missing_columns()
                    _migrate_missing_indexes()
                    state = verify_schema_state(eng)
                    if state.get("ok"):
                        logger.info("worker: database schema successfully migrated to head revision %s", state.get("current_revision"))
                except Exception as mexc:
                    logger.exception("worker: migration attempt failed: %s", mexc)

            if not state.get("ok"):
                logger.error("worker: startup aborted — database schema is not at expected head: %s", state)
                sys.exit(1)
    else:
        from app.db import _migrate_missing_columns, _migrate_missing_indexes
        _migrate_missing_columns()
        _migrate_missing_indexes()

    # Packs are stored in PostgreSQL; materialize them only after the schema
    # is confirmed current so a fresh worker does not query missing tables.
    try:
        from app.services.connector_pack_runtime import load_installed_packs

        load_installed_packs()
    except Exception:
        logger.exception("worker: installed connector packs could not be loaded")
    try:
        from app.db import get_session
        from app.services.connector_releases import restore_release_definitions

        release_db = get_session()
        try:
            restore_release_definitions(release_db)
        finally:
            release_db.close()
    except Exception:
        logger.exception("worker: connector release catalog could not be restored")

    worker = QueueWorker(concurrency=settings.worker_concurrency)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    stop_signal = getattr(signal, "SIGTERM", None) or signal.SIGINT

    def _request_stop(*_args: Any) -> None:
        logger.info("worker: shutdown requested")
        loop.call_soon_threadsafe(worker.stop)

    for sig in (signal.SIGINT, stop_signal):
        try:
            signal.signal(sig, _request_stop)
        except (ValueError, OSError):  # non-main thread / unsupported
            pass

    logger.info("worker: starting (queue=%s, worker=%s)", get_queue().name, get_worker_id())

    async def _run_worker() -> None:
        from app.services.connector_pack_reconciler import pack_reconciler
        from app.services.connector_upgrade_reconciler import upgrade_reconciler
        from app.services.stream_triggers import stream_trigger_daemon

        await pack_reconciler.ensure_started()
        await upgrade_reconciler.ensure_started()
        await stream_trigger_daemon.ensure_started()
        try:
            await worker.run_forever()
        finally:
            await stream_trigger_daemon.stop()
            await pack_reconciler.stop()
            await upgrade_reconciler.stop()

    try:
        loop.run_until_complete(_run_worker())
    except KeyboardInterrupt:
        pass
    finally:
        loop.close()


if __name__ == "__main__":
    sys.exit(main())
