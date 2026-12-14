"""Contract tests for native OAuth2 catalog-conversion batch 34."""

from __future__ import annotations

import base64
import json
import time
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.connectors import ConnectorError, ConnectorErrorCode
from app.connectors.oauth2_rest_batch2 import OAuth2RESTBatch2Connector
from app.connectors.vendor_rest_batch34 import (
    BATCH34_CATALOG_KEYS,
    UNSUPPORTED_BATCH34_KEYS,
    VENDOR_SPECS,
    build_batch34_connectors,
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
    "client_id": "client-1",
    "contact_id": "contact-1",
    "guid": "2b6b673f-2c55-46fc-935a-5836eae9b9db",
    "location_id": "location-1",
    "member_id": "member-1",
    "order_id": "ORDER-1",
    "page_id": "page-1",
    "form_id": "form-1",
    "lead_id": "lead-1",
    "ad_account_id": "12345",
    "campaign_id": "67890",
    "campaign_group_id": "11223",
    "lead_form_id": "44556",
    "lead_response_id": "lead-response-1",
    "subscription_id": "I-SUB-1",
    "ticket_id": "12345",
}

_OPERATION_CASES = sorted(
    (key, operation_key)
    for key, spec in VENDOR_SPECS.items()
    for operation_key in spec.operations
)

_TENANT_HOST_KEYS = ("halo_p_s_a", "venafi_tls_protect_datacenter")


def _connector_for(key: str) -> OAuth2RESTBatch2Connector:
    for connector, _definition in build_batch34_connectors():
        if connector.spec.key == key:
            return connector
    raise AssertionError(f"Missing connector for {key}")


def _params(operation) -> dict[str, str]:
    required = set(operation.requires)
    missing = required - set(_PATH_VALUES)
    assert not missing, f"Test parameter values missing for: {sorted(missing)}"
    return {name: _PATH_VALUES[name] for name in required}


def _creds(spec) -> dict[str, str]:
    values = {
        "access_token": "test-access-token",
        "app_id": "test-app-id",
        "app_secret": "test-app-secret",
        "client_id": "test-client-id",
        "client_secret": "test-client-secret",
        "expires_at": str(time.time() + 3600),
        "host": "tenant.example.com",
        "password": "test-password",
        "redirect_uri": "https://app.example/oauth/callback",
        "refresh_token": "test-refresh-token",
        "scope": "certificate:manage",
        "static_token": "false",
        "tenant": "acme",
        "user_type": "Location",
        "username": "api-user",
    }
    missing = [field for field in spec.credential_fields if field not in values]
    assert not missing, f"Test credential values missing for: {missing}"
    return {field: values[field] for field in spec.credential_fields}


def _values(spec, params: dict[str, str]) -> dict[str, str]:
    return {**_creds(spec), **params}


def _expected_url(spec, operation, params: dict[str, str]) -> str:
    values = _values(spec, params)
    return (
        spec.base_url.format(**values).rstrip("/")
        + operation.path.format(**values)
    )


def _token_url(spec, credentials: dict[str, str]) -> str:
    return spec.token_url.format(**credentials)


def _patch_client(client):
    return patch(
        "app.connectors.oauth2_rest.get_safe_http_client", return_value=client
    )


