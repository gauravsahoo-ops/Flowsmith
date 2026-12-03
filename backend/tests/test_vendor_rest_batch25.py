"""Contract tests for native catalog-conversion batch 25."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app.connectors import ConnectorError, ConnectorErrorCode
from app.connectors.vendor_rest import VendorRESTConnector
from app.connectors.vendor_rest_batch25 import (
    BATCH25_CATALOG_KEYS,
    UNSUPPORTED_BATCH25_KEYS,
    VENDOR_SPECS,
    build_batch25_connectors,
)


class FakeResponse:
    status_code = 200
    text = '{"ok": true}'

    def json(self) -> dict[str, Any]:
        return {"ok": True}


_PARAM_VALUES: dict[str, str] = {
    "host": "vendor.example.com",
}

_OPERATION_CASES = sorted(
    (key, operation_key)
    for key, spec in VENDOR_SPECS.items()
    for operation_key in spec.operations
)


def _pairs():
    return build_batch25_connectors()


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
        "token": "test-push-token",
        "user": "test-user-key",
    }
    return {field: values[field] for field in spec.credential_fields}


@pytest.mark.parametrize(("key", "operation_key"), _OPERATION_CASES)
@pytest.mark.asyncio
async def test_every_batch25_operation_makes_a_fixed_host_request(key, operation_key):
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
    elif spec.auth_kind == "header" and spec.auth_value_template:
        assert headers[spec.auth_header] == spec.auth_value_template.format(**values)
    elif spec.auth_kind == "header":
        assert headers[spec.auth_header] == spec.auth_prefix + "test-api-key"
    elif spec.auth_kind == "none":
        assert "Authorization" not in headers

    if operation.method in {"POST", "PUT", "PATCH"}:
        if spec.body_format == "form":
            expected = {"name": "test"}
            expected.update({k: v.format(**values) for k, v in spec.extra_body.items()})
            assert request_kwargs["data"] == expected
            assert request_kwargs["json"] is None
        else:
            expected = {"name": "test"}
            expected.update({k: v.format(**values) for k, v in spec.extra_body.items()})
            assert request_kwargs["json"] == expected
    else:
        assert request_kwargs["json"] is None


@pytest.mark.parametrize("key", sorted(VENDOR_SPECS))
@pytest.mark.asyncio
async def test_batch25_connectors_require_credentials(key):
    spec = VENDOR_SPECS[key]
    connector = _connector_for(key)
    operation = next(iter(spec.operations.values()))
    blank = {field: "" for field in spec.credential_fields}
    if spec.auth_kind == "none":
        assert await connector.connect(blank) is False
        return
    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            operation.key,
            {"params": _params(spec)},
            {"credentials": {spec.key: blank}},
        )
    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value


def test_batch25_keys_are_not_catalog_only_after_registration():
    assert BATCH25_CATALOG_KEYS == frozenset(VENDOR_SPECS)
    assert "google_ads" in UNSUPPORTED_BATCH25_KEYS
    assert "aws_iam" in UNSUPPORTED_BATCH25_KEYS
