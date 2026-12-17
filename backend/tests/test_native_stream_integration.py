"""Phase 43 W21 integration: native stream triggers in the real runtime.

The PostgreSQL harness is used because discovery, credential resolution,
delivery and the advisory lock all touch the database.  Broker clients are
fakes; the daemon still exercises the real ``consume_stream`` contract
(receive -> deliver -> ack) and the real execution enqueue path.
"""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.connectors.native_triggers import (
    EXTERNALLY_NATIVE_TRIGGER_KEYS,
    NATIVE_TRIGGER_ALIAS_KEYS,
    UNSUPPORTED_TRIGGER_ALIAS_KEYS,
)
from app.credentials.service import create_for_user
from app.db import get_session
from app.models import (
    Execution,
    PollingTrigger,
    ScheduleTrigger,
    User,
    WebhookTrigger,
    WorkflowRecord,
)
from app.nodes.registry import NODE_REGISTRY
from app.services.stream_triggers import (
    StreamTriggerConsumer,
    StreamTriggerDaemon,
    StreamTriggerTarget,
    acquire_stream_consumer_lock,
    consumer_config_and_credentials,
    deliver_stream_event,
    discover_stream_trigger_targets,
    stream_consumer_lock_key,
    stream_event_correlation_id,
)
from app.triggers.native_streams import (
    STREAM_TRIGGER_KEYS,
    StreamAckResult,
    StreamTriggerEvent,
)
from app.triggers.registry import (
    POLL_TRIGGER_TYPES,
    STREAM_TRIGGER_TYPES,
    TRIGGER_NODE_TYPES,
    WEBHOOK_TRIGGER_TYPES,
    sync_webhooks,
)

STREAM_KEYS = {
    "postgres_trigger",
    "redis_trigger",
    "rabbit_m_q_trigger",
    "amqp_trigger",
    "mqtt_trigger",
    "kafka_trigger",
}


# ----------------------------------------------------------------------
# Builders
# ----------------------------------------------------------------------


def _node(
    node_id: str,
    node_type: str,
    parameters: dict | None = None,
    credentials: dict | None = None,
) -> dict:
    return {
        "id": node_id,
        "type": node_type,
        "parameters": parameters or {},
        "credentials": credentials or {},
    }


def _seed_user(user_id: int = 1, email: str = "stream@example.com") -> None:
    with get_session() as db:
        if db.get(User, user_id) is None:
            db.add(User(id=user_id, email=email, password_hash="x"))
            db.commit()


def _seed_workflow(
    nodes: list[dict],
    *,
    wf_id: str,
    user_id: int = 1,
    active: bool = True,
    deleted: bool = False,
    version: int = 1,
) -> None:
    _seed_user(user_id, f"stream-{user_id}@example.com")
    with get_session() as db:
        db.add(
            WorkflowRecord(
                id=wf_id,
                user_id=user_id,
                name=wf_id,
                version=version,
                active=active,
                deleted_at=datetime.now(UTC) if deleted else None,
                data={
                    "id": wf_id,
                    "name": wf_id,
                    "nodes": nodes,
                    "connections": [],
                    "settings": {},
                },
            )
        )
        db.commit()


def _kafka_node(
    node_id: str = "consume",
    *,
    credentials: dict | None = None,
    group_id: str = "flowsmith-orders",
) -> dict:
    return _node(
        node_id,
        "kafka_trigger",
        {
            "topic": "events",
            "group_id": group_id,
            "timeout_seconds": 1.0,
        },
        credentials,
    )


def _target(
    *,
    workflow_id: str = "wf_stream",
    node_id: str = "consume",
    node_type: str = "kafka_trigger",
    params: dict | None = None,
    credentials: dict | None = None,
) -> StreamTriggerTarget:
    return StreamTriggerTarget(
        workflow_id=workflow_id,
        node_id=node_id,
        node_type=node_type,
        user_id=1,
        version=1,
        workflow_data={"id": workflow_id, "nodes": []},
        params=params
        or {
            "topic": "events",
            "group_id": "flowsmith-orders",
            "timeout_seconds": 1.0,
        },
        credentials=credentials or {},
    )


def _event(event_id: str = "evt-1") -> StreamTriggerEvent:
    return StreamTriggerEvent(
        trigger_key="kafka_trigger",
        provider="kafka",
        stream="events",
        event_id=event_id,
        payload={"event_id": event_id},
        metadata={"headers": {}},
        ack_id=f"ack-{event_id}",
        durable_cursor=True,
        received_at="2026-12-01T00:00:00+00:00",
    )


