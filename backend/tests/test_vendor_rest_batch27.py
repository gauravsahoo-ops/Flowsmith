"""Contract tests for native OAuth2 catalog-conversion batch 27."""

from __future__ import annotations

import base64
import json
import time
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.connectors import ConnectorError, ConnectorErrorCode
from app.connectors.oauth2_rest import OAuth2RESTConnector
from app.connectors.vendor_rest_batch27 import (
    BATCH27_CATALOG_KEYS,
    UNSUPPORTED_BATCH27_KEYS,
    VENDOR_SPECS,
    build_batch27_connectors,
)


class FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        payload: Any = None,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self._payload = {"ok": True} if payload is None else payload
        self.text = json.dumps(self._payload)
        self.headers = headers or {}

    def json(self) -> Any:
        return self._payload


_TOKEN_RESPONSE = {
    "access_token": "fresh-access-token",
    "refresh_token": "rotated-refresh-token",
    "expires_in": 3600,
}
_API_RESPONSE = {"ok": True, "items": []}

_PATH_VALUES: dict[str, str] = {
    "activity_id": "activity-1",
    "album_id": "album-1",
    "artist_id": "artist-1",
    "collection_id": "12345",
    "contact_id": "contact-1",
    "conversation_id": "conversation-1",
    "customer_id": "customer-1",
    "invoice_id": "invoice-1",
    "list_id": "list-1",
    "meeting_id": "meeting-1",
    "q": "test query",
    "query": "select * from Customer",
    "raindrop_id": "67890",
    "realm_id": "9130345678901234",
    "subreddit": "python",
    "task_id": "task-1",
    "track_id": "track-1",
    "webinar_key": "webinar-1",
}

_OPERATION_CASES = sorted(
    (key, operation_key)
    for key, spec in VENDOR_SPECS.items()
    for operation_key in spec.operations
)

_REFRESH_VENDORS = sorted(
    key for key, spec in VENDOR_SPECS.items() if spec.grant_type == "refresh_token"
)


def _connector_for(key: str) -> OAuth2RESTConnector:
    for connector, _definition in build_batch27_connectors():
        if connector.spec.key == key:
            return connector
    raise AssertionError(f"Missing connector for {key}")


def _params(spec, operation) -> dict[str, str]:
    # Credential-scoped fields (realm_id, organizer_key, user_agent) already
    # come from _creds(); only path/query params belong in the operation payload.
    required = set(operation.requires)
    missing = required - set(_PATH_VALUES)
    assert not missing, f"Test parameter values missing for: {sorted(missing)}"
    return {name: _PATH_VALUES[name] for name in required}


def _creds(spec) -> dict[str, str]:
    values = {
        "access_token": "test-access-token",
        "client_id": "test-client-id",
        "client_secret": "test-client-secret",
        "expires_at": str(time.time() + 3600),
        "organizer_key": "organizer-1",
        "realm_id": "9130345678901234",
        "refresh_token": "test-refresh-token",
        "user_agent": "flowsmith-tests/1.0",
    }
    return {field: values[field] for field in spec.credential_fields}


def _values(spec, params: dict[str, str]) -> dict[str, str]:
    return {**_creds(spec), **params}


def _expected_url(spec, operation, params: dict[str, str]) -> str:
    values = _values(spec, params)
    return (
        spec.base_url.format(**values).rstrip("/")
        + operation.path.format(**values)
    )


@pytest.mark.parametrize(("key", "operation_key"), _OPERATION_CASES)
@pytest.mark.asyncio
async def test_every_batch27_operation_makes_a_fixed_host_request(
    key: str, operation_key: str
) -> None:
    spec = VENDOR_SPECS[key]
    operation = spec.operations[operation_key]
    params = _params(spec, operation)
    credentials = _creds(spec)
    client = AsyncMock()
    client.request.return_value = FakeResponse(payload=_API_RESPONSE)

    with patch(
        "app.connectors.oauth2_rest.get_safe_http_client", return_value=client
    ):
        result = await _connector_for(key).op_execute(
            operation_key,
            {"params": params, "body": {"name": "test"}},
            {"credentials": {key: credentials}},
        )

    assert result["success"] is True
    assert result["connector"] == key
    assert result["operation"] == operation_key
    assert client.request.await_count == 1  # static token: no token exchange

    method, url = client.request.await_args.args
    assert method == operation.method
    assert url == _expected_url(spec, operation, params)
    assert "endpoint_url" not in url
    assert url.startswith("https://")

    request_kwargs = client.request.await_args.kwargs
    headers = request_kwargs["headers"]
    assert headers["Authorization"] == "Bearer test-access-token"
    for header_name, template in spec.extra_headers:
        assert headers[header_name] == template.format(
            **_values(spec, params)
        )

    if operation.method == "GET":
        assert request_kwargs["json"] is None
    else:
        assert request_kwargs["json"] == {"name": "test"}


