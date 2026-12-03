"""Tests for native stream/broker trigger adapters (Phase 43, W21).

All provider clients are fakes; no broker or database connection is opened.
The tests assert the real contract around the fakes: credentials are
validated before a client is built, subscribe/LISTEN/consume is invoked,
ack/commit is invoked (or truthfully reported as unsupported), and close
releases the client.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from app.connectors import ConnectorError, ConnectorErrorCode
from app.engine.node_base import BaseNode
from app.nodes.native_stream_triggers import (
    NATIVE_STREAM_TRIGGER_NODES,
    AmqpTriggerNode,
    KafkaTriggerNode,
    MqttTriggerNode,
    PostgresTriggerNode,
    RabbitMQTriggerNode,
    RedisTriggerNode,
    register_native_stream_trigger_nodes,
)
from app.nodes.registry import NODE_REGISTRY
from app.triggers.native_streams import (
    STREAM_TRIGGER_KEYS,
    UNSUPPORTED_STREAM_TRIGGER_KEYS,
    AmqpStreamTriggerAdapter,
    KafkaStreamTriggerAdapter,
    MqttStreamTriggerAdapter,
    PostgresStreamTriggerAdapter,
    RabbitMQStreamTriggerAdapter,
    RedisStreamTriggerAdapter,
    StreamAckResult,
    StreamTriggerEvent,
    build_stream_trigger_adapters,
    consume_stream,
    get_stream_trigger_adapter,
    stream_trigger_credential_type,
)

NOT_CONFIGURED = ConnectorErrorCode.NOT_CONFIGURED.value
PROVIDER_ERROR = ConnectorErrorCode.PROVIDER_ERROR.value


# ----------------------------------------------------------------------
# Fakes
# ----------------------------------------------------------------------


class AsyncIteratorFake:
    def __init__(self, items: list[Any]) -> None:
        self._items = list(items)
        self.closed = False

    def __aiter__(self) -> "AsyncIteratorFake":
        return self

    async def __anext__(self) -> Any:
        if not self._items:
            raise StopAsyncIteration
        return self._items.pop(0)

    async def aclose(self) -> None:
        self.closed = True


class FakeNotify(SimpleNamespace):
    pass


class FakePgNotifications:
    def __init__(self, notifications: list[FakeNotify]) -> None:
        self._notifications = list(notifications)
        self.closed = False
        self._index = 0

    def __aiter__(self) -> "FakePgNotifications":
        return self

    async def __anext__(self) -> FakeNotify:
        if self._index >= len(self._notifications):
            raise StopAsyncIteration
        item = self._notifications[self._index]
        self._index += 1
        return item

    async def aclose(self) -> None:
        self.closed = True


class FakePgConnection:
    def __init__(self, notifications: list[FakeNotify] | None = None) -> None:
        self.executed: list[Any] = []
        self.closed = False
        self._notifications = list(notifications or [])
        self.notify_iterators: list[FakePgNotifications] = []

    async def execute(self, statement: Any) -> None:
        self.executed.append(statement)

    def notifies(self, *, timeout: float | None = None) -> FakePgNotifications:
        iterator = FakePgNotifications(self._notifications)
        self._notifications = []
        self.notify_iterators.append(iterator)
        return iterator

    async def close(self) -> None:
        self.closed = True


class FakeRedisPubSub:
    def __init__(self, message: dict[str, Any] | None) -> None:
        self.message = message
        self.subscribed: list[str] = []
        self.unsubscribed: list[str] = []
        self.closed = False

    async def subscribe(self, channel: str) -> None:
        self.subscribed.append(channel)

    async def get_message(self, ignore_subscribe_messages: bool = True, timeout: float = 0) -> Any:
        return self.message

    async def unsubscribe(self, channel: str) -> None:
        self.unsubscribed.append(channel)

    async def aclose(self) -> None:
        self.closed = True


class FakeRedis:
    def __init__(self, message: dict[str, Any] | None) -> None:
        self.pubsub_obj = FakeRedisPubSub(message)
        self.pinged = False
        self.closed = False

    def pubsub(self) -> FakeRedisPubSub:
        return self.pubsub_obj

    async def ping(self) -> bool:
        self.pinged = True
        return True

    async def aclose(self) -> None:
        self.closed = True


class FakeAmqpMessage:
    def __init__(self) -> None:
        self.body = b'{"order_id": 42}'
        self.headers = {"x-source": b"test"}
        self.delivery_tag = 7
        self.message_id = "msg-1"
        self.routing_key = "orders.created"
        self.exchange = SimpleNamespace(name="events")
        self.correlation_id = None
        self.content_type = "application/json"
        self.redelivered = False
        self.acked = False
        self.nacked = False
        self.rejected = False

    async def ack(self) -> None:
        self.acked = True

    async def nack(self, requeue: bool = False) -> None:
        self.nacked = True
        self.requeue = requeue

    async def reject(self, requeue: bool = False) -> None:
        self.rejected = True


class FakeAmqpQueue:
    def __init__(self, messages: list[FakeAmqpMessage]) -> None:
        self._messages = list(messages)
        self.bound: list[tuple[Any, str]] = []
        self.iterator_obj = AsyncIteratorFake(self._messages)

    def iterator(self) -> AsyncIteratorFake:
        return self.iterator_obj

    async def bind(self, exchange: Any, routing_key: str = "") -> None:
        self.bound.append((exchange, routing_key))


class FakeAmqpChannel:
    def __init__(self, queue: FakeAmqpQueue) -> None:
        self.queue = queue
        self.qos: list[int] = []
        self.declared: list[tuple[str, bool]] = []
        self.fetched: list[str] = []
        self.closed = False

    async def set_qos(self, prefetch_count: int) -> None:
        self.qos.append(prefetch_count)

    async def declare_queue(self, name: str, durable: bool = True) -> FakeAmqpQueue:
        self.declared.append((name, durable))
        return self.queue

    async def get_queue(self, name: str) -> FakeAmqpQueue:
        self.fetched.append(name)
        return self.queue

    async def get_exchange(self, name: str) -> Any:
        return SimpleNamespace(name=name)

    async def close(self) -> None:
        self.closed = True


class FakeAmqpConnection:
    def __init__(self, channel: FakeAmqpChannel) -> None:
        self.channel_obj = channel
        self.closed = False

    async def channel(self) -> FakeAmqpChannel:
        return self.channel_obj

    async def close(self) -> None:
        self.closed = True


class FakeKafkaRecord(SimpleNamespace):
    pass


class FakeKafkaConsumer:
    def __init__(self, records: list[FakeKafkaRecord] | None = None) -> None:
        self.records = list(records or [])
        self.started = False
        self.stopped = False
        self.commits = 0
        self.committed_offsets: Any = None
        self.fail_consume = False

    async def start(self) -> None:
        self.started = True

    async def getmany(self, timeout_ms: int = 0, max_records: int | None = None) -> dict[Any, list[FakeKafkaRecord]]:
        if self.fail_consume:
            raise RuntimeError("broker unavailable")
        if not self.records:
            return {}
        return {("events", 0): [self.records.pop(0)]}

    async def commit(self, offsets: Any = None) -> None:
        self.commits += 1
        self.committed_offsets = offsets
    async def stop(self) -> None:
        self.stopped = True


class FakeKafkaAdmin:
    def __init__(self) -> None:
        self.started = False
        self.closed = False

    async def start(self) -> None:
        self.started = True

    async def list_topics(self) -> set[str]:
        return {"events", "orders"}

    async def close(self) -> None:
        self.closed = True


class FakeMqttMessage(SimpleNamespace):
    pass


class FakeMqttMessages:
    def __init__(self, messages: list[FakeMqttMessage]) -> None:
        self._messages = list(messages)

    def __aiter__(self) -> "FakeMqttMessages":
        return self

    async def __anext__(self) -> FakeMqttMessage:
        if not self._messages:
            await asyncio.sleep(10)
        return self._messages.pop(0)


class FakeMqttClient:
    def __init__(self, messages: list[FakeMqttMessage]) -> None:
        self._messages = FakeMqttMessages(messages)
        self.entered = False
        self.exited = False
        self.subscribed: list[tuple[str, int]] = []
        self.unsubscribed: list[str] = []

    async def __aenter__(self) -> "FakeMqttClient":
        self.entered = True
        return self

    async def __aexit__(self, *args: Any) -> None:
        self.exited = True

    @property
    def messages(self) -> FakeMqttMessages:
        return self._messages

    async def subscribe(self, topic: str, qos: int = 0) -> None:
        self.subscribed.append((topic, qos))

    async def unsubscribe(self, topic: str) -> None:
        self.unsubscribed.append(topic)


def _boom(*args: Any, **kwargs: Any) -> Any:
    raise AssertionError("client factory must not be called when credentials are invalid")


async def _async_boom(*args: Any, **kwargs: Any) -> Any:
    raise AssertionError("client factory must not be called when credentials are invalid")


@pytest.fixture
def registered_stream_nodes():
    """Register the six nodes for the test, then restore the registry.

    The production orchestrator registers these permanently.  Restoring keeps
    this test module from changing the global catalog for other test files
    (notably the Phase 39 trigger-alias partition audit, which expects these
    six keys to still be catalog-only until the orchestrator promotes them).
    """
    previous = {key: NODE_REGISTRY.get(key) for key in STREAM_TRIGGER_KEYS}
    register_native_stream_trigger_nodes()
    try:
        yield
    finally:
        for key, node_class in previous.items():
            if node_class is None:
                NODE_REGISTRY.pop(key, None)
            else:
                NODE_REGISTRY[key] = node_class


# ----------------------------------------------------------------------
# Contract coverage
# ----------------------------------------------------------------------


def test_all_stream_trigger_keys_have_adapters_and_nodes():
    assert STREAM_TRIGGER_KEYS == {
        "postgres_trigger",
        "redis_trigger",
        "rabbit_m_q_trigger",
        "amqp_trigger",
        "mqtt_trigger",
        "kafka_trigger",
    }
    assert UNSUPPORTED_STREAM_TRIGGER_KEYS == {}

    adapters = build_stream_trigger_adapters()
    assert set(adapters) == STREAM_TRIGGER_KEYS
    for key, adapter in adapters.items():
        assert adapter.trigger_key == key
        assert adapter.credential_type == stream_trigger_credential_type(key)
        assert adapter.provider


def test_nodes_register_with_exact_trigger_keys(registered_stream_nodes):
    register_native_stream_trigger_nodes()  # idempotent

    assert {node.node_type for node in NATIVE_STREAM_TRIGGER_NODES} == STREAM_TRIGGER_KEYS
    for node_class in NATIVE_STREAM_TRIGGER_NODES:
        assert issubclass(node_class, BaseNode)
        assert NODE_REGISTRY.get(node_class.node_type) is node_class
        assert node_class.credential_types == [stream_trigger_credential_type(node_class.node_type)]
        schema = node_class.parameters_schema.model_json_schema()
        assert "endpoint_url" not in schema.get("properties", {})
        assert "endpoint_url" not in schema.get("required", [])


def test_node_classes_match_adapter_credential_contract():
    expected = {
        PostgresTriggerNode: PostgresStreamTriggerAdapter,
        RedisTriggerNode: RedisStreamTriggerAdapter,
        RabbitMQTriggerNode: RabbitMQStreamTriggerAdapter,
        AmqpTriggerNode: AmqpStreamTriggerAdapter,
        KafkaTriggerNode: KafkaStreamTriggerAdapter,
    }
    for node_class, adapter_class in expected.items():
        assert node_class.credential_types == [adapter_class.credential_type]

    # MQTT is covered separately to keep the mapping explicit.
    assert MqttStreamTriggerAdapter.trigger_key == "mqtt_trigger"


@pytest.mark.parametrize(
    "adapter,factory_kwargs,credentials",
    [
        (PostgresStreamTriggerAdapter, {"connector": _async_boom}, {}),
        (RedisStreamTriggerAdapter, {"client_factory": _boom}, {"uri": "redis://"}),
        (RabbitMQStreamTriggerAdapter, {"connection_factory": _async_boom}, {}),
        (AmqpStreamTriggerAdapter, {"connection_factory": _async_boom}, {}),
        (MqttStreamTriggerAdapter, {"client_factory": _boom}, {}),
        (KafkaStreamTriggerAdapter, {"consumer_factory": _boom, "admin_factory": _boom}, {}),
    ],
)
async def test_invalid_credentials_fail_before_client_construction(adapter, factory_kwargs, credentials):
    instance = adapter(**factory_kwargs)
    with pytest.raises(ConnectorError) as excinfo:
        await instance.validate_credentials(credentials)
    assert excinfo.value.code == NOT_CONFIGURED


async def test_redis_rejects_non_redis_credential_scheme():
    adapter = RedisStreamTriggerAdapter(client_factory=_boom)
    with pytest.raises(ConnectorError) as excinfo:
        await adapter.validate_credentials({"uri": "http://redis.example:6379/0"})
    assert excinfo.value.code == NOT_CONFIGURED


async def test_unknown_trigger_key_is_rejected():
    with pytest.raises(ConnectorError) as excinfo:
        get_stream_trigger_adapter("github_trigger")
    assert excinfo.value.code == ConnectorErrorCode.INVALID_OPERATION.value


@pytest.mark.parametrize(
    "adapter_kwargs,credentials",
    [
        (
            {"connector": _async_boom},
            {"dsn": "postgresql://user:supersecret@db.example:5432/app"},
        ),
        (
            {"client_factory": _boom},
            {"uri": "redis://:supersecret@redis.example:6379/0"},
        ),
        (
            {"connection_factory": _async_boom},
            {"host": "rabbit.example", "username": "flow", "password": "supersecret"},
        ),
        (
            {"client_factory": _boom},
            {"broker_url": "mqtt.example", "username": "flow", "password": "supersecret"},
        ),
        (
            {"consumer_factory": _boom, "admin_factory": _boom},
            {
                "bootstrap_servers": "broker:9092",
                "sasl_username": "flow",
                "sasl_password": "supersecret",
            },
        ),
    ],
)
async def test_credential_summaries_do_not_echo_secrets(adapter_kwargs, credentials):
    # The factory is never used by validate_credentials.
    if "consumer_factory" in adapter_kwargs:
        adapter = KafkaStreamTriggerAdapter(**adapter_kwargs)
    elif "connection_factory" in adapter_kwargs:
        adapter = AmqpStreamTriggerAdapter(**adapter_kwargs)
    elif "connector" in adapter_kwargs:
        adapter = PostgresStreamTriggerAdapter(**adapter_kwargs)
    elif credentials.get("broker_url"):
        adapter = MqttStreamTriggerAdapter(**adapter_kwargs)
    else:
        adapter = RedisStreamTriggerAdapter(**adapter_kwargs)

    summary = await adapter.validate_credentials(credentials)
    dumped = json.dumps(summary)
    assert "supersecret" not in dumped


# ----------------------------------------------------------------------
# PostgreSQL
# ----------------------------------------------------------------------


async def test_postgres_listen_receive_ack_close():
    notify = FakeNotify(channel="orders", payload='{"order_id": 7}', pid=1234)
    connection = FakePgConnection([notify])
    created: list[str] = []

    async def connector(dsn: str) -> FakePgConnection:
        created.append(dsn)
        return connection

    adapter = PostgresStreamTriggerAdapter(connector=connector)
    await adapter.connect(
        {"channel": "orders"},
        {"dsn": "postgresql+psycopg://user:secret@db.example:5432/app"},
    )

    assert created == ["postgresql://user:secret@db.example:5432/app"]
    listen_statement = str(connection.executed[0])
    assert "LISTEN" in listen_statement
    assert "orders" in listen_statement

    event = await adapter.receive(timeout=2)
    assert event is not None
    assert event.trigger_key == "postgres_trigger"
    assert event.stream == "orders"
    assert event.payload == {"order_id": 7}
    assert event.metadata["backend_pid"] == 1234
    assert event.durable_cursor is False
    assert event.ack_id

    ack = await adapter.ack(event)
    assert isinstance(ack, StreamAckResult)
    assert ack.acknowledged is False
    assert ack.durable is False
    assert "no acknowledgement" in ack.detail

    item = event.as_trigger_item()
    assert item["body"] == {"order_id": 7}
    assert item["stream"]["event_id"] == event.event_id
    assert connection.notify_iterators[-1].closed is True

    # The first generator yielded one notification and was closed; a second
    # receive must not deadlock on the psycopg connection lock.
    assert await adapter.receive(timeout=0.05) is None
    assert connection.notify_iterators[-1].closed is True

    await adapter.close()
    assert connection.closed is True
    assert adapter.is_connected is False


async def test_postgres_health_check_runs_select():
    connection = FakePgConnection()
    calls: list[str] = []

    async def connector(dsn: str) -> FakePgConnection:
        calls.append(dsn)
        return connection

    adapter = PostgresStreamTriggerAdapter(connector=connector)
    health = await adapter.health_check(
        credentials={"dsn": "postgresql://user:secret@db.example:5432/app"}
    )
    assert health.healthy is True
    assert connection.executed == ["SELECT 1"]
    assert connection.closed is True
    assert calls


# ----------------------------------------------------------------------
# Redis
# ----------------------------------------------------------------------


async def test_redis_subscribe_receive_ack_close():
    client = FakeRedis({"type": b"message", "channel": b"events", "data": b'{"id": 9}'})
    created: list[str] = []

    def factory(uri: str) -> FakeRedis:
        created.append(uri)
        return client

    adapter = RedisStreamTriggerAdapter(client_factory=factory)
    await adapter.connect(
        {"channel": "events"},
        {"uri": "redis://:secret@redis.example:6379/2"},
    )

    assert created == ["redis://:secret@redis.example:6379/2"]
    assert client.pubsub_obj.subscribed == ["events"]

    event = await adapter.receive(timeout=2)
    assert event is not None
    assert event.trigger_key == "redis_trigger"
    assert event.stream == "events"
    assert event.payload == {"id": 9}
    assert event.durable_cursor is False

    ack = await adapter.ack(event)
    assert ack.acknowledged is False
    assert ack.durable is False

    await adapter.close()
    assert client.pubsub_obj.unsubscribed == ["events"]
    assert client.pubsub_obj.closed is True
    assert client.closed is True


async def test_redis_health_check_pings():
    client = FakeRedis(None)
    adapter = RedisStreamTriggerAdapter(client_factory=lambda uri: client)
    health = await adapter.health_check(credentials={"uri": "redis://redis.example:6379/0"})
    assert health.healthy is True
    assert client.pinged is True
    assert client.closed is True


# ----------------------------------------------------------------------
# AMQP / RabbitMQ
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "adapter_class,trigger_key",
    [
        (RabbitMQStreamTriggerAdapter, "rabbit_m_q_trigger"),
        (AmqpStreamTriggerAdapter, "amqp_trigger"),
    ],
)
async def test_amqp_consumer_receive_ack_close(adapter_class, trigger_key):
    message = FakeAmqpMessage()
    queue = FakeAmqpQueue([message])
    channel = FakeAmqpChannel(queue)
    connection = FakeAmqpConnection(channel)
    connect_kwargs: list[dict[str, Any]] = []

    async def connection_factory(**kwargs: Any) -> FakeAmqpConnection:
        connect_kwargs.append(kwargs)
        return connection

    adapter = adapter_class(connection_factory=connection_factory)
    await adapter.connect(
        {
            "queue": "jobs",
            "exchange": "events",
            "routing_key": "orders.created",
            "prefetch": 5,
        },
        {"host": "rabbit.example", "username": "flow", "password": "secret", "vhost": "app"},
    )

    assert connect_kwargs == [{
        "host": "rabbit.example",
        "port": 5672,
        "login": "flow",
        "password": "secret",
        "virtualhost": "app",
        "ssl": False,
    }]
    assert channel.qos == [5]
    assert channel.declared == [("jobs", True)]
    assert queue.bound and queue.bound[0][0].name == "events"
    assert queue.bound[0][1] == "orders.created"

    event = await adapter.receive(timeout=2)
    assert event is not None
    assert event.trigger_key == trigger_key
    assert event.stream == "jobs"
    assert event.payload == {"order_id": 42}
    assert event.metadata["headers"] == {"x-source": "test"}
    assert event.durable_cursor is True

    ack = await adapter.ack(event)
    assert ack.acknowledged is True
    assert ack.durable is True
    assert message.acked is True

    await adapter.close()
    assert channel.closed is True
    assert connection.closed is True


async def test_amqp_requeue_uses_nack():
    message = FakeAmqpMessage()
    queue = FakeAmqpQueue([message])
    channel = FakeAmqpChannel(queue)
    connection = FakeAmqpConnection(channel)

    async def connection_factory(**kwargs: Any) -> FakeAmqpConnection:
        return connection

    adapter = RabbitMQStreamTriggerAdapter(connection_factory=connection_factory)
    await adapter.connect(
        {"queue": "jobs", "declare_queue": False},
        {"host": "rabbit.example"},
    )
    assert channel.fetched == ["jobs"]

    event = await adapter.receive(timeout=2)
    assert event is not None
    ack = await adapter.ack(event, requeue=True)
    assert ack.acknowledged is False
    assert ack.durable is True
    assert message.nacked is True
    assert message.requeue is True
    await adapter.close()


async def test_amqp_missing_delivery_is_rejected():
    message = FakeAmqpMessage()
    queue = FakeAmqpQueue([message])
    channel = FakeAmqpChannel(queue)
    connection = FakeAmqpConnection(channel)

    async def connection_factory(**kwargs: Any) -> FakeAmqpConnection:
        return connection

    adapter = AmqpStreamTriggerAdapter(connection_factory=connection_factory)
    await adapter.connect({"queue": "jobs"}, {"host": "rabbit.example"})
    event = await adapter.receive(timeout=2)
    assert event is not None

    # Ack once, then a second ack must fail rather than pretending success.
    await adapter.ack(event)
    with pytest.raises(ConnectorError) as excinfo:
        await adapter.ack(event)
    assert excinfo.value.code == ConnectorErrorCode.BAD_REQUEST.value
    await adapter.close()


async def test_amqp_health_check_opens_and_closes_broker():
    message = FakeAmqpMessage()
    queue = FakeAmqpQueue([message])
    channel = FakeAmqpChannel(queue)
    connection = FakeAmqpConnection(channel)

    async def connection_factory(**kwargs: Any) -> FakeAmqpConnection:
        return connection

    adapter = RabbitMQStreamTriggerAdapter(connection_factory=connection_factory)
    health = await adapter.health_check(
        config={"queue": "jobs"},
        credentials={"host": "rabbit.example", "username": "flow", "password": "secret"},
    )
    assert health.healthy is True
    assert channel.declared == [("jobs", True)]
    assert channel.closed is True
    assert connection.closed is True


# ----------------------------------------------------------------------
# MQTT
# ----------------------------------------------------------------------


async def test_mqtt_subscribe_receive_ack_close():
    message = FakeMqttMessage(
        topic="sensors/temp",
        payload=b'{"temperature": 21.5}',
        qos=1,
        retain=False,
        mid=11,
    )
    client = FakeMqttClient([message])
    factory_kwargs: list[dict[str, Any]] = []

    def factory(**kwargs: Any) -> FakeMqttClient:
        factory_kwargs.append(kwargs)
        return client

    adapter = MqttStreamTriggerAdapter(client_factory=factory)
    await adapter.connect(
        {"topic": "sensors/+", "qos": 1},
        {"broker_url": "mqtts://mqtt.example", "username": "flow", "password": "secret"},
    )

    assert factory_kwargs[0]["hostname"] == "mqtt.example"
    assert factory_kwargs[0]["port"] == 8883
    assert factory_kwargs[0]["tls_context"] is not None
    assert client.entered is True
    assert client.subscribed == [("sensors/+", 1)]

    event = await adapter.receive(timeout=2)
    assert event is not None
    assert event.trigger_key == "mqtt_trigger"
    assert event.stream == "sensors/temp"
    assert event.payload == {"temperature": 21.5}
    assert event.metadata["qos"] == 1
    assert event.durable_cursor is False

    ack = await adapter.ack(event)
    assert ack.acknowledged is True  # QoS 1/2 handshake happened in the client
    assert ack.durable is False  # but MQTT has no replay cursor

    await adapter.close()
    assert client.unsubscribed == ["sensors/+"]
    assert client.exited is True


async def test_mqtt_receive_timeout_returns_none():
    client = FakeMqttClient([])

    def factory(**kwargs: Any) -> FakeMqttClient:
        return client

    adapter = MqttStreamTriggerAdapter(client_factory=factory)
    await adapter.connect({"topic": "sensors/temp"}, {"broker_url": "mqtt.example"})
    assert await adapter.receive(timeout=0.05) is None
    await adapter.close()


# ----------------------------------------------------------------------
# Kafka
# ----------------------------------------------------------------------


def _kafka_record(**overrides: Any) -> FakeKafkaRecord:
    values = {
        "topic": "events",
        "partition": 2,
        "offset": 41,
        "key": b"order-7",
        "value": b'{"order_id": 7}',
        "headers": [("source", b"kafka")],
        "timestamp": 1700000000000,
        "timestamp_type": 0,
    }
    values.update(overrides)
    return FakeKafkaRecord(**values)


async def test_kafka_consume_commit_close():
    consumer = FakeKafkaConsumer([_kafka_record()])
    consumer_kwargs: list[tuple[str, dict[str, Any]]] = []

    def consumer_factory(topic: str, **kwargs: Any) -> FakeKafkaConsumer:
        consumer_kwargs.append((topic, kwargs))
        return consumer

    adapter = KafkaStreamTriggerAdapter(
        consumer_factory=consumer_factory,
        admin_factory=_boom,
    )
    await adapter.connect(
        {"topic": "events", "group_id": "flowsmith-orders"},
        {"bootstrap_servers": "broker:9092"},
    )

    topic, kwargs = consumer_kwargs[0]
    assert topic == "events"
    assert kwargs["group_id"] == "flowsmith-orders"
    assert kwargs["enable_auto_commit"] is False
    assert consumer.started is True

    event = await adapter.receive(timeout=2)
    assert event is not None
    assert event.trigger_key == "kafka_trigger"
    assert event.event_id == "kafka:events:2:41"
    assert event.payload == {"order_id": 7}
    assert event.metadata["headers"] == {"source": "kafka"}
    assert event.metadata["key"] == "order-7"
    assert event.durable_cursor is True

    ack = await adapter.ack(event)
    assert ack.acknowledged is True
    assert ack.durable is True
    assert consumer.commits == 1
    assert consumer.committed_offsets is not None
    (topic_partition, offset_metadata), = consumer.committed_offsets.items()
    assert (topic_partition.topic, topic_partition.partition) == ("events", 2)
    assert offset_metadata.offset == 42

    await adapter.close()
    assert consumer.stopped is True


async def test_consume_stream_acks_after_delivery_only():
    consumer = FakeKafkaConsumer([_kafka_record()])

    def consumer_factory(topic: str, **kwargs: Any) -> FakeKafkaConsumer:
        return consumer

    adapter = KafkaStreamTriggerAdapter(consumer_factory=consumer_factory)
    delivered: list[str] = []
    stop = asyncio.Event()

    async def deliver(event: StreamTriggerEvent) -> None:
        delivered.append(event.event_id)
        stop.set()

    await consume_stream(
        adapter,
        {"topic": "events", "group_id": "flowsmith-orders"},
        {"bootstrap_servers": "broker:9092"},
        deliver,
        timeout=0.05,
        stop_event=stop,
    )
    assert delivered == ["kafka:events:2:41"]
    assert consumer.commits == 1
    assert consumer.stopped is True


async def test_consume_stream_requeues_when_delivery_fails():
    message = FakeAmqpMessage()
    queue = FakeAmqpQueue([message])
    channel = FakeAmqpChannel(queue)
    connection = FakeAmqpConnection(channel)

    async def connection_factory(**kwargs: Any) -> FakeAmqpConnection:
        return connection

    adapter = RabbitMQStreamTriggerAdapter(connection_factory=connection_factory)

    async def deliver(event: StreamTriggerEvent) -> None:
        raise RuntimeError("workflow start failed")

    with pytest.raises(RuntimeError, match="workflow start failed"):
        await consume_stream(
            adapter,
            {"queue": "jobs"},
            {"host": "rabbit.example"},
            deliver,
            timeout=0.05,
        )
    assert message.nacked is True
    assert message.requeue is True
    assert message.acked is False
    assert channel.closed is True
    assert connection.closed is True


async def test_kafka_default_consumer_factory_passes_topic(monkeypatch):
    import aiokafka

    consumer = FakeKafkaConsumer([])
    captured: dict[str, Any] = {}

    def fake_consumer(topic: str, **kwargs: Any) -> FakeKafkaConsumer:
        captured["topic"] = topic
        captured["kwargs"] = kwargs
        return consumer

    monkeypatch.setattr(aiokafka, "AIOKafkaConsumer", fake_consumer)
    adapter = KafkaStreamTriggerAdapter(admin_factory=_boom)
    await adapter.connect(
        {"topic": "events", "group_id": "flowsmith-orders"},
        {"bootstrap_servers": "broker:9092"},
    )
    assert captured["topic"] == "events"
    assert captured["kwargs"]["enable_auto_commit"] is False
    assert consumer.started is True
    await adapter.close()
    assert consumer.stopped is True


async def test_kafka_requeue_does_not_commit():
    consumer = FakeKafkaConsumer([_kafka_record()])

    def consumer_factory(topic: str, **kwargs: Any) -> FakeKafkaConsumer:
        return consumer

    adapter = KafkaStreamTriggerAdapter(consumer_factory=consumer_factory)
    await adapter.connect(
        {"topic": "events", "group_id": "flowsmith-orders"},
        {"bootstrap_servers": "broker:9092"},
    )
    event = await adapter.receive(timeout=2)
    assert event is not None
    ack = await adapter.ack(event, requeue=True)
    assert ack.acknowledged is False
    assert ack.durable is True
    assert consumer.commits == 0
    await adapter.close()


async def test_kafka_broker_failure_is_not_faked_as_timeout():
    consumer = FakeKafkaConsumer()
    consumer.fail_consume = True

    def consumer_factory(topic: str, **kwargs: Any) -> FakeKafkaConsumer:
        return consumer

    adapter = KafkaStreamTriggerAdapter(consumer_factory=consumer_factory)
    await adapter.connect(
        {"topic": "events", "group_id": "flowsmith-orders"},
        {"bootstrap_servers": "broker:9092"},
    )
    with pytest.raises(ConnectorError) as excinfo:
        await adapter.receive(timeout=2)
    assert excinfo.value.code == PROVIDER_ERROR
    await adapter.close()


async def test_kafka_health_check_lists_topics():
    admin = FakeKafkaAdmin()
    adapter = KafkaStreamTriggerAdapter(
        consumer_factory=_boom,
        admin_factory=lambda **kwargs: admin,
    )
    health = await adapter.health_check(credentials={"bootstrap_servers": "broker:9092"})
    assert health.healthy is True
    assert admin.started is True
    assert admin.closed is True


async def test_kafka_health_check_reports_broker_failure():
    class BrokenAdmin:
        async def start(self) -> None:
            raise RuntimeError("broker down")

        async def close(self) -> None:
            pass

    adapter = KafkaStreamTriggerAdapter(
        consumer_factory=_boom,
        admin_factory=lambda **kwargs: BrokenAdmin(),
    )
    health = await adapter.health_check(credentials={"bootstrap_servers": "broker:9092"})
    assert health.healthy is False
    assert "broker down" in health.message


# ----------------------------------------------------------------------
# Node forwarding
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "node_class,params",
    [
        (PostgresTriggerNode, {"channel": "orders"}),
        (RedisTriggerNode, {"channel": "events"}),
        (RabbitMQTriggerNode, {"queue": "jobs"}),
        (AmqpTriggerNode, {"queue": "jobs"}),
        (MqttTriggerNode, {"topic": "sensors/temp"}),
        (KafkaTriggerNode, {"topic": "events", "group_id": "flowsmith-orders"}),
    ],
)
async def test_trigger_node_forwards_normalized_stream_item(node_class, params):
    node = node_class()
    event = StreamTriggerEvent(
        trigger_key=node.node_type,
        provider="test",
        stream="orders",
        event_id="evt-1",
        payload={"order_id": 7},
        metadata={"headers": {"x-source": "test"}},
        ack_id="ack-1",
        durable_cursor=True,
        received_at="2026-12-01T00:00:00+00:00",
    )
    result = await node.run(None, node.parameters_schema.model_validate(params), [event.as_trigger_item()])
    assert result.output_items is not None
    item = result.output_items[0]
    assert item["body"] == {"order_id": 7}
    assert item["headers"] == {"x-source": "test"}
    assert item["trigger"] == node.node_type
    assert item["stream"]["event_id"] == "evt-1"
