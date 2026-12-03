"""Contract tests for native catalog conversion batch 38.

Covers all seventeen former OpenAPI-generated keys: fixed hosts, auth,
operation coverage, required path fields, endpoint_url rejection, and
native-first registration shadowing the generated connectors.
"""

from __future__ import annotations

import importlib
import re
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app.connectors import ConnectorError, ConnectorErrorCode, ConnectorLifecycle
from app.connectors.openapi_emit import register_generated
from app.connectors.registry import ConnectorRegistry
from app.connectors.vendor_rest import VendorRESTConnector
from app.connectors.vendor_rest_batch38 import (
    BATCH38_CATALOG_KEYS,
    BATCH38_IMPLEMENTED_KEYS,
    DEFERRED_OPERATIONS,
    VENDOR_SPECS,
    build_batch38_connectors,
)


GENERATED_DIR = Path(__file__).resolve().parents[1] / "app" / "connectors" / "generated"

_EXPECTED_KEYS = frozenset({
    "coin_gecko",
    "dummy_json",
    "frankfurter",
    "httpbin",
    "json_placeholder",
    "open_meteo",
    "open_meteo_air",
    "open_meteo_climate",
    "open_meteo_elevation",
    "open_meteo_ensemble",
    "open_meteo_flood",
    "open_meteo_historical_weather",
    "open_meteo_marine",
    "open_meteo_seasonal",
    "open_notify",
    "open_router",
    "poke_api",
})

_PARAM_VALUES: dict[str, str] = {
    "id": "25",
    "date": "2024-01-15",
    "start_date": "2024-01-01",
    "end_date": "2024-01-31",
    "vs_currencies": "usd",
    "vs_currency": "usd",
    "query": "bitcoin",
    "q": "phone",
    "anything": "sample",
    "latitude": "52.52",
    "longitude": "13.41",
    "pokemon_id": "1",
}

_CREDENTIAL_VALUES: dict[str, str] = {
    "api_key": "test-coin-gecko-key",
    "access_token": "test-open-router-token",
}

_OPERATION_CASES = sorted(
    (key, operation_key)
    for key, spec in VENDOR_SPECS.items()
    for operation_key in spec.operations
)

_PATH_OPERATION_CASES = sorted(
    (key, operation_key)
    for key, spec in VENDOR_SPECS.items()
    for operation_key, operation in spec.operations.items()
    if "{" in operation.path
)

_AUTH_KEYS = ("coin_gecko", "open_router")


class FakeResponse:
    status_code = 200
    text = '{"ok": true}'
    headers: dict[str, str] = {}

    def json(self) -> dict[str, Any]:
        return {"ok": True}


def _pairs():
    return build_batch38_connectors()


def _connector_for(key: str) -> VendorRESTConnector:
    for connector, _definition in _pairs():
        if connector.spec.key == key:
            return connector
    raise AssertionError(f"Missing connector for {key}")


def _creds(spec) -> dict[str, str]:
    return {field: _CREDENTIAL_VALUES[field] for field in spec.credential_fields}


def _params(spec) -> dict[str, str]:
    required = set(spec.extra_required)
    for operation in spec.operations.values():
        required.update(operation.requires)
    missing = required - set(_PARAM_VALUES)
    assert not missing, f"Test parameter values missing for: {sorted(missing)}"
    return {name: _PARAM_VALUES[name] for name in required}


def _operation_params(operation) -> dict[str, str]:
    return {name: _PARAM_VALUES[name] for name in operation.requires}


def _generated_operations(key: str) -> dict[str, dict[str, Any]]:
    module = importlib.import_module(f"app.connectors.generated.gen_{key}_connector")
    return module.OPERATIONS


def _generated_provider(key: str):
    return importlib.import_module(f"app.connectors.generated.gen_{key}_provider")


def _payload(operation, params: dict[str, str]) -> dict[str, Any]:
    payload: dict[str, Any] = {"params": params}
    if operation.method in {"POST", "PUT", "PATCH"}:
        payload["body"] = {"name": "test"}
    return payload


# ---------------------------------------------------------------------------
# Catalog coverage
# ---------------------------------------------------------------------------


def test_batch38_catalog_is_the_full_generated_set():
    assert BATCH38_CATALOG_KEYS == _EXPECTED_KEYS
    assert BATCH38_IMPLEMENTED_KEYS == _EXPECTED_KEYS
    assert set(VENDOR_SPECS) == _EXPECTED_KEYS
    assert len(VENDOR_SPECS) == 17