@pytest.mark.parametrize("key", _REFRESH_VENDORS)
@pytest.mark.asyncio
async def test_refresh_grant_runs_when_access_token_is_missing(key: str) -> None:
    spec = VENDOR_SPECS[key]
    operation_key = next(iter(spec.operations))
    operation = spec.operations[operation_key]
    params = _params(spec, operation)
    credentials = _creds(spec)
    credentials["access_token"] = ""
    credentials["expires_at"] = ""

    client = AsyncMock()
    client.request.side_effect = [
        FakeResponse(payload=_TOKEN_RESPONSE),
        FakeResponse(payload=_API_RESPONSE),
    ]

    with patch(
        "app.connectors.oauth2_rest.get_safe_http_client", return_value=client
    ):
        result = await _connector_for(key).op_execute(
            operation_key,
            {"params": params, "body": {"name": "test"}},
            {"credentials": {key: credentials}},
        )

    assert result["success"] is True
    assert client.request.await_count == 2

    token_call = client.request.await_args_list[0]
    token_method, token_url = token_call.args
    assert token_method == "POST"
    assert token_url == spec.token_url
    token_kwargs = token_call.kwargs
    token_headers = token_kwargs["headers"]
    token_body = token_kwargs.get("data")
    if spec.token_body_format == "json":
        assert token_kwargs.get("data") is None
        token_body = token_kwargs["json"]
        assert token_headers["Content-Type"] == "application/json"
    else:
        assert token_kwargs.get("json") is None
        assert (
            token_headers["Content-Type"]
            == "application/x-www-form-urlencoded"
        )
    assert token_body["grant_type"] == "refresh_token"
    assert token_body["refresh_token"] == "test-refresh-token"
    if spec.token_auth == "basic":
        expected_basic = "Basic " + base64.b64encode(
            b"test-client-id:test-client-secret"
        ).decode("ascii")
        assert token_headers["Authorization"] == expected_basic
        assert "client_secret" not in token_body
    else:
        assert token_body["client_id"] == "test-client-id"
        assert token_body["client_secret"] == "test-client-secret"
    for name, template in spec.extra_token_params:
        assert token_body[name] == template.format(**credentials)
    for name, template in spec.token_headers:
        assert token_headers[name] == template.format(**credentials)

    api_call = client.request.await_args_list[1]
    assert api_call.args[1] == _expected_url(spec, operation, params)
    assert api_call.kwargs["headers"]["Authorization"] == (
        "Bearer fresh-access-token"
    )


@pytest.mark.asyncio
async def test_expired_access_token_triggers_refresh() -> None:
    key = "help_scout"
    spec = VENDOR_SPECS[key]
    operation_key = "get_current_user"
    credentials = _creds(spec)
    credentials["access_token"] = "expired-token"
    credentials["expires_at"] = str(time.time() - 120)
    client = AsyncMock()
    client.request.side_effect = [
        FakeResponse(payload=_TOKEN_RESPONSE),
        FakeResponse(payload=_API_RESPONSE),
    ]

    with patch(
        "app.connectors.oauth2_rest.get_safe_http_client", return_value=client
    ):
        result = await _connector_for(key).op_execute(
            operation_key,
            {"params": {}},
            {"credentials": {key: credentials}},
        )

    assert result["success"] is True
    assert client.request.await_count == 2
    assert client.request.await_args_list[0].args[1] == spec.token_url
    assert client.request.await_args_list[1].kwargs["headers"][
        "Authorization"
    ] == "Bearer fresh-access-token"


@pytest.mark.asyncio
async def test_client_credentials_grant_and_cache() -> None:
    key = "spotify"
    spec = VENDOR_SPECS[key]
    credentials = _creds(spec)
    credentials["access_token"] = ""
    credentials["expires_at"] = ""
    client = AsyncMock()
    client.request.side_effect = [
        FakeResponse(payload={"access_token": "cc-token", "expires_in": 3600}),
        FakeResponse(payload=_API_RESPONSE),
        FakeResponse(payload=_API_RESPONSE),
    ]

    connector = _connector_for(key)
    with patch(
        "app.connectors.oauth2_rest.get_safe_http_client", return_value=client
    ):
        first = await connector.op_execute(
            "search", {"params": {"q": "ambient"}}, {"credentials": {key: credentials}}
        )
        second = await connector.op_execute(
            "search", {"params": {"q": "ambient"}}, {"credentials": {key: credentials}}
        )

    assert first["success"] is True
    assert second["success"] is True
    assert client.request.await_count == 3  # token + two API calls, token cached

    token_call = client.request.await_args_list[0]
    assert token_call.args[0] == "POST"
    assert token_call.args[1] == spec.token_url
    assert token_call.kwargs["data"] == {"grant_type": "client_credentials"}
    assert token_call.kwargs.get("json") is None
    assert token_call.kwargs["headers"]["Authorization"] == (
        "Basic " + base64.b64encode(b"test-client-id:test-client-secret").decode()
    )
    assert client.request.await_args_list[1].kwargs["headers"][
        "Authorization"
    ] == "Bearer cc-token"
    assert client.request.await_args_list[2].kwargs["headers"][
        "Authorization"
    ] == "Bearer cc-token"


