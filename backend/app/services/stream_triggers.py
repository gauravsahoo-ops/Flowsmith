"""Native stream/broker trigger runtime daemon (Phase 43, workstream 21).

The trigger catalog exposes six broker/database triggers
(``postgres_trigger``, ``redis_trigger``, ``rabbit_m_q_trigger``,
``amqp_trigger``, ``mqtt_trigger`` and ``kafka_trigger``).  The adapters in
:mod:`app.triggers.native_streams` implement the provider protocols, but a
process must own each subscription and turn received events into workflow
executions.  This module is that owner.

Lifecycle
---------
:data:`stream_trigger_daemon` is started from the application lifespan
(next to the polling daemon) and stopped on shutdown.  Every discovery tick
scans **active, non-deleted** workflows only.  A workflow version that stops
being active, is deleted, loses the trigger node, or changes its node
configuration causes its consumer to be stopped and (when still desired)
re-created from the new snapshot.

Delivery
--------
Each event is delivered through the existing execution service
(:func:`app.api.executions.start_execution`) with the stream event as the
trigger item.  ``consume_stream`` acknowledges/commits the broker message
only after ``deliver`` returns successfully; a delivery failure leaves the
message unacknowledged (AMQP is requeued) and the consumer reconnects with
exponential backoff.

Deduplication
-------------
Two layers are used:

* an in-memory bounded LRU of event ids per consumer (fast path for broker
  redelivery after an acknowledgement failure), and
* a durable execution correlation id (``stream:<sha256>``) looked up before
  starting a run.  A crash between the execution commit and the broker ack
  therefore does not start a second execution when the broker redelivers
  the event.

Replica safety
--------------
One consumer per ``(workflow_id, node_id)`` is enforced with a PostgreSQL
**session-level advisory lock** held on a dedicated database connection for
the consumer's lifetime (``pg_try_advisory_lock``).  The key is a stable
63-bit hash of the workflow/node pair.  A second API/worker replica that
fails to take the lock does not start the consumer and retries on the next
discovery tick.  Releasing the lock (consumer stopped, config changed, or
process exit) lets another replica take over.  Non-PostgreSQL engines (the
unit-test harness may use one) run without the lock because they cannot
serve a multi-replica deployment.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db import get_session
from app.models import Execution, WorkflowRecord
from app.schemas.workflow import Workflow
from app.triggers.native_streams import (
    StreamTriggerEvent,
    consume_stream,
    get_stream_trigger_adapter,
    stream_trigger_credential_type,
)
from app.triggers.registry import STREAM_TRIGGER_TYPES

logger = logging.getLogger("triggers.streams")

#: How often the daemon rescans active workflows.
STREAM_DISCOVERY_INTERVAL_S = 10.0
#: Initial reconnect delay after a provider/delivery failure.
STREAM_RECONNECT_BASE_S = 1.0
#: Upper bound for the exponential reconnect delay.
STREAM_RECONNECT_MAX_S = 60.0
#: Bounded in-memory dedupe window per consumer.
MAX_SEEN_EVENT_IDS = 2000
#: Prefix for the durable execution correlation id.
STREAM_CORRELATION_PREFIX = "stream:"


@dataclass(frozen=True)
class StreamTriggerTarget:
    """Everything one consumer needs, resolved from an active workflow."""

    workflow_id: str
    node_id: str
    node_type: str
    user_id: int
    version: int
    workflow_data: dict[str, Any]
    params: dict[str, Any]
    credentials: dict[str, Any]
    workspace_id: str | None = None

    @property
    def consumer_key(self) -> str:
        return f"{self.workflow_id}:{self.node_id}"

    @property
    def timeout_seconds(self) -> float:
        try:
            value = float(self.params.get("timeout_seconds") or 30.0)
        except (TypeError, ValueError):
            return 30.0
        return max(1.0, min(300.0, value))


def _stream_node_class(node_type: str) -> type[Any] | None:
    from app.nodes.native_stream_triggers import NATIVE_STREAM_TRIGGER_NODES

    return next(
        (cls for cls in NATIVE_STREAM_TRIGGER_NODES if cls.node_type == node_type),
        None,
    )


def resolve_stream_credentials(
    db: Session,
    user_id: int,
    refs: dict[str, str] | None,
    credential_type: str,
) -> dict[str, Any]:
    """Decrypt this tenant's node credential refs for a stream trigger.

    ``refs`` maps credential type -> credential id (the workflow node's
    ``credentials`` map).  Returning an empty dict is valid: the adapter
    then reports ``NOT_CONFIGURED`` and the consumer backs off instead of
    fabricating a connection.  Missing/foreign/undecryptable credentials
    raise :class:`app.credentials.service.CredentialError`.
    """
    cleaned = {
        str(key): str(value)
        for key, value in (refs or {}).items()
        if str(value or "").strip()
    }
    if not cleaned:
        return {}

    from app.credentials.service import resolve_credentials

    resolved = resolve_credentials(db, user_id, cleaned)
    if credential_type and credential_type in resolved:
        return dict(resolved[credential_type])
    if resolved:
        return dict(next(iter(resolved.values())))
    return {}


def discover_stream_trigger_targets(db: Session) -> list[StreamTriggerTarget]:
    """Return consumers for stream trigger nodes in active workflows only.

    Inactive, soft-deleted, or invalid workflow snapshots are skipped (one
    bad workflow must not stop the daemon for every other tenant).
    """
    records = db.scalars(
        select(WorkflowRecord).where(
            WorkflowRecord.active.is_(True),
            WorkflowRecord.deleted_at.is_(None),
        )
    ).all()

    targets: list[StreamTriggerTarget] = []
    for record in records:
        try:
            workflow = Workflow.model_validate(record.data)
        except Exception as exc:  # noqa: BLE001 - one bad snapshot is isolated
            logger.warning(
                "stream trigger discovery skipped invalid workflow=%s: %s",
                record.id,
                exc,
            )
            continue

        for node in workflow.nodes:
            if node.type not in STREAM_TRIGGER_TYPES:
                continue
            node_class = _stream_node_class(node.type)
            if node_class is None:
                logger.warning(
                    "stream trigger node type %s is not registered (workflow=%s node=%s)",
                    node.type,
                    record.id,
                    node.id,
                )
                continue
            try:
                params = node_class.parameters_schema.model_validate(
                    node.parameters or {}
                ).model_dump()
            except Exception as exc:  # noqa: BLE001 - invalid node config
                logger.warning(
                    "stream trigger discovery skipped invalid config workflow=%s node=%s: %s",
                    record.id,
                    node.id,
                    exc,
                )
                continue

            try:
                credentials = resolve_stream_credentials(
                    db,
                    record.user_id,
                    node.credentials,
                    stream_trigger_credential_type(node.type),
                )
            except Exception as exc:  # noqa: BLE001 - missing tenant credential
                logger.warning(
                    "stream trigger discovery skipped unresolved credential "
                    "workflow=%s node=%s: %s",
                    record.id,
                    node.id,
                    exc,
                )
                continue

            targets.append(
                StreamTriggerTarget(
                    workflow_id=record.id,
                    node_id=node.id,
                    node_type=node.type,
                    user_id=record.user_id,
                    version=record.version,
                    workflow_data=record.data,
                    params=params,
                    credentials=credentials,
                    workspace_id=record.workspace_id,
                )
            )

    targets.sort(key=lambda target: target.consumer_key)
    return targets


# ----------------------------------------------------------------------
# Delivery / deduplication
# ----------------------------------------------------------------------


def stream_event_correlation_id(
    workflow_id: str, node_id: str, event_id: str
) -> str:
    """Stable, fit-for-column (64 chars) idempotency key for one event."""
    digest = hashlib.sha256(
        f"{workflow_id}\x1f{node_id}\x1f{event_id}".encode("utf-8", errors="replace")
    ).hexdigest()
    # "stream:" (7) + 57 digest characters == 64 characters.
    return f"{STREAM_CORRELATION_PREFIX}{digest[:57]}"


def stream_event_trigger_item(
    target: StreamTriggerTarget, event: StreamTriggerEvent
) -> dict[str, Any]:
    """Normalize one event and tag it with the workflow node that consumed it."""
    item = event.as_trigger_item()
    stream = dict(item.get("stream") or {})
    stream["node_id"] = target.node_id
    item["stream"] = stream
    return item


def start_stream_execution(db: Session, **kwargs: Any) -> str:
    """Thin, patchable wrapper around the canonical execution entry point."""
    from app.api.executions import start_execution

    return start_execution(db, **kwargs)


def deliver_stream_event_sync(
    target: StreamTriggerTarget,
    event: StreamTriggerEvent,
    *,
    session_factory: Callable[[], Session] | None = None,
) -> str:
    """Start exactly one execution for an event (durably deduplicated).

    The execution row carries a deterministic ``correlation_id``.  A broker
    redelivery after a crash-before-ack finds that row and returns the
    original execution id instead of starting another run.
    """
    db = (session_factory or get_session)()
    try:
        correlation_id = stream_event_correlation_id(
            target.workflow_id, target.node_id, event.event_id
        )
        existing = db.scalar(
            select(Execution.id).where(Execution.correlation_id == correlation_id)
        )
        if existing is not None:
            logger.info(
                "stream event deduplicated workflow=%s node=%s event=%s execution=%s",
                target.workflow_id,
                target.node_id,
                event.event_id,
                existing,
            )
            return existing

        return start_stream_execution(
            db,
            workflow_id=target.workflow_id,
            user_id=target.user_id,
            version=target.version,
            workflow_data=target.workflow_data,
            trigger=target.node_type,
            trigger_items=[stream_event_trigger_item(target, event)],
            workspace_id=target.workspace_id,
            correlation_id=correlation_id,
        )
    finally:
        db.close()


async def deliver_stream_event(
    target: StreamTriggerTarget, event: StreamTriggerEvent
) -> str:
    """Async wrapper used by the consumer (DB work runs off the event loop)."""
    return await asyncio.to_thread(deliver_stream_event_sync, target, event)


# ----------------------------------------------------------------------
# Consumer identity
# ----------------------------------------------------------------------


def stream_consumer_identity(workflow_id: str, node_id: str) -> str:
    """Short stable identity suffix for one workflow/node consumer."""
    return hashlib.sha256(
        f"{workflow_id}\x1f{node_id}".encode("utf-8", errors="replace")
    ).hexdigest()[:10]


def consumer_config_and_credentials(
    target: StreamTriggerTarget,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Derive the provider config/credentials for one consumer.

    ``kafka_trigger`` and ``mqtt_trigger`` have broker-visible client
    identities.  Both are namespaced with a stable workflow/node suffix so
    two active triggers cannot silently steal each other's consumer group
    or MQTT session.  The configured values stay as the prefix.
    """
    config = dict(target.params)
    config.pop("timeout_seconds", None)
    credentials = dict(target.credentials)
    suffix = stream_consumer_identity(target.workflow_id, target.node_id)

    if target.node_type == "kafka_trigger":
        base = str(config.get("group_id") or "").strip() or "flowsmith"
        # Kafka group ids are limited to 255 characters.
        config["group_id"] = f"{base[:244]}-{suffix}"[:255]
    elif target.node_type == "mqtt_trigger":
        base = str(credentials.get("client_id") or "").strip()
        # 12 + 1 + 10 == 23 characters, the classic MQTT 3.1 client-id cap.
        credentials["client_id"] = (
            f"{base[:12]}-{suffix}" if base else f"flowsmith-{suffix}"
        )
    return config, credentials


