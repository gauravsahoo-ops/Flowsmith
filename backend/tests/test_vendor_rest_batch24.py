"""Contract tests for native catalog-conversion batch 24."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app.connectors import ConnectorError, ConnectorErrorCode
from app.connectors.vendor_rest import VendorRESTConnector
from app.connectors.vendor_rest_batch24 import (
    BATCH24_CATALOG_KEYS,
    UNSUPPORTED_BATCH24_KEYS,
    VENDOR_SPECS,
    build_batch24_connectors,
)


class FakeResponse:
    status_code = 200
    text = '{"ok": true}'

    def json(self) -> dict[str, Any]:
        return {"ok": True}


_PARAM_VALUES: dict[str, str] = {
    "event_id": "event1",
    "host": "vendor.example.com",
    "project_id": "project1",
    "table_name": "table1",
}

_OPERATION_CASES = sorted(
    (key, operation_key)
    for key, spec in VENDOR_SPECS.items()
    for operation_key in spec.operations
)


def _pairs():
    return build_batch24_connectors()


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
    }
    return {field: values[field] for field in spec.credential_fields}


@pytest.mark.parametrize(("key", "operation_key"), _OPERATION_CASES)
@pytest.mark.asyncio
async def test_every_batch24_operation_makes_a_fixed_host_request(key, operation_key):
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
        assert headers["Authorization"] == "Bearer " + (credentials.get("access_token") or credentials.get("api_key"))
    elif spec.auth_kind == "header":
        assert headers[spec.auth_header] == spec.auth_prefix + "test-api-key"
    elif spec.auth_kind == "query":
        assert request_kwargs["params"]["api_key"] == "test-api-key"
        assert "Authorization" not in headers
    for name, template in spec.extra_query.items():
        assert request_kwargs["params"][name] == template.format(**values)

    if operation.method in {"POST", "PUT", "PATCH"}:
        assert request_kwargs["json"] == {"name": "test"}
    else:
        assert request_kwargs["json"] is None


@pytest.mark.parametrize("key", sorted(VENDOR_SPECS))
@pytest.mark.asyncio
async def test_batch24_connectors_require_credentials(key):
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


def test_batch24_keys_are_not_catalog_only_after_registration():
    assert BATCH24_CATALOG_KEYS == frozenset(VENDOR_SPECS)
    assert "google_ads" in UNSUPPORTED_BATCH24_KEYS
    assert "aws_iam" in UNSUPPORTED_BATCH24_KEYS
