"""Native stream/broker trigger nodes (Phase 43, workstream 21).

Each node type is exactly the catalog trigger key it backs, so a workflow
saved with ``kafka_trigger`` or ``postgres_trigger`` resolves to a real
node class instead of a catalog-only placeholder.  The nodes are passive
trigger shapes (like ``http_poll_trigger``): the stream worker owns the
provider connection through :mod:`app.triggers.native_streams`, receives
events, and starts executions with the normalized trigger items.  The
node's ``run`` simply forwards the items the worker supplied.

Registration is explicit and idempotent.  Importing this module does not
mutate the global registry; the orchestrator calls
:func:`register_native_stream_trigger_nodes` once during startup (alongside
the parity-node registration helpers).
"""

from __future__ import annotations

import re
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, Field, field_validator

from app.engine.node_base import BaseNode, NodeContext, NodeResult

_EVENT_TIMEOUT = Field(
    default=30.0,
    ge=1.0,
    le=300.0,
    description="Maximum seconds to wait for one provider event.",
)


class StreamTriggerParams(BaseModel):
    """Common fields every stream trigger node accepts."""

    timeout_seconds: float = _EVENT_TIMEOUT


class PostgresTriggerParams(StreamTriggerParams):
    channel: str = Field(
        min_length=1,
        max_length=63,
        description="PostgreSQL NOTIFY channel to LISTEN on.",
    )

    @field_validator("channel")
    @classmethod
    def _valid_channel(cls, value: str) -> str:
        value = value.strip()
        if not value or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
            raise ValueError(
                "channel must be a plain PostgreSQL identifier "
                "(ASCII letters, digits, underscore; not starting with a digit)."
            )
        return value


class RedisTriggerParams(StreamTriggerParams):
    channel: str = Field(
        min_length=1,
        max_length=256,
        description="Redis pub/sub channel to subscribe to.",
    )

    @field_validator("channel")
    @classmethod
    def _valid_channel(cls, value: str) -> str:
        value = value.strip()
        if any(ord(ch) < 32 or ch.isspace() for ch in value):
            raise ValueError("channel must not contain whitespace or control characters.")
        return value


class RabbitMQTriggerParams(StreamTriggerParams):
    queue: str = Field(
        min_length=1,
        max_length=255,
        description="Queue to consume (durable cursor is the manual ack).",
    )
    exchange: str = Field(
        default="",
        max_length=255,
        description="Optional existing exchange to bind the queue to.",
    )
    routing_key: str = Field(
        default="",
        max_length=255,
        description="Routing key used when binding the queue to an exchange.",
    )
    declare_queue: bool = Field(
        default=True,
        description="Declare the queue if missing (otherwise attach to an existing queue).",
    )
    durable: bool = Field(
        default=True,
        description="Declare the queue as durable.",
    )
    prefetch: int = Field(
        default=1,
        ge=1,
        le=1000,
        description="Unacknowledged messages allowed in flight.",
    )
    requeue_on_failure: bool = Field(
        default=True,
        description="Requeue a delivery when the workflow fails.",
    )


class AmqpTriggerParams(RabbitMQTriggerParams):
    """AMQP 0-9-1 consumer parameters (same contract as RabbitMQ)."""


class MqttTriggerParams(StreamTriggerParams):
    topic: str = Field(
        min_length=1,
        max_length=1024,
        description="MQTT topic filter to subscribe to (wildcards allowed).",
    )
    qos: Literal[0, 1, 2] = Field(
        default=1,
        description="MQTT quality of service level.",
    )

    @field_validator("topic")
    @classmethod
    def _valid_topic(cls, value: str) -> str:
        value = value.strip()
        if "\x00" in value:
            raise ValueError("topic must not contain a NUL byte.")
        return value


class KafkaTriggerParams(StreamTriggerParams):
    topic: str = Field(
        min_length=1,
        max_length=249,
        description="Kafka topic to consume.",
    )
    group_id: str = Field(
        min_length=1,
        max_length=255,
        description="Stable consumer group id; offsets are committed after ack.",
    )
    auto_offset_reset: Literal["earliest", "latest"] = Field(
        default="latest",
        description="Where a new consumer group starts when no offset is committed.",
    )


P = TypeVar("P", bound=BaseModel)


