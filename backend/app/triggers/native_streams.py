"""Native stream/broker trigger adapters (Phase 43, workstream 21).

The trigger catalog exposes broker/database trigger aliases
(``postgres_trigger``, ``redis_trigger``, ``rabbit_m_q_trigger``,
``amqp_trigger``, ``mqtt_trigger`` and ``kafka_trigger``).  This module
implements the runtime contract those aliases previously lacked:

* validate credentials (hosts/servers come from the credential, stream
  names come from node configuration -- never an arbitrary ``endpoint_url``);
* open a real subscription (``LISTEN``, ``SUBSCRIBE``, AMQP consumer, MQTT
  subscription or Kafka consumer group);
* receive exactly one normalized event with a bounded timeout;
* acknowledge/commit the message or offset where the provider supports it;
* close the client and release broker resources;
* report a real health check;
* normalize provider payloads into :class:`StreamTriggerEvent`.

There is no simulated delivery path.  Every ``receive()`` performs a
provider round-trip (or waits on an already-open subscription) and every
``ack()`` either performs a real acknowledgement/commit or explicitly
reports that the protocol has no acknowledgement/durable cursor.

Durability truth table
----------------------

=================  =========  ==============================================
trigger key        durable    mechanism
=================  =========  ==============================================
kafka_trigger      yes        manual offset commit after ``ack()``
rabbit_m_q_trigger yes        AMQP manual ack; unacked messages are
                              requeued by the broker on connection loss
amqp_trigger       yes        same AMQP 0-9-1 consumer contract
postgres_trigger   no         LISTEN/NOTIFY has no cursor or ack
redis_trigger      no         Redis pub/sub is fire-and-forget
mqtt_trigger       no         QoS handshake only; no replay cursor.  A
                              persistent session (stable client id +
                              ``clean_session=False``) can queue messages
                              while offline but is not an offset cursor.
=================  =========  ==============================================

No adapter is currently unsupported: psycopg, redis, aio-pika, aiomqtt and
aiokafka are the installed drivers.  ``UNSUPPORTED_STREAM_TRIGGER_KEYS`` is
kept as the explicit slot an integration should consult before wiring an
alias.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import inspect
import json
import logging
import math
import re
import ssl
import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import unquote, urlparse

from pydantic import BaseModel, Field

from app.connectors import (
    ConnectorError,
    ConnectorErrorCode,
    ConnectorHealthCheck,
    make_connector_error,
)

logger = logging.getLogger("triggers.native_streams")

# ----------------------------------------------------------------------
# Triggers and normalized output
# ----------------------------------------------------------------------

STREAM_TRIGGER_KEYS: frozenset[str] = frozenset({
    "postgres_trigger",
    "redis_trigger",
    "rabbit_m_q_trigger",
    "amqp_trigger",
    "mqtt_trigger",
    "kafka_trigger",
})

#: Alias keys that could not be implemented.  All six audited aliases are
#: implemented with installed drivers.  An integration must keep this slot
#: authoritative: a key may only move here with a concrete reason.
UNSUPPORTED_STREAM_TRIGGER_KEYS: dict[str, str] = {}


class StreamTriggerEvent(BaseModel):
    """One provider event, normalized for the workflow engine.

    ``ack_id`` is an opaque token the worker passes back to :meth:`ack`.
    ``durable_cursor`` is False for protocols without acknowledgement or
    replay semantics; callers must not claim at-least-once delivery for
    those triggers.
    """

    trigger_key: str
    provider: str
    stream: str
    event_id: str
    payload: Any = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    ack_id: str | None = None
    durable_cursor: bool = False
    received_at: str

    def as_trigger_item(self) -> dict[str, Any]:
        """Shape the event like the engine's webhook/poll trigger items."""
        return {
            "body": self.payload,
            "headers": dict(self.metadata.get("headers") or {}),
            "query": {},
            "params": {},
            "stream": {
                "trigger_key": self.trigger_key,
                "provider": self.provider,
                "stream": self.stream,
                "event_id": self.event_id,
                "ack_id": self.ack_id,
                "durable_cursor": self.durable_cursor,
                "received_at": self.received_at,
                "metadata": dict(self.metadata),
            },
        }


class StreamAckResult(BaseModel):
    """Truthful acknowledgement outcome for one event."""

    ack_id: str
    acknowledged: bool
    durable: bool
    detail: str


# ----------------------------------------------------------------------
# Shared helpers
# ----------------------------------------------------------------------


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _safe_exc(exc: BaseException) -> str:
    """Render an exception without credentials embedded in URLs."""
    message = f"{type(exc).__name__}: {exc}"
    message = re.sub(r"(://[^@/\s]*:)[^@/\s]+@", r"\1***@", message)
    return message[:400]


def _provider_error(adapter: "StreamTriggerAdapter", action: str, exc: BaseException) -> ConnectorError:
    return make_connector_error(
        ConnectorErrorCode.PROVIDER_ERROR,
        f"{adapter.provider} {action} failed: {_safe_exc(exc)}",
        retryable=True,
    )


def _dependency_error(adapter: "StreamTriggerAdapter", package: str) -> ConnectorError:
    return make_connector_error(
        ConnectorErrorCode.NOT_CONFIGURED,
        (
            f"{adapter.display_name} requires the '{package}' package on this "
            "worker. Install it and restart the trigger worker."
        ),
        retryable=False,
    )


def _missing(field_name: str, credential_type: str, adapter: "StreamTriggerAdapter") -> ConnectorError:
    return make_connector_error(
        ConnectorErrorCode.NOT_CONFIGURED,
        (
            f"{adapter.display_name} needs a '{credential_type}' credential "
            f"with '{field_name}' configured."
        ),
        retryable=False,
    )


def _text(credentials: Mapping[str, Any] | None, key: str) -> str:
    return str((credentials or {}).get(key) or "").strip()


def _bool(credentials: Mapping[str, Any] | None, key: str, default: bool = False) -> bool:
    value = (credentials or {}).get(key)
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _int(credentials: Mapping[str, Any] | None, key: str, default: int) -> int:
    raw = (credentials or {}).get(key)
    if raw in (None, ""):
        return default
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            f"Credential field '{key}' must be an integer.",
            retryable=False,
        ) from exc


def _parsed_port(parsed: Any, default: int, label: str) -> int:
    """Read ``urlparse(...).port`` without leaking a raw ValueError."""
    try:
        return parsed.port or default
    except ValueError as exc:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            f"{label} credential URL has an invalid port.",
            retryable=False,
        ) from exc


def _decode_payload(raw: Any) -> Any:
    """Decode JSON payloads; preserve non-JSON text and binary safely."""
    if raw is None:
        return None
    if isinstance(raw, (bytes, bytearray, memoryview)):
        raw = bytes(raw)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.hex()
    else:
        text = str(raw)
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return text


def _header_text(value: Any) -> Any:
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("utf-8", errors="replace")
    return value


def _headers_dict(headers: Any) -> dict[str, Any]:
    if not headers:
        return {}
    return {str(key): _header_text(value) for key, value in dict(headers).items()}


def _content_id(*parts: Any) -> str:
    digest = hashlib.sha256()
    for part in parts:
        digest.update(str(part).encode("utf-8", errors="replace"))
        digest.update(b"\x1f")
    return digest.hexdigest()[:32]


def _validate_timeout(timeout: float) -> float:
    try:
        value = float(timeout)
    except (TypeError, ValueError) as exc:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "receive timeout must be a number of seconds.",
            retryable=False,
        ) from exc
    if not math.isfinite(value) or value <= 0 or value > 300:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "receive timeout must be greater than 0 and at most 300 seconds.",
            retryable=False,
        )
    return value


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