@pytest.mark.parametrize(("key", "operation_key"), _OPERATION_CASES)
@pytest.mark.asyncio
async def test_every_batch34_operation_makes_a_fixed_host_request(
    key: str, operation_key: str
) -> None:
    spec = VENDOR_SPECS[key]
    operation = spec.operations[operation_key]
    params = _params(operation)
    credentials = _creds(spec)
    client = AsyncMock()
    if spec.grant_type == "fb_exchange_token":
        client.request.side_effect = [
            FakeResponse(payload=_TOKEN_RESPONSE),
            FakeResponse(payload=_API_RESPONSE),
        ]
    else:
        client.request.return_value = FakeResponse(payload=_API_RESPONSE)

    with _patch_client(client):
        result = await _connector_for(key).op_execute(
            operation_key,
            {"params": params, "body": {"name": "test"}},
            {"credentials": {key: credentials}},
        )

    assert result["success"] is True
    assert result["connector"] == key
    assert result["operation"] == operation_key

    if spec.grant_type == "fb_exchange_token":
        token_call = client.request.await_args_list[0]
        assert token_call.args[0] == "GET"
        assert token_call.args[1] == _token_url(spec, credentials)
        assert token_call.kwargs.get("data") is None
        assert token_call.kwargs.get("json") is None

    api_call = client.request.await_args_list[-1]
    method, url = api_call.args
    assert method == operation.method
    assert url == _expected_url(spec, operation, params)
    assert "endpoint_url" not in url
    assert url.startswith("https://")

    request_kwargs = api_call.kwargs
    headers = request_kwargs["headers"]
    expected_token = (
        "fresh-access-token"
        if spec.grant_type == "fb_exchange_token"
        else "test-access-token"
    )
    assert headers["Authorization"] == f"Bearer {expected_token}"
    for header_name, template in spec.extra_headers:
        assert headers[header_name] == template.format(
            **_values(spec, params)
        )

    if operation.method == "GET":
        assert request_kwargs["json"] is None
    else:
        assert request_kwargs["json"] == {"name": "test"}


@pytest.mark.asyncio
async def test_high_level_refresh_grant_and_version_header() -> None:
    key = "high_level"
    spec = VENDOR_SPECS[key]
    credentials = _creds(spec)
    credentials["access_token"] = ""
    credentials["expires_at"] = ""
    client = AsyncMock()
    client.request.side_effect = [
        FakeResponse(payload=_TOKEN_RESPONSE),
        FakeResponse(payload=_API_RESPONSE),
    ]

    with _patch_client(client):
        result = await _connector_for(key).op_execute(
            "get_contact",
            {"params": {"contact_id": "contact-1"}},
            {"credentials": {key: credentials}},
        )

    assert result["success"] is True
    assert client.request.await_count == 2

    token_call = client.request.await_args_list[0]
    assert token_call.args == ("POST", spec.token_url)
    assert token_call.kwargs["headers"]["Content-Type"] == (
        "application/x-www-form-urlencoded"
    )
    assert token_call.kwargs.get("json") is None
    token_body = token_call.kwargs["data"]
    assert token_body["grant_type"] == "refresh_token"
    assert token_body["refresh_token"] == "test-refresh-token"
    assert token_body["client_id"] == "test-client-id"
    assert token_body["client_secret"] == "test-client-secret"
    assert token_body["user_type"] == "Location"
    assert token_body["redirect_uri"] == "https://app.example/oauth/callback"

    api_call = client.request.await_args_list[1]
    assert api_call.args[1] == (
        "https://services.leadconnectorhq.com/contacts/contact-1"
    )
    assert api_call.kwargs["headers"]["Authorization"] == (
        "Bearer fresh-access-token"
    )
    assert api_call.kwargs["headers"]["Version"] == "2021-07-28"


@pytest.mark.asyncio
async def test_halo_client_credentials_uses_tenant_token_endpoint() -> None:
    key = "halo_p_s_a"
    spec = VENDOR_SPECS[key]
    credentials = _creds(spec)
    credentials["access_token"] = ""
    credentials["expires_at"] = ""
    client = AsyncMock()
    client.request.side_effect = [
        FakeResponse(payload=_TOKEN_RESPONSE),
        FakeResponse(payload=_API_RESPONSE),
    ]

    with _patch_client(client):
        result = await _connector_for(key).op_execute(
            "list_tickets",
            {"params": {"page_no": 1}},
            {"credentials": {key: credentials}},
        )

    assert result["success"] is True
    token_call = client.request.await_args_list[0]
    assert token_call.args == (
        "POST", "https://tenant.example.com/auth/token"
    )
    assert token_call.kwargs["params"] == {"tenant": "acme"}
    assert token_call.kwargs["data"] == {
        "grant_type": "client_credentials",
        "client_id": "test-client-id",
        "client_secret": "test-client-secret",
        "scope": "all",
    }
    api_call = client.request.await_args_list[1]
    assert api_call.args[1] == "https://tenant.example.com/api/Tickets"
    assert api_call.kwargs["headers"]["Authorization"] == (
        "Bearer fresh-access-token"
    )