def stream_reconnect_delay(
    attempt: int,
    *,
    base: float = STREAM_RECONNECT_BASE_S,
    cap: float = STREAM_RECONNECT_MAX_S,
) -> float:
    """Exponential reconnect delay (1x, 2x, 4x, ... capped)."""
    exponent = min(max(0, int(attempt) - 1), 16)
    return min(cap, base * (2**exponent))


# ----------------------------------------------------------------------
# Advisory lock (replica safety)
# ----------------------------------------------------------------------


def stream_consumer_lock_key(workflow_id: str, node_id: str) -> int:
    """Stable 63-bit PostgreSQL advisory-lock key for one workflow/node."""
    digest = hashlib.sha256(
        f"stream-consumer\x1f{workflow_id}\x1f{node_id}".encode(
            "utf-8", errors="replace"
        )
    ).digest()
    return int.from_bytes(digest[:8], "big") & 0x7FFF_FFFF_FFFF_FFFF


class StreamConsumerLock:
    """Session-level advisory lock held on a dedicated connection."""

    def __init__(self, connection: Any | None, key: int) -> None:
        self._connection = connection
        self.key = key
        self._released = False

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        connection = self._connection
        self._connection = None
        if connection is None:
            return
        try:
            connection.execute(
                text("SELECT pg_advisory_unlock(:k)"), {"k": self.key}
            )
        except Exception:  # noqa: BLE001 - connection already gone
            logger.debug("stream consumer advisory unlock failed", exc_info=True)
        finally:
            with contextlib.suppress(Exception):
                connection.close()