@pytest.mark.asyncio
async def test_401_triggers_exactly_one_refresh_and_retry() -> None:
    key = "help_scout"
    spec = VENDOR_SPECS[key]
    credentials = _creds(spec)  # valid static token plus refresh material
    client = AsyncMock()
    client.request.side_effect = [
        FakeResponse(401, {"error": "expired_token"}),
        FakeResponse(payload=_TOKEN_RESPONSE),
        FakeResponse(payload=_API_RESPONSE),
    ]

    with patch(
        "app.connectors.oauth2_rest.get_safe_http_client", return_value=client
    ):
        result = await _connector_for(key).op_execute(
            "list_conversations",
            {"params": {}},
            {"credentials": {key: credentials}},
        )

    assert result["success"] is True
    assert client.request.await_count == 3
    assert client.request.await_args_list[0].args[1] == (
        "https://api.helpscout.net/v2/conversations"
    )
    assert client.request.await_args_list[1].args[1] == spec.token_url
    assert client.request.await_args_list[2].kwargs["headers"][
        "Authorization"
    ] == "Bearer fresh-access-token"
    token_calls = [
        call
        for call in client.request.await_args_list
        if call.args[1] == spec.token_url
    ]
    assert len(token_calls) == 1


@pytest.mark.asyncio
async def test_second_401_after_refresh_fails_auth() -> None:
    key = "help_scout"
    spec = VENDOR_SPECS[key]
    credentials = _creds(spec)
    client = AsyncMock()
    client.request.side_effect = [
        FakeResponse(401, {"error": "expired_token"}),
        FakeResponse(payload=_TOKEN_RESPONSE),
        FakeResponse(401, {"error": "still_expired"}),
    ]

    with patch(
        "app.connectors.oauth2_rest.get_safe_http_client", return_value=client
    ):
        with pytest.raises(ConnectorError) as exc_info:
            await _connector_for(key).op_execute(
                "list_conversations",
                {"params": {}},
                {"credentials": {key: credentials}},
            )

    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value
    assert client.request.await_count == 3


@pytest.mark.parametrize("key", sorted(VENDOR_SPECS))
@pytest.mark.asyncio
async def test_missing_or_blank_credentials_fail_with_auth_failed(key: str) -> None:
    spec = VENDOR_SPECS[key]
    operation_key = next(iter(spec.operations))
    operation = spec.operations[operation_key]
    blank = {field: "" for field in spec.credential_fields}
    connector = _connector_for(key)

    assert await connector.connect(blank) is False

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            operation_key,
            {"params": _params(spec, operation)},
            {"credentials": {key: blank}},
        )
    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value


@pytest.mark.asyncio
async def test_endpoint_url_payload_is_ignored() -> None:
    key = "help_scout"
    spec = VENDOR_SPECS[key]
    credentials = _creds(spec)
    client = AsyncMock()
    client.request.return_value = FakeResponse(payload=_API_RESPONSE)

    with patch(
        "app.connectors.oauth2_rest.get_safe_http_client", return_value=client
    ):
        result = await _connector_for(key).op_execute(
            "list_conversations",
            {
                "params": {},
                "endpoint_url": "https://evil.example/steal",
            },
            {"credentials": {key: credentials}},
        )

    assert result["success"] is True
    method, url = client.request.await_args.args
    assert method == "GET"
    assert url == "https://api.helpscout.net/v2/conversations"
    assert "evil.example" not in url
    assert "endpoint_url" not in url


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (400, ConnectorErrorCode.BAD_REQUEST, False),
        (403, ConnectorErrorCode.FORBIDDEN, False),
        (404, ConnectorErrorCode.NOT_FOUND, False),
        (429, ConnectorErrorCode.RATE_LIMITED, True),
        (500, ConnectorErrorCode.UNAVAILABLE, True),
        (503, ConnectorErrorCode.UNAVAILABLE, True),
    ],
)
@pytest.mark.asyncio
async def test_http_status_maps_to_typed_connector_error(
    status: int, code: ConnectorErrorCode, retryable: bool
) -> None:
    key = "help_scout"
    spec = VENDOR_SPECS[key]
    credentials = _creds(spec)
    client = AsyncMock()
    client.request.return_value = FakeResponse(status, {"error": "failed"})

    with patch(
        "app.connectors.oauth2_rest.get_safe_http_client", return_value=client
    ):
        with pytest.raises(ConnectorError) as exc_info:
            await _connector_for(key).op_execute(
                "get_current_user",
                {"params": {}},
                {"credentials": {key: credentials}},
            )

    assert exc_info.value.code == code.value
    assert exc_info.value.retryable is retryable