@pytest.mark.asyncio
async def test_halo_omits_tenant_for_self_hosted_instances() -> None:
    key = "halo_p_s_a"
    spec = VENDOR_SPECS[key]
    credentials = _creds(spec)
    credentials["access_token"] = ""
    credentials["expires_at"] = ""
    credentials["tenant"] = ""
    client = AsyncMock()
    client.request.side_effect = [
        FakeResponse(payload=_TOKEN_RESPONSE),
        FakeResponse(payload=_API_RESPONSE),
    ]

    with _patch_client(client):
        await _connector_for(key).op_execute(
            "list_tickets",
            {"params": {}},
            {"credentials": {key: credentials}},
        )

    assert client.request.await_args_list[0].kwargs["params"] is None


@pytest.mark.asyncio
async def test_paypal_client_credentials_uses_basic_auth() -> None:
    key = "pay_pal"
    spec = VENDOR_SPECS[key]
    credentials = _creds(spec)
    credentials["access_token"] = ""
    credentials["expires_at"] = ""
    client = AsyncMock()
    client.request.side_effect = [
        FakeResponse(payload=_TOKEN_RESPONSE),
        FakeResponse(payload=_API_RESPONSE),
    ]

    with _patch_client(client):
        result = await _connector_for(key).op_execute(
            "get_order",
            {"params": {"order_id": "ORDER-1"}},
            {"credentials": {key: credentials}},
        )

    assert result["success"] is True
    token_call = client.request.await_args_list[0]
    assert token_call.args == (
        "POST", "https://api-m.paypal.com/v1/oauth2/token"
    )
    expected_basic = "Basic " + base64.b64encode(
        b"test-client-id:test-client-secret"
    ).decode("ascii")
    assert token_call.kwargs["headers"]["Authorization"] == expected_basic
    assert token_call.kwargs["data"] == {"grant_type": "client_credentials"}
    assert "client_secret" not in token_call.kwargs["data"]

    api_call = client.request.await_args_list[1]
    assert api_call.args[1] == (
        "https://api-m.paypal.com/v2/checkout/orders/ORDER-1"
    )
    assert api_call.kwargs["headers"]["Authorization"] == (
        "Bearer fresh-access-token"
    )


@pytest.mark.asyncio
async def test_bitwarden_client_credentials_requests_organization_scope() -> None:
    key = "bitwarden"
    spec = VENDOR_SPECS[key]
    credentials = _creds(spec)
    credentials["access_token"] = ""
    credentials["expires_at"] = ""
    client = AsyncMock()
    client.request.side_effect = [
        FakeResponse(payload=_TOKEN_RESPONSE),
        FakeResponse(payload=_API_RESPONSE),
    ]

    with _patch_client(client):
        result = await _connector_for(key).op_execute(
            "list_members",
            {"params": {}},
            {"credentials": {key: credentials}},
        )

    assert result["success"] is True
    token_call = client.request.await_args_list[0]
    assert token_call.args == (
        "POST", "https://identity.bitwarden.com/connect/token"
    )
    assert token_call.kwargs["data"] == {
        "grant_type": "client_credentials",
        "client_id": "test-client-id",
        "client_secret": "test-client-secret",
        "scope": "api.organization",
    }
    api_call = client.request.await_args_list[1]
    assert api_call.args[1] == "https://api.bitwarden.com/public/members"
    assert api_call.kwargs["headers"]["Authorization"] == (
        "Bearer fresh-access-token"
    )


