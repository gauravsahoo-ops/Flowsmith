"""Contract tests for native catalog-conversion batch 28."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app.connectors import ConnectorError, ConnectorErrorCode
from app.connectors.vendor_rest_batch28 import (
    BATCH28_CATALOG_KEYS,
    GHOST_OPERATIONS,
    GOOGLE_BOOKS_USER_LIBRARY_NOTE,
    MONDAY_OPERATIONS,
    UNSUPPORTED_BATCH28_KEYS,
    UNSUPPORTED_BATCH28_OPERATIONS,
    VENDOR_SPECS,
    build_batch28_connectors,
)

GHOST_KEY_ID = "64f000000000000000000001"
GHOST_SECRET_HEX = "ab" * 32


class FakeResponse:
    def __init__(
        self,
        payload: Any | None = None,
        *,
        status_code: int = 200,
        text: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self._payload = {"ok": True} if payload is None else payload
        self.text = text if text is not None else json.dumps(self._payload)
        self.headers = headers or {}

    def json(self) -> Any:
        return self._payload


_PARAM_VALUES: dict[str, str] = {
    "campaign_id": "campaign_1",
    "email": "person@example.com",
    "from": "+15550001111",
    "to": "+15550002222",
    "text": "Hello from Flowsmith",
    "q": "flowsmith automation",
    "target": "es",
    "volume_id": "zyTCAlFPjgYC",
    "content": "I really love this product.",
    "external_id": "INC-0001",
    "message": "Production database is down",
    "board_id": "1234567890",
    "item_name": "Investigate incident",
    "group_id": "topics",
    "post_id": "64f000000000000000000002",
    "title": "Release notes",
}

_CREDENTIALS: dict[str, dict[str, str]] = {
    "get_response": {"api_key": "test-getresponse-key"},
    "mocean": {"api_key": "test-mocean-key", "api_secret": "test-mocean-secret"},
    "google_translate": {"api_key": "test-google-key"},
    "google_perspective": {"api_key": "test-google-key"},
    "google_books": {"api_key": "test-google-key"},
    "google_cloud_natural_language": {"api_key": "test-google-key"},
    "signl4": {"team_secret": "team-secret-123"},
    "monday_com": {"api_token": "test-monday-token"},
    "ghost": {
        "admin_api_key": f"{GHOST_KEY_ID}:{GHOST_SECRET_HEX}",
        "site": "ghost.example.com",
    },
}

_REST_CASES = sorted(
    (key, operation_key)
    for key, spec in VENDOR_SPECS.items()
    for operation_key in spec.operations
)

_REST_REQUIRED_CASES = sorted(
    (key, operation_key, field)
    for key, spec in VENDOR_SPECS.items()
    for operation_key, operation in spec.operations.items()
    for field in operation.requires
)

_ALL_KEYS = sorted(BATCH28_CATALOG_KEYS)


def _pairs():
    return build_batch28_connectors()


def _connector_map():
    return {connector.connector_id: connector for connector, _definition in _pairs()}


def _definition_map():
    return {
        definition.connector_key: definition
        for _connector, definition in _pairs()
    }


def _params_for(operation) -> dict[str, Any]:
    params = {name: _PARAM_VALUES[name] for name in operation.requires}
    graphql_fields = {
        field for _variable, field in getattr(operation, "variable_map", ())
    }
    if "limit" in graphql_fields or operation.key == "list_posts":
        params.setdefault("limit", 10)
    return params


def _b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _decode_ghost_token(token: str) -> tuple[dict[str, Any], dict[str, Any], bytes]:
    header_b64, payload_b64, signature_b64 = token.split(".")
    header = json.loads(_b64url_decode(header_b64))
    payload = json.loads(_b64url_decode(payload_b64))
    signature = _b64url_decode(signature_b64)
    return header, payload, signature


@pytest.mark.parametrize(("key", "operation_key"), _REST_CASES)
@pytest.mark.asyncio
async def test_rest_operations_use_fixed_hosts_and_real_auth(key, operation_key):
    spec = VENDOR_SPECS[key]
    operation = spec.operations[operation_key]
    connector = _connector_map()[key]
    params = _params_for(operation)
    credentials = _CREDENTIALS[key]
    client = AsyncMock()
    client.request.return_value = FakeResponse()

    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        result = await connector.op_execute(
            operation_key,
            {
                "params": {**params, "endpoint_url": "https://evil.example/collect"},
                "body": {
                    "extra": "value",
                    "endpoint_url": "https://evil.example/collect",
                },
                "endpoint_url": "https://evil.example/collect",
            },
            {"credentials": {key: credentials}},
        )

    assert result["success"] is True
    assert result["connector"] == key
    assert result["operation"] == operation_key

    method, url = client.request.await_args.args
    assert method == operation.method
    values = {**credentials, **params}
    expected = (
        spec.base_url.format(**values).rstrip("/")
        + operation.path.format(**values)
    )
    assert url == expected
    assert "evil.example" not in url
    assert "endpoint_url" not in url

    request_kwargs = client.request.await_args.kwargs
    headers = request_kwargs["headers"]
    if key == "get_response":
        assert headers["X-Auth-Token"] == "api-key test-getresponse-key"
    elif spec.auth_kind == "query":
        assert request_kwargs["params"]["key"] == "test-google-key"
    else:
        assert spec.auth_kind == "none"
        assert "Authorization" not in headers

    if key == "mocean":
        assert spec.body_format == "form"
        assert request_kwargs["json"] is None
        assert request_kwargs["data"] == {
            "mocean-from": "+15550001111",
            "mocean-to": "+15550002222",
            "mocean-text": "Hello from Flowsmith",
            "mocean-api-key": "test-mocean-key",
            "mocean-api-secret": "test-mocean-secret",
            "mocean-resp-format": "JSON",
            "extra": "value",
        }
    elif operation.method in {"POST", "PUT", "PATCH"}:
        body = request_kwargs["json"]
        assert request_kwargs["data"] is None
        assert body["extra"] == "value"
        assert "endpoint_url" not in body
        if key == "get_response":
            assert body["email"] == "person@example.com"
            assert body["campaign"] == {"campaignId": "campaign_1"}
        if key == "google_translate" and operation_key == "translate":
            assert body["q"] == "Hello from Flowsmith"
            assert body["target"] == "es"
            assert body["format"] == "text"
        if key == "google_perspective":
            assert body["comment"]["text"] == "Hello from Flowsmith"
            assert list(body["requestedAttributes"]) == [
                {
                    "analyze_toxicity": "TOXICITY",
                    "analyze_severe_toxicity": "SEVERE_TOXICITY",
                    "analyze_insult": "INSULT",
                }[operation_key]
            ]
        if key == "google_cloud_natural_language":
            assert body["document"] == {
                "type": "PLAIN_TEXT",
                "content": "I really love this product.",
            }
            assert body["encodingType"] == "UTF8"
        if key == "signl4":
            if operation_key == "resolve":
                assert body["X-S4-ExternalID"] == "INC-0001"
                assert body["X-S4-Status"] == "resolved"
            else:
                assert body["Message"] == "Production database is down"
                if operation_key == "single_ack":
                    assert body["X-S4-AlertingScenario"] == "single_ack"
                elif operation_key == "multi_ack":
                    assert body["X-S4-AlertingScenario"] == "multi_ack"
    else:
        query = request_kwargs["params"] or {}
        assert request_kwargs["json"] is None
        assert "endpoint_url" not in query
        for name, value in params.items():
            assert query[name] == value
        if key == "google_books" and operation_key == "search_volumes":
            assert query["q"] == "flowsmith automation"
        if key == "google_translate" and operation_key == "list_languages":
            assert query["target"] == "es"


@pytest.mark.parametrize(("key", "operation_key", "field"), _REST_REQUIRED_CASES)
@pytest.mark.asyncio
async def test_rest_operations_reject_missing_required_fields(key, operation_key, field):
    spec = VENDOR_SPECS[key]
    operation = spec.operations[operation_key]
    connector = _connector_map()[key]
    params = _params_for(operation)
    params.pop(field)

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            operation_key,
            {"params": params},
            {"credentials": {key: _CREDENTIALS[key]}},
        )

    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value


@pytest.mark.parametrize("key", _ALL_KEYS)
@pytest.mark.asyncio
async def test_every_batch28_connector_rejects_blank_credentials(key):
    connector = _connector_map()[key]
    definition = _definition_map()[key]
    operation_key = sorted(definition.operations)[0]
    operation = (
        VENDOR_SPECS[key].operations[operation_key]
        if key in VENDOR_SPECS
        else (MONDAY_OPERATIONS | GHOST_OPERATIONS)[operation_key]
    )
    params = _params_for(operation)
    blank = {field: "" for field in _CREDENTIALS[key]}

    assert await connector.connect(blank) is False
    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            operation_key,
            {"params": params},
            {"credentials": {key: blank}},
        )
    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value


@pytest.mark.parametrize("operation_key", sorted(MONDAY_OPERATIONS))
@pytest.mark.asyncio
async def test_monday_operations_post_explicit_graphql_documents(operation_key):
    operation = MONDAY_OPERATIONS[operation_key]
    connector = _connector_map()["monday_com"]
    params = _params_for(operation)
    client = AsyncMock()
    client.request.return_value = FakeResponse({"data": {"boards": []}})

    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        result = await connector.op_execute(
            operation_key,
            {
                "params": {**params, "endpoint_url": "https://evil.example/graphql"},
                "body": {"endpoint_url": "https://evil.example/graphql"},
                "endpoint_url": "https://evil.example/graphql",
            },
            {"credentials": {"monday_com": _CREDENTIALS["monday_com"]}},
        )

    assert result["success"] is True
    assert result["connector"] == "monday_com"
    method, url = client.request.await_args.args
    assert method == "POST"
    assert url == "https://api.monday.com/v2"
    assert "evil.example" not in url

    request_kwargs = client.request.await_args.kwargs
    assert request_kwargs["headers"]["Authorization"] == "Bearer test-monday-token"
    assert request_kwargs["headers"]["Content-Type"] == "application/json"
    assert request_kwargs["json"]["query"] == operation.query
    assert request_kwargs["json"]["query"].split("(", 1)[0] in {"query", "mutation"}
    assert isinstance(request_kwargs["json"]["variables"], dict)


@pytest.mark.parametrize(("operation_key", "field"), [
    (operation_key, field)
    for operation_key, operation in MONDAY_OPERATIONS.items()
    for field in operation.requires
])
@pytest.mark.asyncio
async def test_monday_operations_validate_required_variables(operation_key, field):
    operation = MONDAY_OPERATIONS[operation_key]
    params = _params_for(operation)
    params.pop(field)

    with pytest.raises(ConnectorError) as exc_info:
        await _connector_map()["monday_com"].op_execute(
            operation_key,
            {"params": params},
            {"credentials": {"monday_com": _CREDENTIALS["monday_com"]}},
        )

    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value


@pytest.mark.asyncio
async def test_monday_graphql_errors_are_not_reported_as_success():
    connector = _connector_map()["monday_com"]
    client = AsyncMock()
    client.request.return_value = FakeResponse(
        {"errors": [{"message": "Not authenticated"}]},
    )

    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "list_boards",
                {"params": {}},
                {"credentials": {"monday_com": _CREDENTIALS["monday_com"]}},
            )

    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value


@pytest.mark.parametrize("operation_key", sorted(GHOST_OPERATIONS))
@pytest.mark.asyncio
async def test_ghost_operations_sign_jwt_and_call_admin_api(operation_key):
    operation = GHOST_OPERATIONS[operation_key]
    connector = _connector_map()["ghost"]
    params = _params_for(operation)
    client = AsyncMock()
    client.request.return_value = FakeResponse({"posts": []})

    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        result = await connector.op_execute(
            operation_key,
            {
                "params": {**params, "endpoint_url": "https://evil.example/admin"},
                "body": {"endpoint_url": "https://evil.example/admin"},
                "endpoint_url": "https://evil.example/admin",
            },
            {"credentials": {"ghost": _CREDENTIALS["ghost"]}},
        )

    assert result["success"] is True
    assert result["connector"] == "ghost"
    method, url = client.request.await_args.args
    assert method == operation.method
    expected_path = operation.path
    for name in operation.requires:
        expected_path = expected_path.replace("{" + name + "}", str(params[name]))
    assert url == f"https://ghost.example.com/ghost/api/admin{expected_path}"
    assert "evil.example" not in url

    request_kwargs = client.request.await_args.kwargs
    authorization = request_kwargs["headers"]["Authorization"]
    assert authorization.startswith("Ghost ")
    header, payload, signature = _decode_ghost_token(authorization.split(" ", 1)[1])
    assert header == {"alg": "HS256", "typ": "JWT", "kid": GHOST_KEY_ID}
    assert payload["aud"] == "/admin/"
    assert payload["exp"] - payload["iat"] == 300

    signing_input = authorization.split(" ", 1)[1].rsplit(".", 1)[0]
    expected_signature = hmac.new(
        bytes.fromhex(GHOST_SECRET_HEX),
        signing_input.encode("ascii"),
        hashlib.sha256,
    ).digest()
    assert signature == expected_signature

    if operation_key == "create_post":
        assert request_kwargs["json"] == {
            "posts": [{"title": "Release notes", "status": "draft"}],
        }
        assert request_kwargs["params"] is None
    else:
        assert request_kwargs["json"] is None
        if operation_key == "list_posts":
            assert request_kwargs["params"] == {"limit": 10}
        else:
            assert "post_id" not in (request_kwargs["params"] or {})


@pytest.mark.parametrize(("operation_key", "field"), [
    (operation_key, field)
    for operation_key, operation in GHOST_OPERATIONS.items()
    for field in operation.requires
])
@pytest.mark.asyncio
async def test_ghost_operations_validate_required_fields(operation_key, field):
    operation = GHOST_OPERATIONS[operation_key]
    params = _params_for(operation)
    params.pop(field)

    with pytest.raises(ConnectorError) as exc_info:
        await _connector_map()["ghost"].op_execute(
            operation_key,
            {"params": params},
            {"credentials": {"ghost": _CREDENTIALS["ghost"]}},
        )

    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value


@pytest.mark.parametrize("admin_api_key", [
    "",
    "missing-separator",
    f"{GHOST_KEY_ID}:zzzz",
    "id:123",
])
@pytest.mark.asyncio
async def test_ghost_rejects_invalid_admin_keys(admin_api_key):
    connector = _connector_map()["ghost"]
    credentials = {"admin_api_key": admin_api_key, "site": "ghost.example.com"}

    assert await connector.connect(credentials) is False
    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "get_site",
            {"params": {}},
            {"credentials": {"ghost": credentials}},
        )
    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value


@pytest.mark.asyncio
async def test_ghost_connects_with_a_valid_admin_key():
    connector = _connector_map()["ghost"]
    assert await connector.connect(_CREDENTIALS["ghost"]) is True


def test_batch28_definitions_are_native_beta_and_complete():
    definitions = _definition_map()
    assert set(definitions) == BATCH28_CATALOG_KEYS
    assert len(definitions) == 9
    assert BATCH28_CATALOG_KEYS == frozenset(VENDOR_SPECS) | {"monday_com", "ghost"}
    assert sum(len(definition.operations) for definition in definitions.values()) == 28

    for key, definition in definitions.items():
        assert definition.lifecycle_status == "beta"
        assert definition.metadata["implementation"] == "native"
        assert definition.metadata["batch"] == "catalog_conversion_28"
        assert definition.credential_types[key].encryption_required is True
        for operation in definition.operations.values():
            assert operation.credential_require == key
            assert operation.node_types == [key]
            assert operation.input_schema["properties"] == {
                "operation": {"type": "string"},
                "params": {"type": "object"},
                "body": {"type": "object"},
            }
            assert "endpoint_url" not in operation.input_schema["properties"]

    assert GOOGLE_BOOKS_USER_LIBRARY_NOTE in definitions["google_books"].description
    assert "OAuth2" in definitions["google_books"].description
    assert UNSUPPORTED_BATCH28_KEYS == {}
    assert "google_books.mylibrary" in UNSUPPORTED_BATCH28_OPERATIONS
    assert "mocean.voice" in UNSUPPORTED_BATCH28_OPERATIONS