@pytest.mark.asyncio
async def test_401_without_refresh_material_maps_to_auth_failed() -> None:
    key = "help_scout"
    spec = VENDOR_SPECS[key]
    credentials = _creds(spec)
    credentials["refresh_token"] = ""
    client = AsyncMock()
    client.request.return_value = FakeResponse(401, {"error": "bad_token"})

    with patch(
        "app.connectors.oauth2_rest.get_safe_http_client", return_value=client
    ):
        with pytest.raises(ConnectorError) as exc_info:
            await _connector_for(key).op_execute(
                "get_current_user",
                {"params": {}},
                {"credentials": {key: credentials}},
            )

    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value
    assert client.request.await_count == 1


@pytest.mark.asyncio
async def test_api_timeout_maps_to_timeout() -> None:
    key = "help_scout"
    spec = VENDOR_SPECS[key]
    credentials = _creds(spec)
    client = AsyncMock()
    client.request.side_effect = httpx.TimeoutException("timed out")

    with patch(
        "app.connectors.oauth2_rest.get_safe_http_client", return_value=client
    ):
        with pytest.raises(ConnectorError) as exc_info:
            await _connector_for(key).op_execute(
                "get_current_user",
                {"params": {}},
                {"credentials": {key: credentials}},
            )

    assert exc_info.value.code == ConnectorErrorCode.TIMEOUT.value
    assert exc_info.value.retryable is True


@pytest.mark.asyncio
async def test_token_endpoint_rejection_maps_to_auth_failed() -> None:
    key = "help_scout"
    spec = VENDOR_SPECS[key]
    credentials = _creds(spec)
    credentials["access_token"] = ""
    credentials["expires_at"] = ""
    client = AsyncMock()
    client.request.return_value = FakeResponse(400, {"error": "invalid_grant"})

    with patch(
        "app.connectors.oauth2_rest.get_safe_http_client", return_value=client
    ):
        with pytest.raises(ConnectorError) as exc_info:
            await _connector_for(key).op_execute(
                "get_current_user",
                {"params": {}},
                {"credentials": {key: credentials}},
            )

    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value
    assert client.request.await_count == 1


@pytest.mark.asyncio
async def test_token_url_can_be_overridden_for_tenant_specific_endpoint() -> None:
    key = "microsoft_to_do"
    spec = VENDOR_SPECS[key]
    credentials = _creds(spec)
    credentials["access_token"] = ""
    credentials["expires_at"] = ""
    override = (
        "https://login.microsoftonline.com/contoso.onmicrosoft.com/"
        "oauth2/v2.0/token"
    )
    credentials["token_url"] = override
    client = AsyncMock()
    client.request.side_effect = [
        FakeResponse(payload=_TOKEN_RESPONSE),
        FakeResponse(payload=_API_RESPONSE),
    ]

    with patch(
        "app.connectors.oauth2_rest.get_safe_http_client", return_value=client
    ):
        result = await _connector_for(key).op_execute(
            "list_lists",
            {"params": {}},
            {"credentials": {key: credentials}},
        )

    assert result["success"] is True
    assert client.request.await_args_list[0].args[1] == override
    token_body = client.request.await_args_list[0].kwargs["data"]
    assert token_body["scope"] == "https://graph.microsoft.com/.default"


def test_batch27_definitions_are_native_beta_with_token_url_override() -> None:
    pairs = build_batch27_connectors()
    assert {connector.spec.key for connector, _ in pairs} == set(VENDOR_SPECS)
    assert BATCH27_CATALOG_KEYS == frozenset(VENDOR_SPECS)
    assert set(UNSUPPORTED_BATCH27_KEYS).isdisjoint(VENDOR_SPECS)

    for connector, definition in pairs:
        key = connector.spec.key
        assert 2 <= len(definition.operations) <= 5
        assert definition.lifecycle_status == "beta"
        assert definition.metadata["implementation"] == "native"
        assert definition.metadata["batch"] == "catalog_conversion_27"
        credential_type = definition.credential_types[key]
        properties = credential_type.validation_schema["properties"]
        assert "token_url" in properties
        assert "endpoint_url" not in properties
        for field in ("client_id", "client_secret"):
            assert field in properties
        if connector.spec.grant_type == "refresh_token":
            assert "refresh_token" in properties