async def _close_quietly(obj: Any, *names: str) -> None:
    if obj is None:
        return
    for name in names:
        method = getattr(obj, name, None)
        if method is None:
            continue
        try:
            await _maybe_await(method())
        except Exception:  # noqa: BLE001 - close is best effort
            logger.debug("stream trigger close failed for %s.%s", type(obj).__name__, name)
        return


def _record_get(record: Any, key: str, default: Any = None) -> Any:
    if isinstance(record, Mapping):
        return record.get(key, default)
    return getattr(record, key, default)


# ----------------------------------------------------------------------
# Adapter contract
# ----------------------------------------------------------------------


class StreamTriggerAdapter(ABC):
    """Runtime contract for a native stream/broker trigger.

    A worker owns one adapter instance per active trigger:

        adapter = get_stream_trigger_adapter("kafka_trigger")
        await adapter.validate_credentials(credentials)
        await adapter.connect(config, credentials)
        try:
            event = await adapter.receive(timeout=30)
            if event is not None:
                await deliver_to_workflow(event.as_trigger_item())
                await adapter.ack(event)
        finally:
            await adapter.close()

    ``receive`` returns ``None`` only when the timeout expires without an
    event.  Provider/credential failures raise :class:`ConnectorError`;
    they are never converted into a synthetic event.
    """

    trigger_key: str = ""
    display_name: str = "Stream Trigger"
    provider: str = ""
    credential_type: str = ""
    supports_durable_cursor: bool = False

    def __init__(self) -> None:
        self._connected = False
        self._config: dict[str, Any] = {}

    @property
    def is_connected(self) -> bool:
        return self._connected

    def _require_connected(self) -> None:
        if not self._connected:
            raise make_connector_error(
                ConnectorErrorCode.NOT_CONFIGURED,
                f"{self.display_name} is not connected; call connect() first.",
                retryable=False,
            )

    @abstractmethod
    async def validate_credentials(self, credentials: Mapping[str, Any] | None) -> dict[str, Any]:
        """Validate credential fields and return a secret-free summary."""

    @abstractmethod
    async def connect(
        self,
        config: Mapping[str, Any] | None,
        credentials: Mapping[str, Any] | None,
    ) -> None:
        """Validate config + credentials and open the provider subscription."""

    @abstractmethod
    async def receive(self, timeout: float = 30.0) -> StreamTriggerEvent | None:
        """Wait up to *timeout* seconds for one event; ``None`` on timeout."""

    @abstractmethod
    async def ack(self, event: StreamTriggerEvent, *, requeue: bool = False) -> StreamAckResult:
        """Acknowledge/commit one event (or explicitly report no support)."""

    @abstractmethod
    async def close(self) -> None:
        """Close the subscription and release the provider client."""

    @abstractmethod
    async def health_check(
        self,
        *,
        config: Mapping[str, Any] | None = None,
        credentials: Mapping[str, Any] | None = None,
    ) -> ConnectorHealthCheck:
        """Perform a real provider round-trip and report the result."""


# ----------------------------------------------------------------------
# PostgreSQL LISTEN/NOTIFY
# ----------------------------------------------------------------------

_PG_PREFIXES = (
    "postgresql+psycopg2://",
    "postgresql+psycopg://",
    "postgresql://",
    "postgres://",
)


def _require_pg_dsn(credentials: Mapping[str, Any] | None) -> str:
    dsn = _text(credentials, "dsn")
    if not dsn:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "postgres_trigger needs a 'postgres' credential with a connection string (dsn).",
            retryable=False,
        )
    lowered = dsn.lower()
    if lowered.startswith("postgresql+psycopg2://"):
        dsn = "postgresql://" + dsn[len("postgresql+psycopg2://"):]
    elif lowered.startswith("postgresql+psycopg://"):
        dsn = "postgresql://" + dsn[len("postgresql+psycopg://"):]
    elif lowered.startswith("postgres://"):
        dsn = "postgresql://" + dsn[len("postgres://"):]
    elif not lowered.startswith("postgresql://"):
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            (
                "postgres_trigger DSN must start with postgresql://, "
                "postgresql+psycopg://, postgresql+psycopg2:// or postgres://."
            ),
            retryable=False,
        )
    return dsn


def _pg_summary(dsn: str) -> dict[str, Any]:
    parsed = urlparse(dsn)
    database = parsed.path.lstrip("/") or ""
    return {
        "scheme": parsed.scheme,
        "host": parsed.hostname or "",
        "port": _parsed_port(parsed, 5432, "PostgreSQL"),
        "database": database,
        "has_password": bool(parsed.password),
    }


async def _psycopg_connect(dsn: str) -> Any:
    try:
        import psycopg
    except ImportError as exc:  # pragma: no cover - packaging guard
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "postgres_trigger requires the 'psycopg' package on this worker.",
            retryable=False,
        ) from exc
    return await psycopg.AsyncConnection.connect(dsn, autocommit=True)


def _pg_channel(config: Mapping[str, Any] | None) -> str:
    channel = str((config or {}).get("channel") or "").strip()
    if not channel:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "postgres_trigger requires a LISTEN channel in the node configuration.",
            retryable=False,
        )
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", channel):
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "postgres_trigger channel must be a plain PostgreSQL identifier "
            "(letters, digits, underscore; at most 63 characters).",
            retryable=False,
        )
    return channel


