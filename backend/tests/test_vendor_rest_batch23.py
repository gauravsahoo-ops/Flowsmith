"""Contract tests for native catalog-conversion batch 23."""

from __future__ import annotations

import base64
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app.connectors import ConnectorError, ConnectorErrorCode
from app.connectors.vendor_rest import VendorRESTConnector
from app.connectors.vendor_rest_batch23 import (
    BATCH23_CATALOG_KEYS,
    UNSUPPORTED_BATCH23_KEYS,
    VENDOR_SPECS,
    build_batch23_connectors,
)


class FakeResponse:
    status_code = 200
    text = '{"ok": true}'

    def json(self) -> dict[str, Any]:
        return {"ok": True}


class UnauthorizedResponse(FakeResponse):
    status_code = 401
    text = '{"error": "unauthorized"}'


_PARAM_VALUES: dict[str, str] = {
    "board_id": "board1",
    "call_id": "call1",
    "contact_id": "contact1",
    "doc_id": "doc1",
    "domain": "acme",
    "host": "vendor.example.com",
    "list_id": "list1",
    "person_id": "person1",
    "realm": "acme.quickbase.com",
    "table_id": "table1",
    "topic_id": "42",
    "uid": "dashboard1",
    "user_id": "user1",
    "username": "test-user",
}

_OPERATION_CASES = sorted(
    (key, operation_key)
    for key, spec in VENDOR_SPECS.items()
    for operation_key in spec.operations
)


def _pairs():
    return build_batch23_connectors()


def _connector_for(key: str) -> VendorRESTConnector:
    for connector, _definition in _pairs():
        if connector.spec.key == key:
            return connector
    raise AssertionError(f"Missing connector for {key}")


def _params(spec) -> dict[str, str]:
    required = set(spec.extra_required)
    for operation in spec.operations.values():
        required.update(operation.requires)
    missing = required - set(_PARAM_VALUES)
    assert not missing, f"Test parameter values missing for: {sorted(missing)}"
    return {name: _PARAM_VALUES[name] for name in required}


def _creds(spec) -> dict[str, str]:
    values = {
        "access_token": "test-token",
        "api_key": "test-api-key",
        "api_secret": "test-api-secret",
        "realm": "acme.quickbase.com",
        "user_id": "user1",
        "username": "test-user",
    }
    return {field: values[field] for field in spec.credential_fields}


def _expected_basic_header(spec, credentials: dict[str, str]) -> str:
    username = spec.basic_user_literal or credentials.get(spec.basic_user_field, "")
    password = credentials.get(spec.basic_password_field) or spec.default_password
    return "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()


@pytest.mark.parametrize(("key", "operation_key"), _OPERATION_CASES)
@pytest.mark.asyncio
async def test_every_batch23_operation_makes_a_fixed_host_request(key, operation_key):
    spec = VENDOR_SPECS[key]
    connector = _connector_for(key)
    operation = spec.operations[operation_key]
    params = _params(spec)
    credentials = _creds(spec)
    client = AsyncMock()
    client.request.return_value = FakeResponse()

    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        result = await connector.op_execute(
            operation_key,
            {"params": params, "body": {"name": "test"}},
            {"credentials": {spec.key: credentials}},
        )

    assert result["success"] is True
    assert result["connector"] == key
    assert result["operation"] == operation_key

    method, url = client.request.await_args.args
    assert method == operation.method
    values = {**credentials, **params}
    expected_base = spec.base_url.format(**values).rstrip("/")
    expected_url = expected_base + operation.path.format(**values)
    assert url == expected_url
    assert "endpoint_url" not in url

    request_kwargs = client.request.await_args.kwargs
    headers = request_kwargs["headers"]
    if spec.auth_kind == "bearer":
        assert headers["Authorization"] == "Bearer test-token"
    elif spec.auth_kind == "basic":
        assert headers["Authorization"] == _expected_basic_header(spec, credentials)
    elif spec.auth_kind == "header":
        assert headers[spec.auth_header] == spec.auth_prefix + "test-api-key"
    elif spec.auth_kind == "query":
        assert request_kwargs["params"]["auth_token"] == "test-api-key"
        assert "Authorization" not in headers
    for header_name, template in spec.extra_headers.items():
        assert headers[header_name] == template.format(**values)

    if operation.method in {"POST", "PUT", "PATCH"}:
        assert request_kwargs["json"] == {"name": "test"}
    else:
        assert request_kwargs["json"] is None


@pytest.mark.parametrize("key", sorted(VENDOR_SPECS))
@pytest.mark.asyncio
async def test_batch23_connectors_require_credentials(key):
    spec = VENDOR_SPECS[key]
    connector = _connector_for(key)
    operation = next(iter(spec.operations.values()))
    blank = {field: "" for field in spec.credential_fields}
    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            operation.key,
            {"params": _params(spec)},
            {"credentials": {spec.key: blank}},
        )
    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value


def test_batch23_keys_are_not_catalog_only_after_registration():
    assert BATCH23_CATALOG_KEYS == frozenset(VENDOR_SPECS)
    assert "aws_s3" in UNSUPPORTED_BATCH23_KEYS
    assert "google_ads" in UNSUPPORTED_BATCH23_KEYS