def acquire_stream_consumer_lock(
    workflow_id: str, node_id: str
) -> StreamConsumerLock | None:
    """Try to claim one workflow/node consumer.

    Returns ``None`` when another replica holds the lock.  On non-PostgreSQL
    engines returns an unlocked sentinel (the test/dev harness is not a
    multi-replica deployment).
    """
    from app import db as app_db

    key = stream_consumer_lock_key(workflow_id, node_id)
    try:
        is_postgres = app_db.engine.dialect.name == "postgresql"
    except Exception as exc:  # noqa: BLE001 - engine unavailable
        logger.warning("stream consumer lock engine unavailable: %s", exc)
        return None
    if not is_postgres:
        return StreamConsumerLock(None, key)

    connection = None
    try:
        connection = app_db.engine.connect()
        acquired = connection.execute(
            text("SELECT pg_try_advisory_lock(:k)"), {"k": key}
        ).scalar()
        if not acquired:
            connection.close()
            return None
        return StreamConsumerLock(connection, key)
    except Exception as exc:  # noqa: BLE001 - cannot prove exclusivity
        logger.warning("stream consumer advisory lock failed: %s", exc)
        if connection is not None:
            with contextlib.suppress(Exception):
                connection.close()
        return None


# ----------------------------------------------------------------------
# Consumer
# ----------------------------------------------------------------------