class PostgresStreamTriggerAdapter(StreamTriggerAdapter):
    """Real PostgreSQL ``LISTEN`` consumer.

    LISTEN/NOTIFY has no acknowledgement or replay cursor, so ``ack``
    returns ``acknowledged=False`` and ``durable_cursor`` is False on every
    event.  The notification is only delivered while the connection stays
    open; this is documented rather than hidden behind a fake ack.
    """

    trigger_key = "postgres_trigger"
    display_name = "PostgreSQL Trigger"
    provider = "postgresql"
    credential_type = "postgres"
    supports_durable_cursor = False

    def __init__(self, connector: Callable[[str], Awaitable[Any]] | None = None) -> None:
        super().__init__()
        self._connector = connector or _psycopg_connect

    async def validate_credentials(self, credentials: Mapping[str, Any] | None) -> dict[str, Any]:
        return _pg_summary(_require_pg_dsn(credentials))

    async def connect(
        self,
        config: Mapping[str, Any] | None,
        credentials: Mapping[str, Any] | None,
    ) -> None:
        dsn = _require_pg_dsn(credentials)
        channel = _pg_channel(config)
        try:
            from psycopg import sql
        except ImportError as exc:  # pragma: no cover - packaging guard
            raise _dependency_error(self, "psycopg") from exc
        try:
            connection = await self._connector(dsn)
            await connection.execute(
                sql.SQL("LISTEN {}").format(sql.Identifier(channel))
            )
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001 - surface broker failure
            raise _provider_error(self, "LISTEN", exc) from exc
        self._channel = channel
        self._connection = connection
        self._config = dict(config or {})
        self._connected = True

    async def receive(self, timeout: float = 30.0) -> StreamTriggerEvent | None:
        self._require_connected()
        timeout = _validate_timeout(timeout)
        connection = self._connection
        assert connection is not None
        generator = connection.notifies(timeout=timeout)
        try:
            notify = await asyncio.wait_for(
                anext(generator),
                timeout=timeout + 1.0,
            )
        except (asyncio.TimeoutError, StopAsyncIteration):
            return None
        except Exception as exc:  # noqa: BLE001 - surface connection failure
            raise _provider_error(self, "LISTEN receive", exc) from exc
        finally:
            # psycopg holds the connection lock for the lifetime of the
            # notifies() generator; not closing it would deadlock the next
            # receive() on the same connection.
            with contextlib.suppress(Exception):
                await generator.aclose()

        channel = str(getattr(notify, "channel", self._channel))
        payload = getattr(notify, "payload", None)
        pid = getattr(notify, "pid", None)
        return StreamTriggerEvent(
            trigger_key=self.trigger_key,
            provider=self.provider,
            stream=channel,
            event_id=f"pg:{channel}:{pid}:{_content_id(payload)}",
            payload=_decode_payload(payload),
            metadata={
                "channel": channel,
                "backend_pid": pid,
                "notification": str(payload) if payload is not None else None,
            },
            ack_id=f"pg-{uuid.uuid4().hex[:12]}",
            durable_cursor=False,
            received_at=_now_iso(),
        )

    async def ack(self, event: StreamTriggerEvent, *, requeue: bool = False) -> StreamAckResult:
        if event.trigger_key != self.trigger_key:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Event does not belong to this postgres_trigger adapter.",
                retryable=False,
            )
        return StreamAckResult(
            ack_id=event.ack_id or "",
            acknowledged=False,
            durable=False,
            detail=(
                "PostgreSQL LISTEN/NOTIFY has no acknowledgement or replay "
                "cursor; the event cannot be committed or redelivered."
            ),
        )

    async def close(self) -> None:
        connection = getattr(self, "_connection", None)
        self._connection = None
        self._connected = False
        await _close_quietly(connection, "close", "aclose")

    async def health_check(
        self,
        *,
        config: Mapping[str, Any] | None = None,
        credentials: Mapping[str, Any] | None = None,
    ) -> ConnectorHealthCheck:
        started = time.perf_counter()
        connection = None
        try:
            dsn = _require_pg_dsn(credentials)
            connection = await self._connector(dsn)
            await connection.execute("SELECT 1")
            return ConnectorHealthCheck(
                healthy=True,
                message="PostgreSQL LISTEN connection verified.",
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
        except Exception as exc:  # noqa: BLE001 - health is a report
            return ConnectorHealthCheck(
                healthy=False,
                message=f"PostgreSQL trigger connection failed: {_safe_exc(exc)}",
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
        finally:
            await _close_quietly(connection, "close", "aclose")


# ----------------------------------------------------------------------
# Redis pub/sub
# ----------------------------------------------------------------------


def _require_redis_url(credentials: Mapping[str, Any] | None) -> tuple[str, str]:
    uri = _text(credentials, "uri")
    source = "credential"
    if not uri:
        try:
            from app.config import get_settings

            uri = str(get_settings().redis_url or "").strip()
            source = "settings"
        except Exception:  # noqa: BLE001 - settings are optional for this path
            uri = ""
    if not uri:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "redis_trigger needs a 'redis' credential with a uri (or REDIS_URL configured).",
            retryable=False,
        )
    parsed = urlparse(uri)
    if parsed.scheme.lower() not in ("redis", "rediss"):
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "redis_trigger credential uri must start with redis:// or rediss://.",
            retryable=False,
        )
    if not parsed.hostname:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "redis_trigger credential uri is missing a host.",
            retryable=False,
        )
    return uri, source


def _redis_channel(config: Mapping[str, Any] | None) -> str:
    channel = str((config or {}).get("channel") or "").strip()
    if not channel:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "redis_trigger requires a pub/sub channel in the node configuration.",
            retryable=False,
        )
    if len(channel) > 256 or any(ord(ch) < 32 or ch.isspace() for ch in channel):
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "redis_trigger channel must be 1-256 characters without whitespace or control characters.",
            retryable=False,
        )
    return channel


def _redis_from_url(url: str) -> Any:
    try:
        import redis.asyncio as redis_asyncio
    except ImportError as exc:  # pragma: no cover - packaging guard
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "redis_trigger requires the 'redis' package on this worker.",
            retryable=False,
        ) from exc
    return redis_asyncio.from_url(url, decode_responses=False)


class RedisStreamTriggerAdapter(StreamTriggerAdapter):
    """Real Redis pub/sub subscriber.

    Pub/sub is fire-and-forget: there is no acknowledgement or replay for a
    consumed message, so ``ack`` reports that explicitly.
    """

    trigger_key = "redis_trigger"
    display_name = "Redis Trigger"
    provider = "redis"
    credential_type = "redis"
    supports_durable_cursor = False

    def __init__(self, client_factory: Callable[[str], Any] | None = None) -> None:
        super().__init__()
        self._client_factory = client_factory or _redis_from_url

    async def validate_credentials(self, credentials: Mapping[str, Any] | None) -> dict[str, Any]:
        uri, source = _require_redis_url(credentials)
        parsed = urlparse(uri)
        return {
            "scheme": parsed.scheme,
            "host": parsed.hostname or "",
            "port": _parsed_port(parsed, 6379, "Redis"),
            "database": (parsed.path.lstrip("/") or "0"),
            "tls": parsed.scheme.lower() == "rediss",
            "has_password": bool(parsed.password),
            "source": source,
        }

    async def connect(
        self,
        config: Mapping[str, Any] | None,
        credentials: Mapping[str, Any] | None,
    ) -> None:
        uri, _ = _require_redis_url(credentials)
        channel = _redis_channel(config)
        client = None
        pubsub = None
        try:
            client = self._client_factory(uri)
            client = await _maybe_await(client)
            pubsub = client.pubsub()
            pubsub = await _maybe_await(pubsub)
            await _maybe_await(pubsub.subscribe(channel))
        except ConnectorError:
            await _close_quietly(pubsub, "aclose", "close")
            await _close_quietly(client, "aclose", "close")
            raise
        except Exception as exc:  # noqa: BLE001 - surface broker failure
            await _close_quietly(pubsub, "aclose", "close")
            await _close_quietly(client, "aclose", "close")
            raise _provider_error(self, "SUBSCRIBE", exc) from exc
        self._channel = channel
        self._client = client
        self._pubsub = pubsub
        self._config = dict(config or {})
        self._connected = True

    async def receive(self, timeout: float = 30.0) -> StreamTriggerEvent | None:
        self._require_connected()
        timeout = _validate_timeout(timeout)
        pubsub = self._pubsub
        assert pubsub is not None
        try:
            message = await asyncio.wait_for(
                _maybe_await(
                    pubsub.get_message(
                        ignore_subscribe_messages=True,
                        timeout=timeout,
                    )
                ),
                timeout=timeout + 1.0,
            )
        except asyncio.TimeoutError:
            return None
        except Exception as exc:  # noqa: BLE001 - surface broker failure
            raise _provider_error(self, "pub/sub receive", exc) from exc
        if not message:
            return None
        data = message.get("data") if isinstance(message, Mapping) else getattr(message, "data", None)
        raw_channel = (
            message.get("channel") if isinstance(message, Mapping) else getattr(message, "channel", "")
        )
        channel = str(_header_text(raw_channel) or self._channel)
        raw_pattern = message.get("pattern") if isinstance(message, Mapping) else getattr(message, "pattern", None)
        pattern = _header_text(raw_pattern) if raw_pattern else None
        raw_type = message.get("type") if isinstance(message, Mapping) else getattr(message, "type", None)
        return StreamTriggerEvent(
            trigger_key=self.trigger_key,
            provider=self.provider,
            stream=channel,
            event_id=f"redis:{channel}:{_content_id(data)}",
            payload=_decode_payload(data),
            metadata={
                "channel": channel,
                "pattern": pattern,
                "redis_message_type": _header_text(raw_type),
            },
            ack_id=f"redis-{uuid.uuid4().hex[:12]}",
            durable_cursor=False,
            received_at=_now_iso(),
        )

    async def ack(self, event: StreamTriggerEvent, *, requeue: bool = False) -> StreamAckResult:
        if event.trigger_key != self.trigger_key:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Event does not belong to this redis_trigger adapter.",
                retryable=False,
            )
        return StreamAckResult(
            ack_id=event.ack_id or "",
            acknowledged=False,
            durable=False,
            detail=(
                "Redis pub/sub has no acknowledgement or replay cursor; a "
                "consumed message cannot be committed or redelivered."
            ),
        )

    async def close(self) -> None:
        pubsub = getattr(self, "_pubsub", None)
        client = getattr(self, "_client", None)
        channel = getattr(self, "_channel", "")
        self._pubsub = None
        self._client = None
        self._connected = False
        if pubsub is not None and channel:
            with contextlib.suppress(Exception):
                await _maybe_await(pubsub.unsubscribe(channel))
        await _close_quietly(pubsub, "aclose", "close")
        await _close_quietly(client, "aclose", "close")

    async def health_check(
        self,
        *,
        config: Mapping[str, Any] | None = None,
        credentials: Mapping[str, Any] | None = None,
    ) -> ConnectorHealthCheck:
        started = time.perf_counter()
        client = None
        try:
            uri, _ = _require_redis_url(credentials)
            client = self._client_factory(uri)
            client = await _maybe_await(client)
            pong = await _maybe_await(client.ping())
            if pong is False:
                raise RuntimeError("Redis PING returned false")
            return ConnectorHealthCheck(
                healthy=True,
                message="Redis pub/sub connection verified.",
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
        except Exception as exc:  # noqa: BLE001 - health is a report
            return ConnectorHealthCheck(
                healthy=False,
                message=f"Redis trigger connection failed: {_safe_exc(exc)}",
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
        finally:
            await _close_quietly(client, "aclose", "close")


# ----------------------------------------------------------------------
# AMQP 0-9-1 (RabbitMQ) and AMQP aliases
# ----------------------------------------------------------------------


def _amqp_credentials(credentials: Mapping[str, Any] | None) -> dict[str, Any]:
    host = _text(credentials, "host")
    if not host:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            (
                "AMQP trigger needs a 'rabbitmq' credential with 'host' "
                "(optional port, vhost, username, password and ssl)."
            ),
            retryable=False,
        )
    if "://" in host or "/" in host:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "AMQP credential 'host' must be a hostname, not a URL or path.",
            retryable=False,
        )
    ssl_enabled = _bool(credentials, "ssl")
    default_port = 5671 if ssl_enabled else 5672
    port = _int(credentials, "port", default_port)
    if not 1 <= port <= 65535:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "AMQP credential 'port' must be between 1 and 65535.",
            retryable=False,
        )
    vhost = str((credentials or {}).get("vhost") or "/").strip() or "/"
    return {
        "host": host,
        "port": port,
        "vhost": vhost,
        "username": str((credentials or {}).get("username") or "guest"),
        "password": str((credentials or {}).get("password") or "guest"),
        "ssl": ssl_enabled,
    }