@pytest.mark.parametrize("key", sorted(VENDOR_SPECS))
def test_batch38_base_url_and_auth_match_generated_provider(key):
    spec = VENDOR_SPECS[key]
    provider = _generated_provider(key)

    assert spec.base_url == provider.API_BASE
    expected_kind = {
        "api_key_header": "header",
        "api_key_query": "query",
        "bearer": "bearer",
        "basic": "basic",
        "none": "none",
    }[provider.AUTH_KIND]
    assert spec.auth_kind == expected_kind
    if expected_kind == "header":
        assert spec.auth_header == provider.AUTH_NAME
    if expected_kind == "bearer":
        assert spec.credential_fields == ("access_token",)
    elif expected_kind == "header":
        assert spec.credential_fields == ("api_key",)
    else:
        assert spec.credential_fields == ()


@pytest.mark.parametrize("key", sorted(VENDOR_SPECS))
def test_batch38_operations_exist_in_the_generated_surface(key):
    spec = VENDOR_SPECS[key]
    generated = _generated_operations(key)
    deferred = set(DEFERRED_OPERATIONS.get(key, ()))

    assert set(spec.operations).isdisjoint(deferred)
    assert set(spec.operations) | deferred == set(generated)
    for operation_key, operation in spec.operations.items():
        generated_operation = generated[operation_key]
        assert operation.method == generated_operation["method"]
        assert operation.path == generated_operation["path"]


def test_batch38_deferred_operations_account_for_every_generated_operation():
    generated_total = sum(len(_generated_operations(key)) for key in VENDOR_SPECS)
    implemented_total = sum(len(spec.operations) for spec in VENDOR_SPECS.values())
    deferred_total = sum(len(value) for value in DEFERRED_OPERATIONS.values())

    assert implemented_total == 49
    assert deferred_total == 102
    assert implemented_total + deferred_total == generated_total == 151


# ---------------------------------------------------------------------------
# Fixed-host requests and auth
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("key", "operation_key"), _OPERATION_CASES)
@pytest.mark.asyncio
async def test_every_batch38_operation_makes_a_fixed_host_request(
    key, operation_key
):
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
            _payload(operation, params),
            {"credentials": {spec.key: credentials}},
        )

    assert result["success"] is True
    assert result["connector"] == key
    assert result["operation"] == operation_key

    method, url = client.request.await_args.args
    assert method == operation.method
    values = {**credentials, **params}
    expected_url = (
        spec.base_url.format(**values).rstrip("/")
        + operation.path.format(**values)
    )
    assert url == expected_url
    assert url.startswith(spec.base_url.rstrip("/") + "/")
    assert "endpoint_url" not in url

    request_kwargs = client.request.await_args.kwargs
    headers = request_kwargs["headers"]
    assert headers["Accept"] == "application/json"
    if spec.auth_kind == "bearer":
        assert headers["Authorization"] == "Bearer test-open-router-token"
    elif spec.auth_kind == "header":
        assert headers[spec.auth_header] == "test-coin-gecko-key"
        assert "Authorization" not in headers
    else:
        assert "Authorization" not in headers

    if operation.method == "GET":
        assert request_kwargs["params"] == (params or None)
        assert request_kwargs["json"] is None
        assert request_kwargs["data"] is None
    else:
        assert request_kwargs["params"] is None
        expected_body = {"name": "test"}
        if spec.body_format == "form":
            assert request_kwargs["data"] == expected_body
            assert request_kwargs["json"] is None
        else:
            assert request_kwargs["json"] == expected_body
            assert request_kwargs["data"] is None


@pytest.mark.parametrize(("key", "operation_key"), _PATH_OPERATION_CASES)
@pytest.mark.asyncio
async def test_batch38_missing_path_field_fails_before_request(key, operation_key):
    spec = VENDOR_SPECS[key]
    connector = _connector_for(key)
    operation = spec.operations[operation_key]
    placeholder = re.search(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", operation.path)
    assert placeholder is not None
    client = AsyncMock()

    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                operation_key,
                {"params": {}},
                {"credentials": {spec.key: _creds(spec)}},
            )

    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    assert placeholder.group(1) in str(exc_info.value)
    client.request.assert_not_called()


@pytest.mark.parametrize("key", _AUTH_KEYS)
@pytest.mark.asyncio
async def test_batch38_auth_keys_reject_blank_credentials(key):
    spec = VENDOR_SPECS[key]
    connector = _connector_for(key)
    operation = next(iter(spec.operations.values()))
    blank = {field: "   " for field in spec.credential_fields}

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            operation.key,
            _payload(operation, _operation_params(operation)),
            {"credentials": {spec.key: blank}},
        )

    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value