@pytest.mark.asyncio
async def test_venafi_uses_json_password_grant_and_epoch_expiry() -> None:
    key = "venafi_tls_protect_datacenter"
    spec = VENDOR_SPECS[key]
    credentials = _creds(spec)
    credentials["access_token"] = ""
    credentials["expires_at"] = ""
    expires = int(time.time()) + 3600
    client = AsyncMock()
    client.request.side_effect = [
        FakeResponse(
            payload={
                "access_token": "venafi-access-token",
                "refresh_token": "venafi-refresh-token",
                "expires": expires,
            }
        ),
        FakeResponse(payload=_API_RESPONSE),
    ]

    with _patch_client(client):
        result = await _connector_for(key).op_execute(
            "list_certificates",
            {"params": {}},
            {"credentials": {key: credentials}},
        )

    assert result["success"] is True
    token_call = client.request.await_args_list[0]
    assert token_call.args == (
        "POST", "https://tenant.example.com/vedauth/authorize/oauth"
    )
    assert token_call.kwargs["headers"]["Content-Type"] == "application/json"
    assert token_call.kwargs.get("data") is None
    token_body = token_call.kwargs["json"]
    assert token_body["grant_type"] == "password"
    assert token_body["client_id"] == "test-client-id"
    assert token_body["username"] == "api-user"
    assert token_body["password"] == "test-password"
    assert token_body["scope"] == "certificate:manage"

    api_call = client.request.await_args_list[1]
    assert api_call.args[1] == (
        "https://tenant.example.com/vedsdk/certificates"
    )
    assert api_call.kwargs["headers"]["Authorization"] == (
        "Bearer venafi-access-token"
    )


@pytest.mark.asyncio
async def test_facebook_exchanges_short_lived_token_for_long_lived() -> None:
    key = "facebook_graph_api"
    spec = VENDOR_SPECS[key]
    credentials = _creds(spec)
    client = AsyncMock()
    client.request.side_effect = [
        FakeResponse(
            payload={
                "access_token": "long-lived-token",
                "token_type": "bearer",
                "expires_in": 5183944,
            }
        ),
        FakeResponse(payload=_API_RESPONSE),
    ]

    with _patch_client(client):
        result = await _connector_for(key).op_execute(
            "get_me",
            {"params": {"fields": "id,name"}},
            {"credentials": {key: credentials}},
        )

    assert result["success"] is True
    assert client.request.await_count == 2
    token_call = client.request.await_args_list[0]
    assert token_call.args == (
        "GET", "https://graph.facebook.com/v20.0/oauth/access_token"
    )
    assert token_call.kwargs.get("data") is None
    assert token_call.kwargs.get("json") is None
    assert token_call.kwargs["params"] == {
        "grant_type": "fb_exchange_token",
        "client_id": "test-app-id",
        "client_secret": "test-app-secret",
        "fb_exchange_token": "test-access-token",
    }

    api_call = client.request.await_args_list[1]
    assert api_call.args == ("GET", "https://graph.facebook.com/v20.0/me")
    assert api_call.kwargs["headers"]["Authorization"] == (
        "Bearer long-lived-token"
    )
    assert "test-access-token" not in api_call.args[1]


@pytest.mark.parametrize("key", sorted(VENDOR_SPECS))
@pytest.mark.asyncio
async def test_401_triggers_exactly_one_refresh_and_retry(key: str) -> None:
    spec = VENDOR_SPECS[key]
    operation_key = next(iter(spec.operations))
    operation = spec.operations[operation_key]
    credentials = _creds(spec)
    credentials["access_token"] = "stale-token"
    initial_exchange = spec.grant_type == "fb_exchange_token"

    client = AsyncMock()
    responses = [
        FakeResponse(401, {"error": "expired_token"}),
        FakeResponse(payload=_TOKEN_RESPONSE),
        FakeResponse(payload=_API_RESPONSE),
    ]
    if initial_exchange:
        responses.insert(0, FakeResponse(payload=_TOKEN_RESPONSE))
    client.request.side_effect = responses

    with _patch_client(client):
        result = await _connector_for(key).op_execute(
            operation_key,
            {"params": _params(operation)},
            {"credentials": {key: credentials}},
        )

    assert result["success"] is True
    calls = client.request.await_args_list
    assert len(calls) == (4 if initial_exchange else 3)
    token_calls = [
        call for call in calls
        if call.args[1] == _token_url(spec, credentials)
    ]
    assert len(token_calls) == (2 if initial_exchange else 1)
    assert calls[-1].kwargs["headers"]["Authorization"] == (
        "Bearer fresh-access-token"
    )