def _amqp_summary(credentials: Mapping[str, Any] | None) -> dict[str, Any]:
    shape = _amqp_credentials(credentials)
    return {
        "host": shape["host"],
        "port": shape["port"],
        "vhost": shape["vhost"],
        "username": shape["username"],
        "ssl": shape["ssl"],
        "has_password": bool(shape["password"]),
    }


async def _aio_pika_connect(**kwargs: Any) -> Any:
    try:
        import aio_pika
    except ImportError as exc:  # pragma: no cover - packaging guard
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "AMQP trigger requires the 'aio-pika' package on this worker.",
            retryable=False,
        ) from exc
    return await aio_pika.connect_robust(**kwargs)


def _amqp_queue_config(config: Mapping[str, Any] | None) -> dict[str, Any]:
    raw = dict(config or {})
    queue = str(raw.get("queue") or "").strip()
    if not queue:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "AMQP trigger requires a queue in the node configuration.",
            retryable=False,
        )
    if len(queue) > 255:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "AMQP queue name must be at most 255 characters.",
            retryable=False,
        )
    exchange = str(raw.get("exchange") or "").strip()
    routing_key = str(raw.get("routing_key") or "").strip()
    try:
        prefetch = int(raw.get("prefetch") or 1)
    except (TypeError, ValueError) as exc:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "AMQP prefetch must be an integer.",
            retryable=False,
        ) from exc
    if not 1 <= prefetch <= 1000:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "AMQP prefetch must be between 1 and 1000.",
            retryable=False,
        )
    return {
        "queue": queue,
        "exchange": exchange,
        "routing_key": routing_key,
        "declare_queue": bool(raw.get("declare_queue", True)),
        "durable": bool(raw.get("durable", True)),
        "prefetch": prefetch,
        "requeue_on_failure": bool(raw.get("requeue_on_failure", True)),
    }