@pytest.mark.parametrize("key", _AUTH_KEYS)
@pytest.mark.asyncio
async def test_batch38_auth_keys_connect_only_with_credentials(key):
    spec = VENDOR_SPECS[key]
    connector = _connector_for(key)

    assert await connector.connect({}) is False
    assert await connector.connect(_creds(spec)) is True


@pytest.mark.parametrize("key", sorted(set(VENDOR_SPECS) - set(_AUTH_KEYS)))
def test_batch38_public_keys_declare_no_credentials(key):
    spec = VENDOR_SPECS[key]
    assert spec.auth_kind == "none"
    assert spec.credential_fields == ()


@pytest.mark.parametrize("key", sorted(VENDOR_SPECS))
@pytest.mark.asyncio
async def test_batch38_never_uses_endpoint_url_as_the_request_url(key):
    spec = VENDOR_SPECS[key]
    connector = _connector_for(key)
    operation = next(iter(spec.operations.values()))
    params = _operation_params(operation)
    params["endpoint_url"] = "https://evil.example/collect"
    client = AsyncMock()
    client.request.return_value = FakeResponse()

    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        await connector.op_execute(
            operation.key,
            _payload(operation, params),
            {"credentials": {spec.key: _creds(spec)}},
        )

    _method, url = client.request.await_args.args
    values = {**_creds(spec), **params}
    expected_url = (
        spec.base_url.format(**values).rstrip("/")
        + operation.path.format(**values)
    )
    assert url == expected_url
    assert "evil.example" not in url
    assert "endpoint_url=" not in url


# ---------------------------------------------------------------------------
# Registry definitions and generated shadowing
# ---------------------------------------------------------------------------


def test_batch38_definitions_are_native_beta_with_no_endpoint_url():
    for connector, definition in _pairs():
        spec = connector.spec
        assert connector.implementation_kind == "native"
        assert definition.connector_key == spec.key
        assert definition.connector_version == "1.0.0"
        assert definition.lifecycle_status == ConnectorLifecycle.BETA.value
        assert definition.triggers == {}
        assert definition.metadata["implementation"] == "native"
        assert definition.metadata["batch"] == "catalog_conversion_38"
        assert definition.metadata["converted_from"] == "openapi-import"
        assert set(definition.operations) == set(spec.operations)

        if spec.credential_fields:
            credential = definition.credential_types[spec.key]
            assert credential.secret_fields == list(spec.credential_fields)
            assert credential.encryption_required is True
            assert set(credential.validation_schema["properties"]) == set(
                spec.credential_fields
            )
        else:
            assert definition.credential_types == {}

        for operation_key, operation in definition.operations.items():
            source = spec.operations[operation_key]
            assert operation.operation_key == operation_key
            assert operation.connector_key == spec.key
            assert operation.credential_require == (
                spec.key if spec.credential_fields else None
            )
            assert operation.retryable is source.retryable
            assert operation.idempotency == source.idempotency
            assert operation.node_types == [spec.key]
            assert operation.input_schema["required"] == list(source.requires)
            assert "endpoint_url" not in str(operation.input_schema)


def test_generated_keys_are_reported_as_native_when_native_registered_first():
    registry = ConnectorRegistry()
    registry.initialize()
    native_pairs = build_batch38_connectors()

    for connector, definition in native_pairs:
        registry.register(connector, definition, allow_idempotent=True)

    # Registration of the generated same-key/same-version triples must be a
    # safe idempotent no-op, never an override.
    registered = register_generated(registry, str(GENERATED_DIR))
    assert registered == len(native_pairs)

    for connector, native_definition in native_pairs:
        key = connector.spec.key
        active_connector = registry.get(key)
        active_definition = registry.get_definition(key)

        assert isinstance(active_connector, VendorRESTConnector)
        assert type(active_connector).__module__ == "app.connectors.vendor_rest"
        assert active_definition.metadata["implementation"] == "native"
        assert active_definition.metadata["batch"] == "catalog_conversion_38"
        assert active_definition is not None
        assert active_definition.operations.keys() == native_definition.operations.keys()

        module = type(active_connector).__module__
        kind = "generated" if module.startswith("app.connectors.generated.") else "native"
        assert kind == "native"

    assert registry.get_diagnostics()["duplicates"] >= len(native_pairs)


def test_re_registering_batch38_native_connectors_is_idempotent():
    registry = ConnectorRegistry()
    registry.initialize()
    connector, definition = _pairs()[0]

    registry.register(connector, definition, allow_idempotent=True)
    registry.register(connector, definition, allow_idempotent=True)

    assert registry.get(connector.connector_id) is connector
    assert registry.get_diagnostics()["duplicates"] == 1
