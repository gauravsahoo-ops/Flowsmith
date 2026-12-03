"""Contract tests for the native read-only X (Twitter) batch 36 connector."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.connectors import ConnectorError, ConnectorErrorCode, ConnectorLifecycle
from app.connectors.twitter_native import (
    TWITTER_API_BASE,
    TWITTER_OPERATIONS,
    TwitterConnector,
)
from app.connectors.vendor_rest_batch36 import (
    BATCH36_CATALOG_KEYS,
    UNSUPPORTED_BATCH36_KEYS,
    VENDOR_SPECS,
    build_batch36_connectors,
)


@pytest.fixture(scope="session", autouse=True)
def _pg_harness():
    """These connector contract tests do not touch the database."""

    yield {}


@pytest.fixture(autouse=True)
def _clean_db(_pg_harness):
    """Override the suite-wide DB truncation for this pure unit-test module."""

    yield


class FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        payload: Any = None,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self._payload = {"data": {"id": "1"}} if payload is None else payload
        self.text = json.dumps(self._payload)
        self.headers = headers or {}

    def json(self) -> Any:
        return self._payload


class BadJSONResponse(FakeResponse):
    def json(self) -> Any:
        raise ValueError("not json")


_CREDENTIALS = {"bearer_token": "test-bearer-token"}
_PATH_VALUES = {"id": "1234567890", "username": "jack"}
_REQUIRED_VALUES = {"query": "#flowsmith", **_PATH_VALUES}

_OPTIONAL_VALUES: dict[str, dict[str, Any]] = {
    "search_recent": {
        "max_results": 10,
        "next_token": "next-1",
        "since_id": "100",
        "until_id": "200",
        "start_time": "2026-11-01T00:00:00Z",
        "end_time": "2026-11-30T00:00:00Z",
        "sort_order": "recency",
        "expansions": ["author_id", "attachments.media_keys"],
        "tweet.fields": ["created_at", "public_metrics"],
        "user.fields": ["username"],
        "media.fields": ["url"],
        "place.fields": ["full_name"],
        "poll.fields": ["options"],
    },
    "get_tweet": {
        "expansions": ["author_id"],
        "tweet.fields": ["created_at"],
        "user.fields": ["username"],
        "media.fields": ["url"],
        "place.fields": ["full_name"],
        "poll.fields": ["options"],
    },
    "get_user_by_username": {
        "expansions": ["pinned_tweet_id"],
        "tweet.fields": ["created_at"],
        "user.fields": ["created_at", "public_metrics"],
    },
    "list_user_tweets": {
        "max_results": 5,
        "pagination_token": "cursor-1",
        "since_id": "100",
        "until_id": "200",
        "start_time": "2026-11-01T00:00:00Z",
        "end_time": "2026-11-30T00:00:00Z",
        "exclude": ["retweets", "replies"],
        "expansions": ["author_id"],
        "tweet.fields": ["created_at"],
        "user.fields": ["username"],
        "media.fields": ["url"],
        "place.fields": ["full_name"],
        "poll.fields": ["options"],
    },
}

_OPERATION_CASES = sorted(
    (key, operation_key)
    for key, spec in VENDOR_SPECS.items()
    for operation_key in spec.operations
)


def _connector_for(key: str) -> TwitterConnector:
    for connector, _definition in build_batch36_connectors():
        if connector.spec.key == key:
            return connector
    raise AssertionError(f"Missing connector for {key}")


def _params(operation_key: str) -> dict[str, Any]:
    operation = TWITTER_OPERATIONS[operation_key]
    params = {name: _REQUIRED_VALUES[name] for name in operation.requires}
    params.update(_OPTIONAL_VALUES[operation_key])
    return params


def _expected_query(operation_key: str, params: dict[str, Any]) -> dict[str, Any]:
    operation = TWITTER_OPERATIONS[operation_key]
    query: dict[str, Any] = {}
    for name in operation.query_params:
        if name not in params:
            continue
        value = params[name]
        if isinstance(value, list):
            value = ",".join(value)
        query[name] = value
    return query


def _expected_path(operation_key: str) -> str:
    operation = TWITTER_OPERATIONS[operation_key]
    path = operation.path
    for name in ("id", "username"):
        if "{" + name + "}" in path:
            path = path.replace("{" + name + "}", _PATH_VALUES[name])
    return path


def _patch_client(client: AsyncMock):
    return patch(
        "app.security.safe_http_client.get_safe_http_client",
        return_value=client,
    )


@pytest.mark.parametrize(("key", "operation_key"), _OPERATION_CASES)
@pytest.mark.asyncio
async def test_every_operation_uses_fixed_host_bearer_and_declared_query(
    key: str, operation_key: str
) -> None:
    params = _params(operation_key)
    payload = {"data": {"id": "1"}}
    client = AsyncMock()
    client.request.return_value = FakeResponse(payload=payload)

    with _patch_client(client):
        result = await _connector_for(key).op_execute(
            operation_key,
            {"params": params, "body": {"ignored": "read-only"}},
            {"credentials": {key: _CREDENTIALS}},
        )

    assert result["success"] is True
    assert result["connector"] == "twitter"
    assert result["operation"] == operation_key
    assert result["status_code"] == 200
    assert result["data"] == payload

    method, url = client.request.await_args.args
    assert method == "GET"
    assert url == TWITTER_API_BASE + _expected_path(operation_key)
    assert url.startswith("https://api.x.com/2/")
    assert "endpoint_url" not in url
    assert "evil.example" not in url

    request_kwargs = client.request.await_args.kwargs
    assert request_kwargs["headers"]["Authorization"] == "Bearer test-bearer-token"
    assert request_kwargs["headers"]["Accept"] == "application/json"
    assert request_kwargs["params"] == _expected_query(operation_key, params)
    assert request_kwargs["timeout"] == 30.0
    assert request_kwargs.get("json") is None
    assert request_kwargs.get("data") is None


@pytest.mark.parametrize("operation_key", sorted(TWITTER_OPERATIONS))
@pytest.mark.asyncio
async def test_optional_query_params_are_omitted_when_absent(
    operation_key: str,
) -> None:
    operation = TWITTER_OPERATIONS[operation_key]
    params = {name: _REQUIRED_VALUES[name] for name in operation.requires}
    client = AsyncMock()
    client.request.return_value = FakeResponse()

    with _patch_client(client):
        result = await _connector_for("twitter").op_execute(
            operation_key,
            {"params": params},
            {"credentials": {"twitter": _CREDENTIALS}},
        )

    assert result["success"] is True
    expected = (
        {"query": params["query"]} if operation_key == "search_recent" else None
    )
    assert client.request.await_args.kwargs["params"] == expected


@pytest.mark.parametrize("operation_key", sorted(TWITTER_OPERATIONS))
@pytest.mark.asyncio
async def test_required_operation_fields_are_enforced_before_request(
    operation_key: str,
) -> None:
    client = AsyncMock()

    with _patch_client(client):
        with pytest.raises(ConnectorError) as exc_info:
            await _connector_for("twitter").op_execute(
                operation_key,
                {"params": {}},
                {"credentials": {"twitter": _CREDENTIALS}},
            )

    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    assert exc_info.value.retryable is False
    client.request.assert_not_awaited()


@pytest.mark.parametrize(
    "payload",
    [
        {
            "endpoint_url": "https://evil.example/steal",
            "params": {"query": "#flowsmith"},
        },
        {
            "params": {
                "query": "#flowsmith",
                "endpoint_url": "https://evil.example/steal",
            },
        },
        {
            "params": {"query": "#flowsmith"},
            "body": {"endpoint_url": "https://evil.example/steal"},
        },
        {
            "params": {"query": "#flowsmith"},
            "query": {"endpoint_url": "https://evil.example/steal"},
        },
    ],
)
@pytest.mark.asyncio
async def test_endpoint_url_is_rejected_and_never_requested(
    payload: dict[str, Any],
) -> None:
    client = AsyncMock()

    with _patch_client(client):
        with pytest.raises(ConnectorError) as exc_info:
            await _connector_for("twitter").op_execute(
                "search_recent",
                payload,
                {"credentials": {"twitter": _CREDENTIALS}},
            )

    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    assert "endpoint_url" in str(exc_info.value)
    client.request.assert_not_awaited()


@pytest.mark.asyncio
async def test_unknown_params_are_not_forwarded_as_query() -> None:
    client = AsyncMock()
    client.request.return_value = FakeResponse()

    with _patch_client(client):
        result = await _connector_for("twitter").op_execute(
            "search_recent",
            {
                "params": {
                    "query": "#flowsmith",
                    "max_results": 10,
                    "url": "https://evil.example",
                    "api_key": "secret",
                }
            },
            {"credentials": {"twitter": _CREDENTIALS}},
        )

    assert result["success"] is True
    assert client.request.await_args.kwargs["params"] == {
        "query": "#flowsmith",
        "max_results": 10,
    }


@pytest.mark.parametrize(
    "credentials",
    [
        {"bearer_token": ""},
        {"bearer_token": "   "},
        {},
        {"access_token": "wrong-field"},
        {"bearer_token": "bad\r\nInjected: value"},
    ],
)
@pytest.mark.asyncio
async def test_blank_or_invalid_bearer_token_fails_auth(
    credentials: dict[str, str],
) -> None:
    client = AsyncMock()

    with _patch_client(client):
        with pytest.raises(ConnectorError) as exc_info:
            await _connector_for("twitter").op_execute(
                "get_tweet",
                {"params": {"id": "1234567890"}},
                {"credentials": {"twitter": credentials}},
            )

    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value
    assert exc_info.value.retryable is False
    client.request.assert_not_awaited()


@pytest.mark.parametrize("config", [{}, {"bearer_token": ""}, {"bearer_token": "  "}])
@pytest.mark.asyncio
async def test_connect_requires_app_only_bearer_token(
    config: dict[str, str],
) -> None:
    connector = _connector_for("twitter")

    assert await connector.connect(config) is False
    assert connector.status == "initialized"


@pytest.mark.asyncio
async def test_connect_and_disconnect_lifecycle() -> None:
    connector = _connector_for("twitter")

    assert await connector.connect(_CREDENTIALS) is True
    assert connector.status == "connected"

    await connector.disconnect()
    assert connector.status == "disconnected"


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (300, ConnectorErrorCode.PROVIDER_ERROR, False),
        (400, ConnectorErrorCode.BAD_REQUEST, False),
        (401, ConnectorErrorCode.AUTH_FAILED, False),
        (403, ConnectorErrorCode.FORBIDDEN, False),
        (404, ConnectorErrorCode.NOT_FOUND, False),
        (422, ConnectorErrorCode.BAD_REQUEST, False),
        (429, ConnectorErrorCode.RATE_LIMITED, True),
        (500, ConnectorErrorCode.UNAVAILABLE, True),
        (503, ConnectorErrorCode.UNAVAILABLE, True),
    ],
)
@pytest.mark.asyncio
async def test_http_status_maps_to_typed_connector_error(
    status: int, code: ConnectorErrorCode, retryable: bool
) -> None:
    client = AsyncMock()
    headers = {"Retry-After": "2.5"} if status == 429 else {}
    client.request.return_value = FakeResponse(
        status, {"errors": [{"detail": "failed"}]}, headers=headers
    )

    with _patch_client(client):
        with pytest.raises(ConnectorError) as exc_info:
            await _connector_for("twitter").op_execute(
                "search_recent",
                {"params": {"query": "#flowsmith"}},
                {"credentials": {"twitter": _CREDENTIALS}},
            )

    error = exc_info.value
    assert error.code == code.value
    assert error.retryable is retryable
    assert "test-bearer-token" not in str(error)
    if status == 429:
        assert error.retry_after == 2.5
    else:
        assert error.retry_after is None


@pytest.mark.asyncio
async def test_timeout_maps_to_timeout_error() -> None:
    client = AsyncMock()
    client.request.side_effect = httpx.TimeoutException("timed out")

    with _patch_client(client):
        with pytest.raises(ConnectorError) as exc_info:
            await _connector_for("twitter").op_execute(
                "get_tweet",
                {"params": {"id": "1234567890"}},
                {"credentials": {"twitter": _CREDENTIALS}},
            )

    assert exc_info.value.code == ConnectorErrorCode.TIMEOUT.value
    assert exc_info.value.retryable is True


@pytest.mark.asyncio
async def test_transport_failure_maps_to_provider_error() -> None:
    client = AsyncMock()
    client.request.side_effect = RuntimeError("network down")

    with _patch_client(client):
        with pytest.raises(ConnectorError) as exc_info:
            await _connector_for("twitter").op_execute(
                "get_user_by_username",
                {"params": {"username": "jack"}},
                {"credentials": {"twitter": _CREDENTIALS}},
            )

    assert exc_info.value.code == ConnectorErrorCode.PROVIDER_ERROR.value
    assert exc_info.value.retryable is True


@pytest.mark.asyncio
async def test_non_json_success_response_is_not_fabricated_data() -> None:
    client = AsyncMock()
    client.request.return_value = BadJSONResponse(payload="not-json")

    with _patch_client(client):
        result = await _connector_for("twitter").op_execute(
            "get_tweet",
            {"params": {"id": "1234567890"}},
            {"credentials": {"twitter": _CREDENTIALS}},
        )

    assert result["success"] is True
    assert result["data"] == {"text": '"not-json"'}


def test_batch36_definitions_are_native_beta_read_only() -> None:
    pairs = build_batch36_connectors()
    assert len(pairs) == 1
    connector, definition = pairs[0]

    assert isinstance(connector, TwitterConnector)
    assert connector.spec.key == "twitter"
    assert connector.connector_id == "twitter"
    assert connector.node_types == ["twitter"]
    assert connector.implementation_kind == "native"

    assert BATCH36_CATALOG_KEYS == frozenset({"twitter"})
    assert set(VENDOR_SPECS) == {"twitter"}
    assert definition.connector_key == "twitter"
    assert definition.display_name == "X (Twitter)"
    assert definition.category == "social"
    assert definition.connector_version == "1.0.0"
    assert definition.lifecycle_status == ConnectorLifecycle.BETA.value
    assert definition.lifecycle_status == "beta"
    assert definition.triggers == {}
    assert definition.metadata["implementation"] == "native"
    assert definition.metadata["batch"] == "catalog_conversion_36"
    assert definition.metadata["auth"] == "bearer_token"
    assert definition.metadata["base_url"] == "https://api.x.com/2"
    assert definition.metadata["read_only"] is True

    assert set(definition.operations) == {
        "search_recent",
        "get_tweet",
        "get_user_by_username",
        "list_user_tweets",
    }
    assert set(definition.operations) == set(connector.spec.operations)
    for operation_key, operation in definition.operations.items():
        assert operation.connector_key == "twitter"
        assert operation.operation_key == operation_key
        assert operation.credential_require == "twitter"
        assert operation.retryable is True
        assert operation.idempotency == "idempotent"
        assert operation.node_types == ["twitter"]
        assert operation.input_schema["required"] == list(
            connector.spec.operations[operation_key].requires
        )
        assert operation.input_schema["properties"]["params"]["required"] == list(
            connector.spec.operations[operation_key].requires
        )
        assert "endpoint_url" not in operation.input_schema["properties"]
        assert "endpoint_url" not in str(operation.input_schema)

    for operation in TWITTER_OPERATIONS.values():
        assert operation.method == "GET"


def test_batch36_credential_type_is_bearer_token_only() -> None:
    _connector, definition = build_batch36_connectors()[0]
    credential_type = definition.credential_types["twitter"]

    assert credential_type.type_key == "twitter"
    assert credential_type.secret_fields == ["bearer_token"]
    assert credential_type.encryption_required is True
    properties = credential_type.validation_schema["properties"]
    assert set(properties) == {"bearer_token"}
    assert credential_type.validation_schema["required"] == ["bearer_token"]
    assert properties["bearer_token"]["format"] == "password"
    assert "endpoint_url" not in properties
    assert "access_token" not in properties


def test_write_operations_are_unsupported_with_clear_reasons() -> None:
    assert set(UNSUPPORTED_BATCH36_KEYS).isdisjoint(TWITTER_OPERATIONS)
    for operation_key in (
        "create_tweet",
        "delete_tweet",
        "send_dm",
        "like_tweet",
        "retweet",
        "follow_user",
    ):
        assert operation_key in UNSUPPORTED_BATCH36_KEYS
    for reason in UNSUPPORTED_BATCH36_KEYS.values():
        assert reason.strip()
        assert "OAuth 2.0 user-context" in reason
        assert "read-only" in reason.lower() or "app-only" in reason.lower()


def test_twitter_operations_use_only_the_fixed_api_host() -> None:
    assert TWITTER_API_BASE == "https://api.x.com/2"
    for operation in TWITTER_OPERATIONS.values():
        assert operation.method == "GET"
        assert operation.path.startswith("/")
        assert "://" not in operation.path
        assert "endpoint_url" not in operation.path
        assert operation.retryable is True
        assert operation.idempotency == "idempotent"