class AmqpStreamTriggerAdapter(StreamTriggerAdapter):
    """Real AMQP 0-9-1 consumer backed by aio-pika.

    This is the protocol spoken by RabbitMQ (and the ``amqp_trigger``
    alias).  AMQP 1.0-only brokers are not served by aio-pika; the
    integration must not point this adapter at one.

    Acknowledgement is manual by default.  A message stays unacked until
    :meth:`ack` commits it; closing the connection with unacked messages
    makes the broker requeue them.  That is the durable cursor contract
    this adapter exposes.
    """

    trigger_key = "amqp_trigger"
    display_name = "AMQP Trigger"
    provider = "amqp"
    credential_type = "rabbitmq"
    supports_durable_cursor = True

    def __init__(self, connection_factory: Callable[..., Awaitable[Any]] | None = None) -> None:
        super().__init__()
        self._connection_factory = connection_factory or _aio_pika_connect

    async def validate_credentials(self, credentials: Mapping[str, Any] | None) -> dict[str, Any]:
        return _amqp_summary(credentials)

    async def connect(
        self,
        config: Mapping[str, Any] | None,
        credentials: Mapping[str, Any] | None,
    ) -> None:
        shape = _amqp_credentials(credentials)
        queue_config = _amqp_queue_config(config)
        connection = None
        channel = None
        try:
            connection = await self._connection_factory(
                host=shape["host"],
                port=shape["port"],
                login=shape["username"],
                password=shape["password"],
                virtualhost=shape["vhost"],
                ssl=shape["ssl"],
            )
            channel = await connection.channel()
            await channel.set_qos(prefetch_count=queue_config["prefetch"])
            if queue_config["declare_queue"]:
                queue = await channel.declare_queue(
                    queue_config["queue"],
                    durable=queue_config["durable"],
                )
            else:
                queue = await channel.get_queue(queue_config["queue"])
            if queue_config["exchange"]:
                exchange = await channel.get_exchange(queue_config["exchange"])
                await queue.bind(exchange, routing_key=queue_config["routing_key"])
        except ConnectorError:
            await _close_quietly(channel, "close")
            await _close_quietly(connection, "close")
            raise
        except Exception as exc:  # noqa: BLE001 - surface broker failure
            await _close_quietly(channel, "close")
            await _close_quietly(connection, "close")
            raise _provider_error(self, "consumer setup", exc) from exc

        self._connection = connection
        self._channel = channel
        self._queue = queue
        self._queue_config = queue_config
        self._config = dict(config or {})
        self._inbox: asyncio.Queue[Any] = asyncio.Queue()
        self._pending: dict[str, Any] = {}
        self._consumer_error: BaseException | None = None
        self._consumer_task = asyncio.create_task(
            self._consume_loop(queue),
            name=f"{self.trigger_key}-consumer",
        )
        self._connected = True

    async def _consume_loop(self, queue: Any) -> None:
        iterator = None
        try:
            iterator = queue.iterator()
            iterator = await _maybe_await(iterator)
            async for message in iterator:
                await self._inbox.put(message)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - recorded and raised by receive()
            self._consumer_error = exc
            logger.warning("%s consumer loop stopped: %s", self.trigger_key, _safe_exc(exc))
        finally:
            if iterator is not None:
                closer = getattr(iterator, "aclose", None)
                if closer is not None:
                    with contextlib.suppress(Exception):
                        await _maybe_await(closer())

    def _raise_if_consumer_failed(self) -> None:
        if self._consumer_error is not None:
            raise _provider_error(self, "consumer", self._consumer_error)
        task = getattr(self, "_consumer_task", None)
        if task is not None and task.done() and not task.cancelled():
            exc = task.exception()
            if exc is not None:
                raise _provider_error(self, "consumer", exc)

    async def receive(self, timeout: float = 30.0) -> StreamTriggerEvent | None:
        self._require_connected()
        timeout = _validate_timeout(timeout)
        self._raise_if_consumer_failed()
        try:
            message = await asyncio.wait_for(self._inbox.get(), timeout=timeout)
        except asyncio.TimeoutError:
            self._raise_if_consumer_failed()
            return None

        body = _record_get(message, "body", b"")
        headers = _headers_dict(_record_get(message, "headers", {}))
        delivery_tag = _record_get(message, "delivery_tag")
        message_id = _record_get(message, "message_id")
        routing_key = str(_record_get(message, "routing_key", "") or "")
        exchange = _record_get(message, "exchange", "")
        exchange_name = getattr(exchange, "name", exchange) or ""
        ack_id = f"amqp-{uuid.uuid4().hex[:12]}"
        self._pending[ack_id] = message
        return StreamTriggerEvent(
            trigger_key=self.trigger_key,
            provider=self.provider,
            stream=str(self._queue_config["queue"]),
            event_id=str(message_id or f"amqp:{self._queue_config['queue']}:{delivery_tag}"),
            payload=_decode_payload(body),
            metadata={
                "headers": headers,
                "routing_key": routing_key,
                "exchange": str(exchange_name),
                "message_id": message_id,
                "correlation_id": _record_get(message, "correlation_id"),
                "content_type": _record_get(message, "content_type"),
                "delivery_tag": delivery_tag,
                "redelivered": bool(_record_get(message, "redelivered", False)),
            },
            ack_id=ack_id,
            durable_cursor=True,
            received_at=_now_iso(),
        )

    async def ack(self, event: StreamTriggerEvent, *, requeue: bool = False) -> StreamAckResult:
        if event.trigger_key != self.trigger_key:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Event does not belong to this {self.trigger_key} adapter.",
                retryable=False,
            )
        ack_id = event.ack_id or ""
        message = self._pending.pop(ack_id, None)
        if message is None:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Unknown or already acknowledged AMQP delivery.",
                retryable=False,
            )
        try:
            if requeue:
                if not self._queue_config.get("requeue_on_failure", True):
                    await _maybe_await(message.reject(requeue=False))
                    return StreamAckResult(
                        ack_id=ack_id,
                        acknowledged=False,
                        durable=True,
                        detail="Message rejected without requeue (requeue_on_failure=false).",
                    )
                await _maybe_await(message.nack(requeue=True))
                return StreamAckResult(
                    ack_id=ack_id,
                    acknowledged=False,
                    durable=True,
                    detail="Message negatively acknowledged and requeued for redelivery.",
                )
            await _maybe_await(message.ack())
            return StreamAckResult(
                ack_id=ack_id,
                acknowledged=True,
                durable=True,
                detail="AMQP delivery acknowledged; broker will not redeliver this message.",
            )
        except Exception as exc:  # noqa: BLE001 - surface broker failure
            raise _provider_error(self, "acknowledgement", exc) from exc

    async def close(self) -> None:
        task = getattr(self, "_consumer_task", None)
        self._consumer_task = None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        pending = getattr(self, "_pending", {})
        for message in list(pending.values()):
            with contextlib.suppress(Exception):
                await _maybe_await(message.nack(requeue=True))
        pending.clear()
        channel = getattr(self, "_channel", None)
        connection = getattr(self, "_connection", None)
        self._channel = None
        self._connection = None
        self._queue = None
        self._connected = False
        await _close_quietly(channel, "close")
        await _close_quietly(connection, "close")

    async def health_check(
        self,
        *,
        config: Mapping[str, Any] | None = None,
        credentials: Mapping[str, Any] | None = None,
    ) -> ConnectorHealthCheck:
        started = time.perf_counter()
        connection = None
        channel = None
        try:
            shape = _amqp_credentials(credentials)
            queue = str((config or {}).get("queue") or "").strip()
            connection = await self._connection_factory(
                host=shape["host"],
                port=shape["port"],
                login=shape["username"],
                password=shape["password"],
                virtualhost=shape["vhost"],
                ssl=shape["ssl"],
            )
            channel = await connection.channel()
            if queue:
                if bool((config or {}).get("declare_queue", True)):
                    await channel.declare_queue(
                        queue,
                        durable=bool((config or {}).get("durable", True)),
                    )
                else:
                    await channel.get_queue(queue)
            return ConnectorHealthCheck(
                healthy=True,
                message="AMQP broker connection verified.",
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
        except Exception as exc:  # noqa: BLE001 - health is a report
            return ConnectorHealthCheck(
                healthy=False,
                message=f"AMQP trigger connection failed: {_safe_exc(exc)}",
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
        finally:
            await _close_quietly(channel, "close")
            await _close_quietly(connection, "close")


class RabbitMQStreamTriggerAdapter(AmqpStreamTriggerAdapter):
    """RabbitMQ-named alias of the AMQP 0-9-1 consumer."""

    trigger_key = "rabbit_m_q_trigger"
    display_name = "RabbitMQ Trigger"
    provider = "rabbitmq"


# ----------------------------------------------------------------------
# MQTT
# ----------------------------------------------------------------------


def _mqtt_broker(credentials: Mapping[str, Any] | None) -> dict[str, Any]:
    raw = _text(credentials, "broker_url")
    if not raw:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "mqtt_trigger needs an 'mqtt' credential with 'broker_url'.",
            retryable=False,
        )
    candidate = raw if "://" in raw else f"mqtt://{raw}"
    parsed = urlparse(candidate)
    scheme = parsed.scheme.lower()
    if scheme not in ("mqtt", "mqtts", "ssl", "tls"):
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "mqtt_trigger broker_url must use mqtt://, mqtts://, ssl:// or tls://.",
            retryable=False,
        )
    host = parsed.hostname or ""
    if not host:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "mqtt_trigger broker_url is missing a host.",
            retryable=False,
        )
    tls_enabled = scheme in ("mqtts", "ssl", "tls") or _bool(credentials, "use_tls")
    default_port = 8883 if tls_enabled else 1883
    credential_port = _int(credentials, "port", 0)
    port = credential_port or _parsed_port(parsed, default_port, "MQTT")
    if not 1 <= port <= 65535:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "MQTT credential 'port' must be between 1 and 65535.",
            retryable=False,
        )
    return {
        "host": host,
        "port": port,
        "tls": tls_enabled,
        "username": str((credentials or {}).get("username") or unquote(parsed.username or "")),
        "password": str((credentials or {}).get("password") or unquote(parsed.password or "")),
        "client_id": str((credentials or {}).get("client_id") or "").strip(),
    }