async def _wait_for(predicate, timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("condition was not met before the timeout")
        await asyncio.sleep(0.005)


async def _cancel(task: asyncio.Task) -> None:
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


# ----------------------------------------------------------------------
# Fakes
# ----------------------------------------------------------------------


class FakeAdapter:
    """Minimal real adapter contract; records acknowledge/requeue calls."""

    def __init__(self, events: list[StreamTriggerEvent] | None = None) -> None:
        self.events = list(events or [])
        self.acks: list[tuple[str, bool]] = []
        self.connected = False
        self.closed = False

    async def validate_credentials(self, credentials):
        return {}

    async def connect(self, config, credentials):
        self.connected = True

    async def receive(self, timeout: float = 30.0):
        if self.events:
            return self.events.pop(0)
        await asyncio.sleep(min(0.01, timeout))
        return None

    async def ack(self, event: StreamTriggerEvent, *, requeue: bool = False):
        self.acks.append((event.event_id, requeue))
        return StreamAckResult(
            ack_id=event.ack_id or "",
            acknowledged=not requeue,
            durable=True,
            detail="fake",
        )

    async def close(self):
        self.closed = True


class FailingConnectAdapter(FakeAdapter):
    async def connect(self, config, credentials):
        raise RuntimeError("broker down")


class FakeLock:
    def __init__(self) -> None:
        self.released = False

    def release(self) -> None:
        self.released = True


# ----------------------------------------------------------------------
# Registration / catalog partition
# ----------------------------------------------------------------------


def test_stream_nodes_registered_and_classified():
    assert STREAM_TRIGGER_KEYS == STREAM_KEYS == STREAM_TRIGGER_TYPES
    for key in STREAM_KEYS:
        node_class = NODE_REGISTRY.get(key)
        assert node_class is not None
        assert node_class.node_type == key
        assert key in TRIGGER_NODE_TYPES
        # These are owned by the stream daemon, never by the webhook or
        # polling reconciliation tables.
        assert key not in WEBHOOK_TRIGGER_TYPES
        assert key not in POLL_TRIGGER_TYPES


def test_stream_trigger_alias_partition_includes_external_runtime():
    all_keys = (
        NATIVE_TRIGGER_ALIAS_KEYS
        | EXTERNALLY_NATIVE_TRIGGER_KEYS
        | set(UNSUPPORTED_TRIGGER_ALIAS_KEYS)
    )
    assert STREAM_KEYS <= EXTERNALLY_NATIVE_TRIGGER_KEYS
    assert STREAM_KEYS.isdisjoint(UNSUPPORTED_TRIGGER_ALIAS_KEYS)
    assert len(EXTERNALLY_NATIVE_TRIGGER_KEYS) == 89
    assert len(UNSUPPORTED_TRIGGER_ALIAS_KEYS) == 0
    assert len(all_keys) == 93


# ----------------------------------------------------------------------
# Discovery / credentials
# ----------------------------------------------------------------------


def test_discovery_returns_active_stream_workflows_only():
    _seed_workflow([_kafka_node()], wf_id="wf_active")
    _seed_workflow(
        [_node("cache", "redis_trigger", {"channel": "events"})],
        wf_id="wf_inactive",
        active=False,
    )
    _seed_workflow(
        [_node("sensor", "mqtt_trigger", {"topic": "sensors/temp"})],
        wf_id="wf_deleted",
        deleted=True,
    )
    _seed_workflow(
        [_node("hook", "webhook", {"path": "not-a-stream"})],
        wf_id="wf_other_trigger",
    )

    with get_session() as db:
        targets = discover_stream_trigger_targets(db)

    assert [target.consumer_key for target in targets] == ["wf_active:consume"]
    assert targets[0].node_type == "kafka_trigger"
    assert targets[0].params["topic"] == "events"


def test_stream_nodes_are_not_faked_into_webhook_poll_or_schedule_tables():
    _seed_workflow(
        [
            _node("pg", "postgres_trigger", {"channel": "events"}),
            _node("cache", "redis_trigger", {"channel": "events"}),
            _node("queue", "rabbit_m_q_trigger", {"queue": "events"}),
            _node("amqp", "amqp_trigger", {"queue": "events"}),
            _node("topic", "mqtt_trigger", {"topic": "events"}),
            _kafka_node(),
        ],
        wf_id="wf_tables",
    )
    with get_session() as db:
        sync_webhooks(db)

    with get_session() as db:
        assert db.scalars(select(WebhookTrigger)).all() == []
        assert db.scalars(select(PollingTrigger)).all() == []
        assert db.scalars(select(ScheduleTrigger)).all() == []


def test_discovery_resolves_tenant_credentials_and_skips_foreign_refs():
    _seed_user(1, "owner@example.com")
    with get_session() as db:
        credential = create_for_user(
            db,
            1,
            "Orders Kafka",
            "kafka",
            {"bootstrap_servers": "broker:9092", "client_id": "orders"},
        )
    _seed_workflow(
        [_kafka_node(credentials={"kafka": credential["id"]})],
        wf_id="wf_owner",
    )
    # User 2 must not be able to consume with user 1's credential.  The
    # invalid workflow is skipped, not silently mapped to the wrong tenant.
    _seed_workflow(
        [_kafka_node(credentials={"kafka": credential["id"]})],
        wf_id="wf_foreign",
        user_id=2,
    )

    with get_session() as db:
        targets = discover_stream_trigger_targets(db)

    assert [target.consumer_key for target in targets] == ["wf_owner:consume"]
    resolved = targets[0].credentials
    assert resolved["bootstrap_servers"] == "broker:9092"
    assert resolved["_credential_id"] == credential["id"]


def test_consumer_identity_is_stable_and_unique_per_node():
    first = _target()
    second = _target(node_id="consume-2")
    first_config, first_creds = consumer_config_and_credentials(first)
    second_config, second_creds = consumer_config_and_credentials(second)

    assert first_config["group_id"] != second_config["group_id"]
    assert first_config["group_id"].startswith("flowsmith-orders-")
    assert first_creds.get("client_id") in (None, "")

    mqtt = _target(
        node_type="mqtt_trigger",
        params={"topic": "sensors/temp", "timeout_seconds": 1.0},
        credentials={"broker_url": "mqtt://broker", "client_id": "shared"},
    )
    mqtt_config, mqtt_creds = consumer_config_and_credentials(mqtt)
    assert mqtt_creds["client_id"].startswith("shared-")
    assert len(mqtt_creds["client_id"]) <= 23
    assert "timeout_seconds" not in mqtt_config


# ----------------------------------------------------------------------
# Delivery / dedupe / ack semantics
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_delivery_starts_exactly_one_execution(monkeypatch):
    _seed_user(1, "deliver@example.com")
    with get_session() as db:
        credential = create_for_user(
            db,
            1,
            "Delivery Kafka",
            "kafka",
            {"bootstrap_servers": "broker:9092"},
        )
    _seed_workflow(
        [_kafka_node(credentials={"kafka": credential["id"]})],
        wf_id="wf_delivery",
    )
    with get_session() as db:
        target = discover_stream_trigger_targets(db)[0]

    # No embedded consumer: this test asserts the queued execution row, not
    # workflow execution.
    monkeypatch.setattr(
        "app.api.executions.ensure_embedded_consumer", lambda: None
    )

    event = _event("evt-delivery")
    first = await deliver_stream_event(target, event)
    second = await deliver_stream_event(target, event)

    assert first == second
    correlation_id = stream_event_correlation_id(
        target.workflow_id, target.node_id, event.event_id
    )
    with get_session() as db:
        rows = db.scalars(select(Execution)).all()
        assert len(rows) == 1
        row = rows[0]
        assert row.id == first
        assert row.correlation_id == correlation_id
        assert row.trigger == "kafka_trigger"
        assert row.workflow_id == "wf_delivery"
        item = row.trigger_data[0]
        assert item["body"] == {"event_id": "evt-delivery"}
        assert item["stream"]["event_id"] == "evt-delivery"
        assert item["stream"]["node_id"] == "consume"


@pytest.mark.asyncio
async def test_consumer_acks_after_delivery_only():
    adapter = FakeAdapter([_event("evt-ack")])
    delivered: list[str] = []

    async def deliver(target, event):
        delivered.append(event.event_id)
        return "exec_ack"

    consumer = StreamTriggerConsumer(
        _target(),
        adapter_factory=lambda _node_type: adapter,
        deliverer=deliver,
        base_backoff_s=0.01,
    )
    task = asyncio.create_task(consumer.run())
    try:
        await _wait_for(lambda: bool(adapter.acks))
    finally:
        consumer.stop()
        await _cancel(task)

    assert delivered == ["evt-ack"]
    assert adapter.acks == [("evt-ack", False)]
    assert adapter.closed is True


@pytest.mark.asyncio
async def test_consumer_does_not_ack_when_delivery_fails():
    adapter = FakeAdapter([_event("evt-fail")])

    async def deliver(target, event):
        raise RuntimeError("execution start failed")

    consumer = StreamTriggerConsumer(
        _target(),
        adapter_factory=lambda _node_type: adapter,
        deliverer=deliver,
        base_backoff_s=0.5,
    )
    task = asyncio.create_task(consumer.run())
    try:
        await _wait_for(lambda: bool(adapter.acks))
    finally:
        consumer.stop()
        await _cancel(task)

    assert adapter.acks == [("evt-fail", True)]
    assert all(requeue for _event_id, requeue in adapter.acks)
    assert consumer.delivery_count == 0


@pytest.mark.asyncio
async def test_consumer_deduplicates_replayed_event_ids():
    adapter = FakeAdapter([_event("evt-dup"), _event("evt-dup")])
    delivered: list[str] = []

    async def deliver(target, event):
        delivered.append(event.event_id)
        return "exec_dup"

    consumer = StreamTriggerConsumer(
        _target(),
        adapter_factory=lambda _node_type: adapter,
        deliverer=deliver,
        base_backoff_s=0.01,
    )
    task = asyncio.create_task(consumer.run())
    try:
        await _wait_for(lambda: len(adapter.acks) == 2)
    finally:
        consumer.stop()
        await _cancel(task)

    assert delivered == ["evt-dup"]
    assert consumer.delivery_count == 1
    assert consumer.duplicate_count == 1
    # A duplicate is a successful no-op delivery, so it is still acked.
    assert adapter.acks == [("evt-dup", False), ("evt-dup", False)]


@pytest.mark.asyncio
async def test_consumer_reconnects_with_exponential_backoff():
    created: list[str] = []

    def factory(node_type: str):
        created.append(node_type)
        if len(created) < 3:
            return FailingConnectAdapter()
        return FakeAdapter()

    consumer = StreamTriggerConsumer(
        _target(),
        adapter_factory=factory,
        deliverer=lambda target, event: asyncio.sleep(0, result="exec"),
        base_backoff_s=0.01,
        max_backoff_s=0.05,
    )
    task = asyncio.create_task(consumer.run())
    try:
        await _wait_for(lambda: len(created) >= 3, timeout=3.0)
    finally:
        consumer.stop()
        await _cancel(task)

    assert consumer.reconnect_count >= 2
    assert consumer.last_backoff_s >= 0.02


def test_advisory_lock_is_exclusive_and_releases():
    from app import db as app_db

    if app_db.engine.dialect.name != "postgresql":
        pytest.skip("advisory locks require PostgreSQL")

    first = acquire_stream_consumer_lock("wf_lock", "consume")
    assert first is not None
    try:
        assert acquire_stream_consumer_lock("wf_lock", "consume") is None
        assert stream_consumer_lock_key("wf_lock", "consume") == first.key
        assert stream_consumer_lock_key("wf_lock", "other") != first.key
    finally:
        first.release()

    again = acquire_stream_consumer_lock("wf_lock", "consume")
    assert again is not None
    again.release()


# ----------------------------------------------------------------------
# Daemon lifecycle
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_daemon_start_stop_idempotent_and_lock_aware():
    target = _target()
    available = {"value": False}
    locks: list[FakeLock] = []

    def lock_factory(workflow_id: str, node_id: str):
        if not available["value"]:
            return None
        lock = FakeLock()
        locks.append(lock)
        return lock

    daemon = StreamTriggerDaemon(
        discovery=lambda db: [target],
        lock_factory=lock_factory,
        adapter_factory=lambda _node_type: FakeAdapter(),
        tick_interval_s=0.05,
    )

    # Another replica owns the node: no local consumer is started.
    assert await daemon.reconcile_once() == 0
    assert daemon.consumer_keys == set()

    available["value"] = True
    assert await daemon.reconcile_once() == 1
    assert daemon.consumer_keys == {target.consumer_key}

    # Replayed discovery does not start a second consumer for the same node.
    assert await daemon.reconcile_once() == 1
    assert daemon.consumer_keys == {target.consumer_key}
    assert len(locks) == 1

    await daemon.ensure_started()
    first_task = daemon.task
    await daemon.ensure_started()
    assert daemon.task is first_task
    assert daemon.is_running is True

    await daemon.stop()
    await daemon.stop()
    assert daemon.task is None
    assert daemon.consumer_keys == set()
    assert locks[0].released is True