class StreamTriggerConsumer:
    """Owns one adapter, delivery loop, dedupe window and reconnect state."""

    def __init__(
        self,
        target: StreamTriggerTarget,
        *,
        adapter_factory: Callable[[str], Any] | None = None,
        deliverer: Callable[
            [StreamTriggerTarget, StreamTriggerEvent], Awaitable[str]
        ]
        | None = None,
        base_backoff_s: float = STREAM_RECONNECT_BASE_S,
        max_backoff_s: float = STREAM_RECONNECT_MAX_S,
        max_seen: int = MAX_SEEN_EVENT_IDS,
    ) -> None:
        self.target = target
        self._adapter_factory = adapter_factory or get_stream_trigger_adapter
        self._deliverer = deliverer or deliver_stream_event
        self._base_backoff_s = max(0.001, float(base_backoff_s))
        self._max_backoff_s = max(self._base_backoff_s, float(max_backoff_s))
        self._max_seen = max(1, int(max_seen))
        self._stop = asyncio.Event()
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._config, self._credentials = consumer_config_and_credentials(target)

        self.reconnect_count = 0
        self.last_backoff_s = 0.0
        self.delivery_count = 0
        self.duplicate_count = 0
        self.last_execution_id: str | None = None

    @property
    def stop_event(self) -> asyncio.Event:
        return self._stop

    @property
    def seen_event_ids(self) -> set[str]:
        return set(self._seen)

    def stop(self) -> None:
        self._stop.set()

    def _remember(self, event_id: str) -> None:
        self._seen[event_id] = None
        self._seen.move_to_end(event_id)
        while len(self._seen) > self._max_seen:
            self._seen.popitem(last=False)

    async def _deliver(self, event: StreamTriggerEvent) -> None:
        if event.event_id in self._seen:
            self.duplicate_count += 1
            return
        execution_id = await self._deliverer(self.target, event)
        self.last_execution_id = execution_id
        self.delivery_count += 1
        self._remember(event.event_id)

    async def _sleep_or_stop(self, delay: float) -> None:
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self._stop.wait(), timeout=delay)

    async def run(self) -> None:
        """Connect, consume, and reconnect with exponential backoff."""
        attempt = 0
        while not self._stop.is_set():
            try:
                adapter = self._adapter_factory(self.target.node_type)
                await consume_stream(
                    adapter,
                    self._config,
                    self._credentials,
                    self._deliver,
                    timeout=self.target.timeout_seconds,
                    stop_event=self._stop,
                    requeue_on_failure=True,
                )
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - reconnect is the contract
                if self._stop.is_set():
                    return
                attempt += 1
                delay = stream_reconnect_delay(
                    attempt,
                    base=self._base_backoff_s,
                    cap=self._max_backoff_s,
                )
                self.reconnect_count += 1
                self.last_backoff_s = delay
                logger.warning(
                    "stream trigger consumer reconnecting workflow=%s node=%s "
                    "attempt=%d delay=%.3fs error=%s",
                    self.target.workflow_id,
                    self.target.node_id,
                    attempt,
                    delay,
                    exc,
                )
                await self._sleep_or_stop(delay)