def _mqtt_summary(credentials: Mapping[str, Any] | None) -> dict[str, Any]:
    shape = _mqtt_broker(credentials)
    return {
        "host": shape["host"],
        "port": shape["port"],
        "tls": shape["tls"],
        "client_id": shape["client_id"],
        "has_username": bool(shape["username"]),
        "has_password": bool(shape["password"]),
    }


def _aiomqtt_client(**kwargs: Any) -> Any:
    try:
        import aiomqtt
    except ImportError as exc:  # pragma: no cover - packaging guard
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "mqtt_trigger requires the 'aiomqtt' (and paho-mqtt) packages on this worker.",
            retryable=False,
        ) from exc
    return aiomqtt.Client(**kwargs)


def _mqtt_config(config: Mapping[str, Any] | None) -> dict[str, Any]:
    topic = str((config or {}).get("topic") or "").strip()
    if not topic:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "mqtt_trigger requires a topic in the node configuration.",
            retryable=False,
        )
    if len(topic) > 1024 or "\x00" in topic:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "mqtt_trigger topic must be at most 1024 characters and contain no NUL byte.",
            retryable=False,
        )
    try:
        qos = int((config or {}).get("qos", 1))
    except (TypeError, ValueError) as exc:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "mqtt_trigger qos must be 0, 1 or 2.",
            retryable=False,
        ) from exc
    if qos not in (0, 1, 2):
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "mqtt_trigger qos must be 0, 1 or 2.",
            retryable=False,
        )
    return {"topic": topic, "qos": qos}


class MqttStreamTriggerAdapter(StreamTriggerAdapter):
    """Real MQTT subscription backed by aiomqtt.

    aiomqtt acknowledges QoS 1/2 messages at the protocol level when they
    are handed to the application.  MQTT has no offset/replay cursor, so
    ``ack`` reports ``durable=False`` even when the QoS handshake occurred.
    """

    trigger_key = "mqtt_trigger"
    display_name = "MQTT Trigger"
    provider = "mqtt"
    credential_type = "mqtt"
    supports_durable_cursor = False

    def __init__(self, client_factory: Callable[..., Any] | None = None) -> None:
        super().__init__()
        self._client_factory = client_factory or _aiomqtt_client

    async def validate_credentials(self, credentials: Mapping[str, Any] | None) -> dict[str, Any]:
        return _mqtt_summary(credentials)

    async def connect(
        self,
        config: Mapping[str, Any] | None,
        credentials: Mapping[str, Any] | None,
    ) -> None:
        shape = _mqtt_broker(credentials)
        mqtt_config = _mqtt_config(config)
        identifier = shape["client_id"] or f"flowsmith-{self.trigger_key}-{uuid.uuid4().hex[:10]}"
        stack = contextlib.AsyncExitStack()
        try:
            client_cm = self._client_factory(
                hostname=shape["host"],
                port=shape["port"],
                username=shape["username"] or None,
                password=shape["password"] or None,
                identifier=identifier,
                tls_context=ssl.create_default_context() if shape["tls"] else None,
            )
            client_cm = await _maybe_await(client_cm)
            client = await stack.enter_async_context(client_cm)
            await _maybe_await(client.subscribe(mqtt_config["topic"], qos=mqtt_config["qos"]))
        except ConnectorError:
            await stack.aclose()
            raise
        except Exception as exc:  # noqa: BLE001 - surface broker failure
            await stack.aclose()
            raise _provider_error(self, "CONNECT/SUBSCRIBE", exc) from exc

        self._stack = stack
        self._client = client
        self._messages = client.messages.__aiter__()
        self._mqtt_config = mqtt_config
        self._config = dict(config or {})
        self._connected = True

    async def receive(self, timeout: float = 30.0) -> StreamTriggerEvent | None:
        self._require_connected()
        timeout = _validate_timeout(timeout)
        messages = self._messages
        assert messages is not None
        try:
            message = await asyncio.wait_for(anext(messages), timeout=timeout)
        except asyncio.TimeoutError:
            return None
        except StopAsyncIteration as exc:
            raise make_connector_error(
                ConnectorErrorCode.PROVIDER_ERROR,
                "MQTT broker disconnected while waiting for a message.",
                retryable=True,
            ) from exc
        except Exception as exc:  # noqa: BLE001 - surface broker failure
            raise _provider_error(self, "message receive", exc) from exc

        topic = str(getattr(message, "topic", self._mqtt_config["topic"]))
        qos = int(getattr(message, "qos", self._mqtt_config["qos"]) or 0)
        retain = bool(getattr(message, "retain", False))
        mid = getattr(message, "mid", None)
        return StreamTriggerEvent(
            trigger_key=self.trigger_key,
            provider=self.provider,
            stream=topic,
            event_id=f"mqtt:{topic}:{mid if mid is not None else _content_id(getattr(message, 'payload', b''))}",
            payload=_decode_payload(getattr(message, "payload", None)),
            metadata={
                "topic": topic,
                "qos": qos,
                "retained": retain,
                "mid": mid,
            },
            ack_id=f"mqtt-{uuid.uuid4().hex[:12]}",
            durable_cursor=False,
            received_at=_now_iso(),
        )

    async def ack(self, event: StreamTriggerEvent, *, requeue: bool = False) -> StreamAckResult:
        if event.trigger_key != self.trigger_key:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Event does not belong to this mqtt_trigger adapter.",
                retryable=False,
            )
        qos = int(event.metadata.get("qos") or 0)
        if qos > 0:
            detail = (
                "MQTT QoS handshake acknowledged by the client library; MQTT has "
                "no offset/replay cursor, so this is not a durable application ack."
            )
        else:
            detail = (
                "MQTT QoS 0 has no acknowledgement; MQTT has no replay cursor."
            )
        return StreamAckResult(
            ack_id=event.ack_id or "",
            acknowledged=qos > 0,
            durable=False,
            detail=detail,
        )

    async def close(self) -> None:
        stack = getattr(self, "_stack", None)
        client = getattr(self, "_client", None)
        topic = getattr(self, "_mqtt_config", {}).get("topic")
        self._stack = None
        self._client = None
        self._messages = None
        self._connected = False
        if client is not None and topic:
            with contextlib.suppress(Exception):
                await _maybe_await(client.unsubscribe(topic))
        if stack is not None:
            with contextlib.suppress(Exception):
                await stack.aclose()

    async def health_check(
        self,
        *,
        config: Mapping[str, Any] | None = None,
        credentials: Mapping[str, Any] | None = None,
    ) -> ConnectorHealthCheck:
        started = time.perf_counter()
        stack = contextlib.AsyncExitStack()
        try:
            shape = _mqtt_broker(credentials)
            identifier = shape["client_id"] or f"flowsmith-health-{uuid.uuid4().hex[:10]}"
            client_cm = self._client_factory(
                hostname=shape["host"],
                port=shape["port"],
                username=shape["username"] or None,
                password=shape["password"] or None,
                identifier=identifier,
                tls_context=ssl.create_default_context() if shape["tls"] else None,
            )
            client_cm = await _maybe_await(client_cm)
            await stack.enter_async_context(client_cm)
            return ConnectorHealthCheck(
                healthy=True,
                message="MQTT broker connection verified.",
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
        except Exception as exc:  # noqa: BLE001 - health is a report
            return ConnectorHealthCheck(
                healthy=False,
                message=f"MQTT trigger connection failed: {_safe_exc(exc)}",
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
        finally:
            with contextlib.suppress(Exception):
                await stack.aclose()


# ----------------------------------------------------------------------
# Kafka
# ----------------------------------------------------------------------


def _kafka_credentials(credentials: Mapping[str, Any] | None) -> dict[str, Any]:
    bootstrap = _text(credentials, "bootstrap_servers")
    if not bootstrap:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "kafka_trigger needs a 'kafka' credential with 'bootstrap_servers'.",
            retryable=False,
        )
    if "://" in bootstrap:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "kafka_trigger bootstrap_servers must be host:port values, not a URL.",
            retryable=False,
        )
    protocol = str((credentials or {}).get("security_protocol") or "PLAINTEXT").upper()
    if protocol not in ("PLAINTEXT", "SSL", "SASL_PLAINTEXT", "SASL_SSL"):
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            (
                "kafka_trigger security_protocol must be PLAINTEXT, SSL, "
                "SASL_PLAINTEXT or SASL_SSL."
            ),
            retryable=False,
        )
    shape: dict[str, Any] = {
        "bootstrap_servers": bootstrap,
        "client_id": str((credentials or {}).get("client_id") or "flowsmith"),
        "security_protocol": protocol,
        "sasl_mechanism": str((credentials or {}).get("sasl_mechanism") or "PLAIN"),
        "sasl_plain_username": str((credentials or {}).get("sasl_username") or ""),
        "sasl_plain_password": str((credentials or {}).get("sasl_password") or ""),
        "ssl_ca_pem": str((credentials or {}).get("ssl_ca_pem") or ""),
    }
    kwargs: dict[str, Any] = {
        "bootstrap_servers": shape["bootstrap_servers"],
        "client_id": shape["client_id"],
        "security_protocol": shape["security_protocol"],
        "request_timeout_ms": 15000,
    }
    if protocol.startswith("SASL"):
        kwargs["sasl_mechanism"] = shape["sasl_mechanism"]
        kwargs["sasl_plain_username"] = shape["sasl_plain_username"] or None
        kwargs["sasl_plain_password"] = shape["sasl_plain_password"] or None
    if protocol in ("SSL", "SASL_SSL") and shape["ssl_ca_pem"]:
        try:
            kwargs["ssl_context"] = ssl.create_default_context(cadata=shape["ssl_ca_pem"])
        except Exception as exc:  # noqa: BLE001 - invalid CA is a config error
            raise make_connector_error(
                ConnectorErrorCode.NOT_CONFIGURED,
                "kafka_trigger ssl_ca_pem is not a valid PEM CA certificate.",
                retryable=False,
            ) from exc
    shape["client_kwargs"] = kwargs
    return shape