class NativeStreamTriggerNode(BaseNode[P]):
    """Passive trigger node that forwards normalized stream events."""

    category = "Triggers"
    input_handles: list[str] = []
    output_handles: list[str] = ["main"]
    idempotency = "conditionally_idempotent"

    async def run(
        self,
        ctx: NodeContext,
        params: P,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        output: list[dict[str, Any]] = []
        for item in input_items or [{}]:
            source = item if isinstance(item, dict) else {"body": item}
            body = source.get("body", source)
            headers = source.get("headers") or {}
            query = source.get("query") or {}
            item_params = source.get("params") or {}
            normalized: dict[str, Any] = {
                "success": True,
                "body": body,
                "headers": headers,
                "query": query,
                "params": item_params,
                "trigger": self.node_type,
            }
            if "stream" in source:
                normalized["stream"] = source["stream"]
            output.append(normalized)
        return NodeResult(output_items=output)


class PostgresTriggerNode(NativeStreamTriggerNode[PostgresTriggerParams]):
    node_type = "postgres_trigger"
    display_name = "PostgreSQL Trigger"
    version = 1
    description = "Receive PostgreSQL LISTEN/NOTIFY events from a channel."
    icon = "postgres"
    parameters_schema = PostgresTriggerParams
    credential_types = ["postgres"]


class RedisTriggerNode(NativeStreamTriggerNode[RedisTriggerParams]):
    node_type = "redis_trigger"
    display_name = "Redis Trigger"
    version = 1
    description = "Receive messages from a Redis pub/sub channel."
    icon = "redis"
    parameters_schema = RedisTriggerParams
    credential_types = ["redis"]


class RabbitMQTriggerNode(NativeStreamTriggerNode[RabbitMQTriggerParams]):
    node_type = "rabbit_m_q_trigger"
    display_name = "RabbitMQ Trigger"
    version = 1
    description = "Consume a RabbitMQ queue with manual acknowledgement."
    icon = "rabbitmq"
    parameters_schema = RabbitMQTriggerParams
    credential_types = ["rabbitmq"]


class AmqpTriggerNode(NativeStreamTriggerNode[AmqpTriggerParams]):
    node_type = "amqp_trigger"
    display_name = "AMQP Trigger"
    version = 1
    description = "Consume an AMQP 0-9-1 queue with manual acknowledgement."
    icon = "amqp"
    parameters_schema = AmqpTriggerParams
    credential_types = ["rabbitmq"]


class MqttTriggerNode(NativeStreamTriggerNode[MqttTriggerParams]):
    node_type = "mqtt_trigger"
    display_name = "MQTT Trigger"
    version = 1
    description = "Subscribe to an MQTT topic and receive broker messages."
    icon = "mqtt"
    parameters_schema = MqttTriggerParams
    credential_types = ["mqtt"]


class KafkaTriggerNode(NativeStreamTriggerNode[KafkaTriggerParams]):
    node_type = "kafka_trigger"
    display_name = "Kafka Trigger"
    version = 1
    description = "Consume a Kafka topic with committed consumer-group offsets."
    icon = "kafka"
    parameters_schema = KafkaTriggerParams
    credential_types = ["kafka"]


NATIVE_STREAM_TRIGGER_NODES: list[type[BaseNode]] = [
    PostgresTriggerNode,
    RedisTriggerNode,
    RabbitMQTriggerNode,
    AmqpTriggerNode,
    MqttTriggerNode,
    KafkaTriggerNode,
]


def register_native_stream_trigger_nodes() -> list[type[BaseNode]]:
    """Register every native stream trigger node; repeated calls are safe."""
    from app.nodes.registry import register

    for node_class in NATIVE_STREAM_TRIGGER_NODES:
        register(node_class)
    return list(NATIVE_STREAM_TRIGGER_NODES)


__all__ = [
    "StreamTriggerParams",
    "PostgresTriggerParams",
    "RedisTriggerParams",
    "RabbitMQTriggerParams",
    "AmqpTriggerParams",
    "MqttTriggerParams",
    "KafkaTriggerParams",
    "NativeStreamTriggerNode",
    "PostgresTriggerNode",
    "RedisTriggerNode",
    "RabbitMQTriggerNode",
    "AmqpTriggerNode",
    "MqttTriggerNode",
    "KafkaTriggerNode",
    "NATIVE_STREAM_TRIGGER_NODES",
    "register_native_stream_trigger_nodes",
]