@pytest.mark.asyncio
async def test_second_401_after_refresh_fails_auth() -> None:
    key = "high_level"
    spec = VENDOR_SPECS[key]
    credentials = _creds(spec)
    client = AsyncMock()
    client.request.side_effect = [
        FakeResponse(401, {"error": "expired_token"}),
        FakeResponse(payload=_TOKEN_RESPONSE),
        FakeResponse(401, {"error": "still_expired"}),
    ]

    with _patch_client(client):
        with pytest.raises(ConnectorError) as exc_info:
            await _connector_for(key).op_execute(
                "list_contacts",
                {"params": {}},
                {"credentials": {key: credentials}},
            )

    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value
    assert client.request.await_count == 3
    token_calls = [
        call for call in client.request.await_args_list
        if call.args[1] == spec.token_url
    ]
    assert len(token_calls) == 1


@pytest.mark.parametrize("key", sorted(VENDOR_SPECS))
@pytest.mark.asyncio
async def test_missing_or_blank_credentials_fail_with_auth_failed(
    key: str,
) -> None:
    spec = VENDOR_SPECS[key]
    operation_key = next(iter(spec.operations))
    operation = spec.operations[operation_key]
    blank = {field: "" for field in spec.credential_fields}
    connector = _connector_for(key)

    assert await connector.connect(blank) is False

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            operation_key,
            {"params": _params(operation)},
            {"credentials": {key: blank}},
        )
    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value


@pytest.mark.parametrize("key", sorted(VENDOR_SPECS))
@pytest.mark.asyncio
async def test_endpoint_url_payload_is_ignored(key: str) -> None:
    spec = VENDOR_SPECS[key]
    operation_key = next(iter(spec.operations))
    operation = spec.operations[operation_key]
    credentials = _creds(spec)
    client = AsyncMock()
    if spec.grant_type == "fb_exchange_token":
        client.request.side_effect = [
            FakeResponse(payload=_TOKEN_RESPONSE),
            FakeResponse(payload=_API_RESPONSE),
        ]
    else:
        client.request.return_value = FakeResponse(payload=_API_RESPONSE)

    with _patch_client(client):
        result = await _connector_for(key).op_execute(
            operation_key,
            {
                "params": _params(operation),
                "endpoint_url": "https://evil.example/steal",
            },
            {"credentials": {key: credentials}},
        )

    assert result["success"] is True
    api_call = client.request.await_args_list[-1]
    assert api_call.args[1] == _expected_url(spec, operation, _params(operation))
    assert "evil.example" not in api_call.args[1]
    assert "endpoint_url" not in api_call.args[1]


@pytest.mark.parametrize("key", _TENANT_HOST_KEYS)
@pytest.mark.asyncio
async def test_tenant_host_rejects_scheme_and_path(key: str) -> None:
    spec = VENDOR_SPECS[key]
    operation_key = next(iter(spec.operations))
    credentials = _creds(spec)
    credentials["host"] = "https://evil.example/path"
    client = AsyncMock()

    with _patch_client(client):
        with pytest.raises(ConnectorError) as exc_info:
            await _connector_for(key).op_execute(
                operation_key,
                {"params": {}},
                {"credentials": {key: credentials}},
            )

    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    client.request.assert_not_awaited()


@pytest.mark.parametrize("key", _TENANT_HOST_KEYS)
@pytest.mark.asyncio
async def test_tenant_host_accepts_dns_name_with_port(key: str) -> None:
    spec = VENDOR_SPECS[key]
    operation_key = next(iter(spec.operations))
    credentials = _creds(spec)
    credentials["host"] = "tenant.example.com:8443"
    client = AsyncMock()
    client.request.return_value = FakeResponse(payload=_API_RESPONSE)

    with _patch_client(client):
        result = await _connector_for(key).op_execute(
            operation_key,
            {"params": {}},
            {"credentials": {key: credentials}},
        )

    assert result["success"] is True
    assert client.request.await_args.args[1].startswith(
        "https://tenant.example.com:8443/"
    )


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
    key = "high_level"
    spec = VENDOR_SPECS[key]
    credentials = _creds(spec)
    client = AsyncMock()
    client.request.return_value = FakeResponse(status, {"error": "failed"})

    with _patch_client(client):
        with pytest.raises(ConnectorError) as exc_info:
            await _connector_for(key).op_execute(
                "get_contact",
                {"params": {"contact_id": "contact-1"}},
                {"credentials": {key: credentials}},
            )

    assert exc_info.value.code == code.value
    assert exc_info.value.retryable is retryable