def _kafka_summary(credentials: Mapping[str, Any] | None) -> dict[str, Any]:
    shape = _kafka_credentials(credentials)
    return {
        "bootstrap_servers": shape["bootstrap_servers"],
        "client_id": shape["client_id"],
        "security_protocol": shape["security_protocol"],
        "has_sasl_username": bool(shape["sasl_plain_username"]),
        "has_sasl_password": bool(shape["sasl_plain_password"]),
        "has_ssl_ca": bool(shape["ssl_ca_pem"]),
    }


def _aiokafka_consumer(topic: str, **kwargs: Any) -> Any:
    try:
        from aiokafka import AIOKafkaConsumer
    except ImportError as exc:  # pragma: no cover - packaging guard
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "kafka_trigger requires the 'aiokafka' package on this worker.",
            retryable=False,
        ) from exc
    return AIOKafkaConsumer(topic, **kwargs)


def _aiokafka_admin(**kwargs: Any) -> Any:
    try:
        from aiokafka.admin import AIOKafkaAdminClient
    except ImportError as exc:  # pragma: no cover - packaging guard
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "kafka_trigger requires the 'aiokafka' package on this worker.",
            retryable=False,
        ) from exc
    return AIOKafkaAdminClient(**kwargs)


def _kafka_config(config: Mapping[str, Any] | None) -> dict[str, Any]:
    raw = dict(config or {})
    topic = str(raw.get("topic") or "").strip()
    if not topic:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "kafka_trigger requires a topic in the node configuration.",
            retryable=False,
        )
    group_id = str(raw.get("group_id") or "").strip()
    if not group_id:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "kafka_trigger requires a stable consumer group_id so offsets are durable.",
            retryable=False,
        )
    offset_reset = str(raw.get("auto_offset_reset") or "latest").lower()
    if offset_reset not in ("earliest", "latest"):
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "kafka_trigger auto_offset_reset must be 'earliest' or 'latest'.",
            retryable=False,
        )
    return {
        "topic": topic,
        "group_id": group_id,
        "auto_offset_reset": offset_reset,
    }