# ----------------------------------------------------------------------
# Daemon
# ----------------------------------------------------------------------


@dataclass
class _ConsumerHandle:
    target: StreamTriggerTarget
    lock: StreamConsumerLock
    consumer: StreamTriggerConsumer
    task: asyncio.Task[None]


class StreamTriggerDaemon:
    """Background discovery + consumer supervisor.

    ``ensure_started``/``stop`` are idempotent.  ``reconcile_once`` is the
    testable unit: it stops consumers for removed/changed workflows and
    starts one for every desired consumer whose advisory lock it can take.
    """

    def __init__(
        self,
        *,
        discovery: Callable[[Session], list[StreamTriggerTarget]] | None = None,
        lock_factory: Callable[[str, str], StreamConsumerLock | None] | None = None,
        adapter_factory: Callable[[str], Any] | None = None,
        deliverer: Callable[
            [StreamTriggerTarget, StreamTriggerEvent], Awaitable[str]
        ]
        | None = None,
        tick_interval_s: float = STREAM_DISCOVERY_INTERVAL_S,
        base_backoff_s: float = STREAM_RECONNECT_BASE_S,
        max_backoff_s: float = STREAM_RECONNECT_MAX_S,
    ) -> None:
        self._discovery = discovery or discover_stream_trigger_targets
        self._lock_factory = lock_factory or acquire_stream_consumer_lock
        self._adapter_factory = adapter_factory
        self._deliverer = deliverer
        self._tick_interval_s = max(0.05, float(tick_interval_s))
        self._base_backoff_s = float(base_backoff_s)
        self._max_backoff_s = float(max_backoff_s)
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self._consumers: dict[str, _ConsumerHandle] = {}
        self._reconcile_lock = asyncio.Lock()

    @property
    def task(self) -> asyncio.Task[None] | None:
        return self._task

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def consumer_keys(self) -> set[str]:
        return set(self._consumers)

    def _discover_sync(self) -> list[StreamTriggerTarget]:
        db = get_session()
        try:
            return list(self._discovery(db))
        finally:
            db.close()

    async def ensure_started(self) -> None:
        if self.is_running:
            return
        self._stop = asyncio.Event()
        self._task = asyncio.create_task(
            self._loop(), name="stream-trigger-daemon"
        )

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self.reconcile_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - daemon survives a bad tick
                logger.exception("stream trigger discovery tick failed")
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(
                    self._stop.wait(), timeout=self._tick_interval_s
                )

    async def reconcile_once(self) -> int:
        """Apply the active-workflow set; returns the number of consumers."""
        async with self._reconcile_lock:
            if self._stop.is_set():
                return len(self._consumers)
            targets = await asyncio.to_thread(self._discover_sync)
            desired = {target.consumer_key: target for target in targets}

            for key, handle in list(self._consumers.items()):
                changed = key not in desired or desired[key] != handle.target
                finished = handle.task.done()
                if changed or finished:
                    if finished and not changed:
                        try:
                            exception = handle.task.exception()
                        except asyncio.CancelledError:
                            exception = None
                        if exception is not None:
                            logger.error(
                                "stream trigger consumer stopped workflow=%s node=%s: %s",
                                handle.target.workflow_id,
                                handle.target.node_id,
                                exception,
                            )
                    await self._stop_handle(key)

            for key, target in desired.items():
                if key not in self._consumers:
                    await self._start_target(target)

            return len(self._consumers)

    async def _start_target(self, target: StreamTriggerTarget) -> None:
        lock = await asyncio.to_thread(
            self._lock_factory, target.workflow_id, target.node_id
        )
        if lock is None:
            logger.info(
                "stream trigger consumer already claimed by another replica "
                "workflow=%s node=%s",
                target.workflow_id,
                target.node_id,
            )
            return

        consumer = StreamTriggerConsumer(
            target,
            adapter_factory=self._adapter_factory,
            deliverer=self._deliverer,
            base_backoff_s=self._base_backoff_s,
            max_backoff_s=self._max_backoff_s,
        )
        task = asyncio.create_task(
            consumer.run(), name=f"stream-consumer:{target.consumer_key}"
        )
        self._consumers[target.consumer_key] = _ConsumerHandle(
            target=target,
            lock=lock,
            consumer=consumer,
            task=task,
        )
        logger.info(
            "stream trigger consumer started workflow=%s node=%s type=%s",
            target.workflow_id,
            target.node_id,
            target.node_type,
        )

    async def _stop_handle(self, key: str) -> None:
        handle = self._consumers.pop(key, None)
        if handle is None:
            return
        handle.consumer.stop()
        handle.task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await handle.task
        try:
            except_exc = handle.task.exception()
        except asyncio.CancelledError:
            except_exc = None
        if except_exc is not None:
            logger.warning(
                "stream trigger consumer ended workflow=%s node=%s: %s",
                handle.target.workflow_id,
                handle.target.node_id,
                except_exc,
            )
        try:
            await asyncio.to_thread(handle.lock.release)
        except Exception:  # noqa: BLE001 - lock release is best effort
            logger.exception("stream trigger consumer lock release failed")
        logger.info(
            "stream trigger consumer stopped workflow=%s node=%s",
            handle.target.workflow_id,
            handle.target.node_id,
        )

    async def _stop_all(self) -> None:
        for key in list(self._consumers):
            await self._stop_handle(key)

    async def stop(self) -> None:
        """Stop discovery, consumers and their advisory locks.

        The daemon normally runs on :data:`app.runner.runner`'s loop while
        app shutdown runs on the server loop.  ``Task.cancel`` is not
        thread-safe, so the stop coroutine is marshalled onto the owning
        loop when they differ.
        """
        task = self._task
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None

        owner_loop = task.get_loop() if task is not None else None
        if (
            owner_loop is not None
            and owner_loop.is_running()
            and owner_loop is not current_loop
        ):
            future = asyncio.run_coroutine_threadsafe(self._stop_on_loop(), owner_loop)
            try:
                await asyncio.wait_for(asyncio.wrap_future(future), timeout=10.0)
            except (asyncio.TimeoutError, TimeoutError):
                logger.warning("stream trigger daemon stop timed out")
            return

        await self._stop_on_loop()

    async def _stop_on_loop(self) -> None:
        self._stop.set()
        task = self._task
        self._task = None
        await self._stop_all()
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


stream_trigger_daemon = StreamTriggerDaemon()


__all__ = [
    "STREAM_DISCOVERY_INTERVAL_S",
    "STREAM_RECONNECT_BASE_S",
    "STREAM_RECONNECT_MAX_S",
    "MAX_SEEN_EVENT_IDS",
    "StreamConsumerLock",
    "StreamTriggerConsumer",
    "StreamTriggerDaemon",
    "StreamTriggerTarget",
    "acquire_stream_consumer_lock",
    "consumer_config_and_credentials",
    "deliver_stream_event",
    "deliver_stream_event_sync",
    "discover_stream_trigger_targets",
    "resolve_stream_credentials",
    "start_stream_execution",
    "stream_consumer_identity",
    "stream_consumer_lock_key",
    "stream_event_correlation_id",
    "stream_event_trigger_item",
    "stream_reconnect_delay",
    "stream_trigger_daemon",
]