@pytest.mark.asyncio
async def test_token_endpoint_rejection_maps_to_auth_failed() -> None:
    key = "high_level"
    spec = VENDOR_SPECS[key]
    credentials = _creds(spec)
    credentials["access_token"] = ""
    credentials["expires_at"] = ""
    client = AsyncMock()
    client.request.return_value = FakeResponse(400, {"error": "invalid_grant"})

    with _patch_client(client):
        with pytest.raises(ConnectorError) as exc_info:
            await _connector_for(key).op_execute(
                "list_contacts",
                {"params": {}},
                {"credentials": {key: credentials}},
            )

    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value
    assert client.request.await_count == 1


@pytest.mark.asyncio
async def test_token_timeout_maps_to_timeout() -> None:
    key = "pay_pal"
    spec = VENDOR_SPECS[key]
    credentials = _creds(spec)
    credentials["access_token"] = ""
    credentials["expires_at"] = ""
    client = AsyncMock()
    client.request.side_effect = httpx.TimeoutException("timed out")

    with _patch_client(client):
        with pytest.raises(ConnectorError) as exc_info:
            await _connector_for(key).op_execute(
                "get_order",
                {"params": {"order_id": "ORDER-1"}},
                {"credentials": {key: credentials}},
            )

    assert exc_info.value.code == ConnectorErrorCode.TIMEOUT.value
    assert exc_info.value.retryable is True


@pytest.mark.asyncio
async def test_client_credentials_token_is_cached_between_calls() -> None:
    key = "pay_pal"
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
    with _patch_client(client):
        first = await connector.op_execute(
            "get_order",
            {"params": {"order_id": "ORDER-1"}},
            {"credentials": {key: credentials}},
        )
        second = await connector.op_execute(
            "get_order",
            {"params": {"order_id": "ORDER-1"}},
            {"credentials": {key: credentials}},
        )

    assert first["success"] is True
    assert second["success"] is True
    assert client.request.await_count == 3
    assert client.request.await_args_list[0].args[1] == spec.token_url
    assert client.request.await_args_list[1].kwargs["headers"][
        "Authorization"
    ] == "Bearer cc-token"
    assert client.request.await_args_list[2].kwargs["headers"][
        "Authorization"
    ] == "Bearer cc-token"


def test_batch34_definitions_are_native_beta_without_endpoint_url() -> None:
    pairs = build_batch34_connectors()
    assert {connector.spec.key for connector, _ in pairs} == set(VENDOR_SPECS)
    assert BATCH34_CATALOG_KEYS == frozenset(VENDOR_SPECS)
    assert set(UNSUPPORTED_BATCH34_KEYS).isdisjoint(VENDOR_SPECS)

    for connector, definition in pairs:
        key = connector.spec.key
        # LinkedIn Ads exposes the 11 read-only Advertising + Lead Sync
        # operations; the other batch-34 vendors stay deliberately small.
        max_operations = 12 if key in ("linkedin_ads", "meta_ads") else 5
        assert 2 <= len(definition.operations) <= max_operations
        assert set(definition.operations) == set(connector.spec.operations)
        assert definition.lifecycle_status == "beta"
        assert definition.metadata["implementation"] == "native"
        assert definition.metadata["batch"] == "catalog_conversion_34"
        assert definition.metadata["oauth2_grant"] == connector.spec.grant_type

        credential_type = definition.credential_types[key]
        properties = credential_type.validation_schema["properties"]
        assert "endpoint_url" not in properties
        assert "token_url" not in properties
        for field in connector.spec.credential_fields:
            assert field in properties
        assert set(credential_type.secret_fields) <= set(properties)
        assert credential_type.encryption_required is True

        if "{host}" in connector.spec.base_url:
            assert "host" in properties
        else:
            assert connector.spec.base_url.startswith("https://")
            assert "host" not in properties


def test_unsupported_batch34_keys_record_batch27_coverage() -> None:
    assert set(UNSUPPORTED_BATCH34_KEYS) == {
        "help_scout",
        "keap",
        "microsoft_to_do",
        "quick_books",
    }
    for reason in UNSUPPORTED_BATCH34_KEYS.values():
        assert "vendor_rest_batch27.py" in reason