class KafkaStreamTriggerAdapter(StreamTriggerAdapter):
    """Real Kafka consumer-group trigger backed by aiokafka.

    Auto-commit is disabled.  ``ack`` commits the consumer position, so a
    crash before acknowledgement replays the record from the committed
    offset.  ``max_records=1`` bounds a single ``receive`` to one record.
    """

    trigger_key = "kafka_trigger"
    display_name = "Kafka Trigger"
    provider = "kafka"
    credential_type = "kafka"
    supports_durable_cursor = True

    def __init__(
        self,
        consumer_factory: Callable[..., Any] | None = None,
        admin_factory: Callable[..., Any] | None = None,
    ) -> None:
        super().__init__()
        self._consumer_factory = consumer_factory or _aiokafka_consumer
        self._admin_factory = admin_factory or _aiokafka_admin

    async def validate_credentials(self, credentials: Mapping[str, Any] | None) -> dict[str, Any]:
        return _kafka_summary(credentials)

    async def connect(
        self,
        config: Mapping[str, Any] | None,
        credentials: Mapping[str, Any] | None,
    ) -> None:
        shape = _kafka_credentials(credentials)
        kafka_config = _kafka_config(config)
        kwargs = dict(shape["client_kwargs"])
        kwargs.update(
            group_id=kafka_config["group_id"],
            auto_offset_reset=kafka_config["auto_offset_reset"],
            enable_auto_commit=False,
            max_poll_records=1,
        )
        consumer = None
        try:
            consumer = self._consumer_factory(kafka_config["topic"], **kwargs)
            consumer = await _maybe_await(consumer)
            await _maybe_await(consumer.start())
        except ConnectorError:
            await _close_quietly(consumer, "stop")
            raise
        except Exception as exc:  # noqa: BLE001 - surface broker failure
            await _close_quietly(consumer, "stop")
            raise _provider_error(self, "consumer start", exc) from exc
        self._consumer = consumer
        self._kafka_config = kafka_config
        self._pending: dict[str, Any] = {}
        self._config = dict(config or {})
        self._connected = True

    async def receive(self, timeout: float = 30.0) -> StreamTriggerEvent | None:
        self._require_connected()
        timeout = _validate_timeout(timeout)
        consumer = self._consumer
        assert consumer is not None
        try:
            batches = await asyncio.wait_for(
                _maybe_await(
                    consumer.getmany(
                        timeout_ms=int(timeout * 1000),
                        max_records=1,
                    )
                ),
                timeout=timeout + 2.0,
            )
        except asyncio.TimeoutError:
            return None
        except Exception as exc:  # noqa: BLE001 - surface broker failure
            raise _provider_error(self, "consume", exc) from exc

        records: list[Any] = []
        for batch in (batches or {}).values():
            records.extend(list(batch or []))
        if not records:
            return None
        record = records[0]
        ack_id = f"kafka-{uuid.uuid4().hex[:12]}"
        self._pending[ack_id] = record
        topic = str(_record_get(record, "topic", self._kafka_config["topic"]))
        partition = _record_get(record, "partition", 0)
        offset = _record_get(record, "offset", 0)
        return StreamTriggerEvent(
            trigger_key=self.trigger_key,
            provider=self.provider,
            stream=topic,
            event_id=f"kafka:{topic}:{partition}:{offset}",
            payload=_decode_payload(_record_get(record, "value")),
            metadata={
                "headers": _headers_dict(_record_get(record, "headers", [])),
                "key": _header_text(_record_get(record, "key")),
                "topic": topic,
                "partition": partition,
                "offset": offset,
                "timestamp": _record_get(record, "timestamp"),
                "timestamp_type": _record_get(record, "timestamp_type"),
            },
            ack_id=ack_id,
            durable_cursor=True,
            received_at=_now_iso(),
        )

    async def ack(self, event: StreamTriggerEvent, *, requeue: bool = False) -> StreamAckResult:
        if event.trigger_key != self.trigger_key:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Event does not belong to this kafka_trigger adapter.",
                retryable=False,
            )
        ack_id = event.ack_id or ""
        record = self._pending.pop(ack_id, None)
        if record is None:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Unknown or already committed Kafka record.",
                retryable=False,
            )
        if requeue:
            # Kafka has no per-message nack; not committing is what causes the
            # record to be redelivered after a rebalance/restart.  Reporting
            # that truthfully is better than pretending there is a seek here.
            return StreamAckResult(
                ack_id=ack_id,
                acknowledged=False,
                durable=True,
                detail=(
                    "Kafka has no per-message nack; the offset was not committed, "
                    "so the record is redelivered after the next rebalance/restart."
                ),
            )
        try:
            from aiokafka.structs import OffsetAndMetadata, TopicPartition
        except ImportError as exc:  # pragma: no cover - packaging guard
            raise _dependency_error(self, "aiokafka") from exc
        topic = str(_record_get(record, "topic", event.stream))
        partition = int(_record_get(record, "partition", 0) or 0)
        offset = int(_record_get(record, "offset", 0) or 0)
        consumer = self._consumer
        assert consumer is not None
        try:
            await _maybe_await(
                consumer.commit(
                    {
                        TopicPartition(topic, partition): OffsetAndMetadata(
                            offset + 1,
                            "",
                        )
                    }
                )
            )
        except Exception as exc:  # noqa: BLE001 - surface broker failure
            raise _provider_error(self, "offset commit", exc) from exc
        return StreamAckResult(
            ack_id=ack_id,
            acknowledged=True,
            durable=True,
            detail=(
                f"Committed Kafka offset {topic}:{partition}:{offset} "
                "(next record starts at offset + 1)."
            ),
        )

    async def close(self) -> None:
        consumer = getattr(self, "_consumer", None)
        self._consumer = None
        self._pending = {}
        self._connected = False
        await _close_quietly(consumer, "stop")

    async def health_check(
        self,
        *,
        config: Mapping[str, Any] | None = None,
        credentials: Mapping[str, Any] | None = None,
    ) -> ConnectorHealthCheck:
        started = time.perf_counter()
        admin = None
        try:
            shape = _kafka_credentials(credentials)
            admin = self._admin_factory(**shape["client_kwargs"])
            admin = await _maybe_await(admin)
            await _maybe_await(admin.start())
            topics = await _maybe_await(admin.list_topics())
            return ConnectorHealthCheck(
                healthy=True,
                message=f"Kafka broker reachable ({len(list(topics or []))} topic(s)).",
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
        except Exception as exc:  # noqa: BLE001 - health is a report
            return ConnectorHealthCheck(
                healthy=False,
                message=f"Kafka trigger connection failed: {_safe_exc(exc)}",
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
        finally:
            await _close_quietly(admin, "close")


# ----------------------------------------------------------------------
# Registry
# ----------------------------------------------------------------------

_STREAM_ADAPTERS: dict[str, type[StreamTriggerAdapter]] = {
    "postgres_trigger": PostgresStreamTriggerAdapter,
    "redis_trigger": RedisStreamTriggerAdapter,
    "rabbit_m_q_trigger": RabbitMQStreamTriggerAdapter,
    "amqp_trigger": AmqpStreamTriggerAdapter,
    "mqtt_trigger": MqttStreamTriggerAdapter,
    "kafka_trigger": KafkaStreamTriggerAdapter,
}

assert set(_STREAM_ADAPTERS) == STREAM_TRIGGER_KEYS


def get_stream_trigger_adapter(trigger_key: str, **kwargs: Any) -> StreamTriggerAdapter:
    """Instantiate the adapter for a trigger key.

    Extra keyword arguments are passed to the adapter constructor and are
    used by tests/workers to inject client factories.
    """
    key = str(trigger_key or "").strip()
    adapter_cls = _STREAM_ADAPTERS.get(key)
    if adapter_cls is None:
        raise make_connector_error(
            ConnectorErrorCode.INVALID_OPERATION,
            (
                f"'{key}' is not a native stream trigger. Supported keys: "
                f"{', '.join(sorted(_STREAM_ADAPTERS))}."
            ),
            retryable=False,
        )
    return adapter_cls(**kwargs)


def build_stream_trigger_adapters() -> dict[str, StreamTriggerAdapter]:
    """Build one fresh adapter per supported trigger key."""
    return {key: cls() for key, cls in _STREAM_ADAPTERS.items()}


def stream_trigger_credential_type(trigger_key: str) -> str:
    adapter_cls = _STREAM_ADAPTERS.get(trigger_key)
    if adapter_cls is None:
        raise make_connector_error(
            ConnectorErrorCode.INVALID_OPERATION,
            f"'{trigger_key}' is not a native stream trigger.",
            retryable=False,
        )
    return adapter_cls.credential_type


async def consume_stream(
    adapter: StreamTriggerAdapter,
    config: Mapping[str, Any] | None,
    credentials: Mapping[str, Any] | None,
    deliver: Callable[[StreamTriggerEvent], Awaitable[Any]],
    *,
    timeout: float = 30.0,
    stop_event: asyncio.Event | None = None,
    requeue_on_failure: bool = True,
) -> None:
    """Run the receive/deliver/ack loop for one adapter.

    ``deliver`` must durably accept the event (for example, start the
    workflow execution).  The event is acknowledged/committed only after
    ``deliver`` returns successfully.  If delivery raises, AMQP/Kafka keep
    the message unacknowledged (and AMQP requeues it when requested), so a
    broker restart/rebalance redelivers it instead of silently losing it.

    The loop exits when ``stop_event`` is set; a task cancellation also
    closes the adapter through ``finally``.
    """
    await adapter.validate_credentials(credentials)
    await adapter.connect(config, credentials)
    try:
        while stop_event is None or not stop_event.is_set():
            event = await adapter.receive(timeout=timeout)
            if event is None:
                continue
            try:
                await _maybe_await(deliver(event))
            except Exception:
                if requeue_on_failure:
                    with contextlib.suppress(Exception):
                        await adapter.ack(event, requeue=True)
                raise
            await adapter.ack(event)
    finally:
        await adapter.close()


__all__ = [
    "STREAM_TRIGGER_KEYS",
    "UNSUPPORTED_STREAM_TRIGGER_KEYS",
    "StreamAckResult",
    "StreamTriggerAdapter",
    "StreamTriggerEvent",
    "PostgresStreamTriggerAdapter",
    "RedisStreamTriggerAdapter",
    "AmqpStreamTriggerAdapter",
    "RabbitMQStreamTriggerAdapter",
    "MqttStreamTriggerAdapter",
    "KafkaStreamTriggerAdapter",
    "build_stream_trigger_adapters",
    "consume_stream",
    "get_stream_trigger_adapter",
    "stream_trigger_credential_type",
]
