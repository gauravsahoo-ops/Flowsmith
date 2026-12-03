"""Contract tests for catalog conversion batch 37.

Twist, Philips Hue (local bridge), and LinkedIn OIDC userinfo are native
read-only connectors. ``form``, ``flow``, and ``execute_command`` must remain
explicit unsupported keys with concrete reasons.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app.connectors import (
    ConnectorError,
    ConnectorErrorCode,
    ConnectorLifecycle,
)
from app.connectors.final_vendors import (
    FINAL_IMPLEMENTED_KEYS,
    FINAL_UNSUPPORTED_KEYS,
    FINAL_VENDOR_CATALOG_KEYS,
    FINAL_VENDOR_SPECS,
    LINKEDIN_OPERATIONS,
    PHILIPS_HUE_OPERATIONS,
    TWIST_API_BASE,
    TWIST_OPERATIONS,
    build_final_vendor_connectors,
)
from app.connectors.vendor_rest_batch37 import (
    BATCH37_CATALOG_KEYS,
    BATCH37_IMPLEMENTED_KEYS,
    UNSUPPORTED_BATCH37_KEYS,
    VENDOR_SPECS,
    build_batch37_connectors,
)


class FakeResponse:
    def __init__(
        self,
        *,
        status_code: int = 200,
        payload: Any = None,
        text: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self._payload = payload
        if text is not None:
            self.text = text
        elif payload is not None:
            self.text = json.dumps(payload)
        else:
            self.text = ""
        self.headers = headers or {}

    def json(self) -> Any:
        if self._payload is None:
            raise ValueError("response body is not JSON")
        return self._payload


_BEARER_CREDENTIALS = {"access_token": "test-access-token"}
_HUE_CREDENTIALS = {
    "bridge_ip": "192.168.1.50",
    "application_key": "test-application-key",
}
_TWIST_VALUES = {
    "id": "101",
    "workspace_id": "202",
    "channel_id": "303",
    "thread_id": "404",
    "query": "deployment",
}


def _pairs():
    return build_final_vendor_connectors()


def _connector_for(key: str):
    for connector, _definition in _pairs():
        if connector.spec.key == key:
            return connector
    raise AssertionError(f"Missing connector for {key}")


def _shared_client_patch(client: AsyncMock):
    return patch(
        "app.security.safe_http_client.get_safe_http_client",
        return_value=client,
    )


def _hue_client_patch(client: AsyncMock):
    return patch(
        "app.security.safe_http_client.SafeHTTPClient",
        return_value=client,
    )


def _twist_params(operation) -> dict[str, str]:
    return {name: _TWIST_VALUES[name] for name in operation.requires}


# ---------------------------------------------------------------------------
# Catalog coverage and unsupported reasons
# ---------------------------------------------------------------------------


def test_batch37_catalog_is_implemented_or_explicitly_unsupported():
    assert BATCH37_CATALOG_KEYS == FINAL_VENDOR_CATALOG_KEYS
    assert set(BATCH37_CATALOG_KEYS) == {
        "twist",
        "philips_hue",
        "linked_in",
        "form",
        "flow",
        "execute_command",
    }
    assert BATCH37_IMPLEMENTED_KEYS == frozenset(
        {"twist", "philips_hue", "linked_in"}
    )
    assert set(BATCH37_CATALOG_KEYS) == set(BATCH37_IMPLEMENTED_KEYS) | set(
        UNSUPPORTED_BATCH37_KEYS
    )
    assert set(BATCH37_IMPLEMENTED_KEYS).isdisjoint(UNSUPPORTED_BATCH37_KEYS)
    assert set(VENDOR_SPECS) == set(BATCH37_IMPLEMENTED_KEYS)
    assert VENDOR_SPECS is FINAL_VENDOR_SPECS
    assert UNSUPPORTED_BATCH37_KEYS == FINAL_UNSUPPORTED_KEYS


def test_unsupported_keys_have_specific_reasons():
    assert set(FINAL_UNSUPPORTED_KEYS) == {"form", "flow", "execute_command"}

    form_reason = FINAL_UNSUPPORTED_KEYS["form"]
    assert "UI-only" in form_reason
    assert "mid-execution" in form_reason
    assert "form_trigger" in form_reason
    assert "respond_to_webhook" in form_reason
    assert "pause" in form_reason

    flow_reason = FINAL_UNSUPPORTED_KEYS["flow"]
    assert "shut down" in flow_reason
    assert "no longer responds" in flow_reason
    assert "retired" in flow_reason

    command_reason = FINAL_UNSUPPORTED_KEYS["execute_command"]
    assert "child_process" in command_reason
    assert "remote-code-execution" in command_reason
    assert "Arbitrary shell execution" in command_reason

    for key, reason in FINAL_UNSUPPORTED_KEYS.items():
        assert key not in FINAL_IMPLEMENTED_KEYS
        assert len(reason.strip()) > 150


def test_build_functions_only_return_implemented_connectors():
    pairs = build_final_vendor_connectors()
    assert [definition.connector_key for _connector, definition in pairs] == [
        "twist",
        "philips_hue",
        "linked_in",
    ]

    wrapped = build_batch37_connectors()
    assert [connector.spec.key for connector, _definition in wrapped] == [
        "twist",
        "philips_hue",
        "linked_in",
    ]
    assert {definition.connector_key for _c, definition in wrapped} == set(
        BATCH37_IMPLEMENTED_KEYS
    )


def test_definitions_are_native_beta_read_only():
    for connector, definition in _pairs():
        assert connector.implementation_kind == "native"
        assert definition.connector_key == connector.spec.key
        assert definition.connector_version == "1.0.0"
        assert definition.lifecycle_status == ConnectorLifecycle.BETA.value
        assert definition.lifecycle_status == "beta"
        assert definition.triggers == {}
        assert definition.metadata["implementation"] == "native"
        assert definition.metadata["batch"] == "catalog_conversion_37"
        assert definition.metadata["read_only"] is True
        assert set(definition.operations) == set(connector.spec.operations)
        assert definition.credential_types[connector.spec.key].encryption_required

        for operation_key, operation in definition.operations.items():
            assert operation.operation_key == operation_key
            assert operation.connector_key == connector.spec.key
            assert operation.credential_require == connector.spec.key
            assert operation.retryable is True
            assert operation.idempotency == "idempotent"
            assert operation.node_types == [connector.spec.key]
            assert "endpoint_url" not in str(operation.input_schema)
            assert connector.spec.operations[operation_key].method == "GET"


def test_credential_types_match_each_protocol():
    definitions = {
        definition.connector_key: definition
        for _connector, definition in _pairs()
    }

    twist = definitions["twist"].credential_types["twist"]
    assert twist.secret_fields == ["access_token"]
    assert set(twist.validation_schema["properties"]) == {"access_token"}
    assert twist.validation_schema["required"] == ["access_token"]

    linkedin = definitions["linked_in"].credential_types["linked_in"]
    assert linkedin.secret_fields == ["access_token"]
    assert set(linkedin.validation_schema["properties"]) == {"access_token"}

    hue = definitions["philips_hue"].credential_types["philips_hue"]
    assert hue.secret_fields == ["application_key"]
    assert set(hue.validation_schema["properties"]) == {
        "bridge_ip",
        "application_key",
    }
    assert hue.validation_schema["required"] == [
        "bridge_ip",
        "application_key",
    ]
    assert definitions["philips_hue"].metadata["transport"] == "http"
    assert definitions["philips_hue"].metadata["ssrf_scope"] == "exact_bridge_ip"


# ---------------------------------------------------------------------------
# Twist
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "operation_key",
    sorted(TWIST_OPERATIONS),
)
@pytest.mark.asyncio
async def test_twist_every_operation_uses_the_declared_fixed_path(operation_key):
    operation = TWIST_OPERATIONS[operation_key]
    connector = _connector_for("twist")
    params = _twist_params(operation)
    client = AsyncMock()
    client.request.return_value = FakeResponse(payload={"ok": True})

    with _shared_client_patch(client):
        result = await connector.op_execute(
            operation_key,
            {"params": params},
            {"credentials": {"twist": _BEARER_CREDENTIALS}},
        )

    assert result["success"] is True
    assert result["connector"] == "twist"
    assert result["operation"] == operation_key
    assert result["data"] == {"ok": True}

    method, url = client.request.await_args.args
    assert method == "GET"
    assert url == f"{TWIST_API_BASE}{operation.path}"
    assert "endpoint_url" not in url
    request_kwargs = client.request.await_args.kwargs
    assert request_kwargs["headers"]["Authorization"] == "Bearer test-access-token"
    assert request_kwargs["params"] == (params or None)
    assert request_kwargs.get("json") is None
    assert request_kwargs.get("data") is None


@pytest.mark.asyncio
async def test_twist_query_parameters_are_declared_and_list_filters_are_json():
    connector = _connector_for("twist")
    client = AsyncMock()
    client.request.return_value = FakeResponse(payload=[])

    with _shared_client_patch(client):
        await connector.op_execute(
            "list_threads",
            {
                "params": {
                    "channel_id": "303",
                    "limit": 10,
                    "is_pinned": True,
                    "exclude_thread_ids": [9, 8],
                    "not_a_twist_parameter": "ignored",
                }
            },
            {"credentials": {"twist": _BEARER_CREDENTIALS}},
        )

    query = client.request.await_args.kwargs["params"]
    assert query == {
        "channel_id": "303",
        "limit": 10,
        "is_pinned": "true",
        "exclude_thread_ids": "[9,8]",
    }


@pytest.mark.asyncio
async def test_twist_rejects_endpoint_url_override():
    connector = _connector_for("twist")
    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "list_workspaces",
            {"params": {"endpoint_url": "https://evil.example/collect"}},
            {"credentials": {"twist": _BEARER_CREDENTIALS}},
        )
    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    assert "endpoint_url" in str(exc_info.value)


@pytest.mark.asyncio
async def test_twist_requires_a_token_and_reports_connected_state():
    connector = _connector_for("twist")
    assert await connector.connect({}) is False
    assert await connector.connect(_BEARER_CREDENTIALS) is True

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "list_workspaces",
            {},
            {"credentials": {"twist": {}}},
        )
    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value


@pytest.mark.parametrize(
    ("status_code", "expected_code", "retryable"),
    [
        (401, ConnectorErrorCode.AUTH_FAILED, False),
        (403, ConnectorErrorCode.FORBIDDEN, False),
        (404, ConnectorErrorCode.NOT_FOUND, False),
        (429, ConnectorErrorCode.RATE_LIMITED, True),
        (500, ConnectorErrorCode.UNAVAILABLE, True),
        (400, ConnectorErrorCode.BAD_REQUEST, False),
    ],
)
@pytest.mark.asyncio
async def test_twist_maps_http_errors_to_typed_connector_errors(
    status_code, expected_code, retryable
):
    connector = _connector_for("twist")
    client = AsyncMock()
    client.request.return_value = FakeResponse(
        status_code=status_code,
        payload={"error": "vendor failure"},
        headers={"Retry-After": "2.5"},
    )

    with _shared_client_patch(client):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "get_session_user",
                {},
                {"credentials": {"twist": _BEARER_CREDENTIALS}},
            )

    assert exc_info.value.code == expected_code.value
    assert exc_info.value.retryable is retryable
    if status_code == 429:
        assert exc_info.value.retry_after == 2.5


@pytest.mark.asyncio
async def test_twist_non_json_success_body_is_not_fabricated():
    connector = _connector_for("twist")
    client = AsyncMock()
    client.request.return_value = FakeResponse(
        status_code=200,
        text="plain text body",
    )

    with _shared_client_patch(client):
        result = await connector.op_execute(
            "get_session_user",
            {},
            {"credentials": {"twist": _BEARER_CREDENTIALS}},
        )

    assert result["success"] is True
    assert result["data"] == {"text": "plain text body"}


# ---------------------------------------------------------------------------
# LinkedIn
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_linkedin_userinfo_uses_the_fixed_oidc_endpoint():
    connector = _connector_for("linked_in")
    client = AsyncMock()
    client.request.return_value = FakeResponse(
        payload={"sub": "member-1", "name": "Test Member"}
    )

    with _shared_client_patch(client):
        result = await connector.op_execute(
            "get_userinfo",
            {},
            {"credentials": {"linked_in": _BEARER_CREDENTIALS}},
        )

    assert result["success"] is True
    assert result["data"]["sub"] == "member-1"
    method, url = client.request.await_args.args
    assert method == "GET"
    assert url == "https://api.linkedin.com/v2/userinfo"
    kwargs = client.request.await_args.kwargs
    assert kwargs["headers"]["Authorization"] == "Bearer test-access-token"
    assert kwargs["params"] is None
    assert kwargs.get("json") is None


@pytest.mark.asyncio
async def test_linkedin_only_exposes_userinfo_and_requires_token():
    assert set(LINKEDIN_OPERATIONS) == {"get_userinfo"}
    connector = _connector_for("linked_in")

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "get_userinfo",
            {},
            {"credentials": {"linked_in": {"access_token": "   "}}},
        )
    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value


@pytest.mark.asyncio
async def test_linkedin_does_not_fake_auth_failure_success():
    connector = _connector_for("linked_in")
    client = AsyncMock()
    client.request.return_value = FakeResponse(
        status_code=401,
        payload={"error": "invalid_token"},
    )

    with _shared_client_patch(client):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "get_userinfo",
                {},
                {"credentials": {"linked_in": _BEARER_CREDENTIALS}},
            )

    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value


# ---------------------------------------------------------------------------
# Philips Hue local bridge
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_hue_uses_a_dedicated_exact_host_client_and_local_url():
    connector = _connector_for("philips_hue")
    client = AsyncMock()
    client.request.return_value = FakeResponse(payload={"1": {"name": "Lamp"}})

    with _hue_client_patch(client) as client_class:
        result = await connector.op_execute(
            "list_lights",
            {},
            {"credentials": {"philips_hue": _HUE_CREDENTIALS}},
        )

    assert result["success"] is True
    constructor_kwargs = client_class.call_args.kwargs
    assert constructor_kwargs["allowed_hosts"] == frozenset({"192.168.1.50"})
    assert constructor_kwargs["allowed_ports"] == frozenset({80})
    assert constructor_kwargs["max_redirects"] == 0

    method, url = client.request.await_args.args
    assert method == "GET"
    assert url == "http://192.168.1.50/api/test-application-key/lights"
    request_kwargs = client.request.await_args.kwargs
    assert request_kwargs["headers"] == {"Accept": "application/json"}
    assert "Authorization" not in request_kwargs["headers"]
    assert request_kwargs.get("params") is None


@pytest.mark.asyncio
async def test_hue_reuses_the_client_for_the_same_bridge_only():
    connector = _connector_for("philips_hue")
    client = AsyncMock()
    client.request.return_value = FakeResponse(payload={})

    with _hue_client_patch(client) as client_class:
        await connector.op_execute(
            "get_bridge_config",
            {},
            {"credentials": {"philips_hue": _HUE_CREDENTIALS}},
        )
        await connector.op_execute(
            "get_light",
            {"params": {"light_id": "7"}},
            {"credentials": {"philips_hue": _HUE_CREDENTIALS}},
        )

    assert client_class.call_count == 1
    urls = [call.args[1] for call in client.request.await_args_list]
    assert urls == [
        "http://192.168.1.50/api/test-application-key/config",
        "http://192.168.1.50/api/test-application-key/lights/7",
    ]


@pytest.mark.parametrize(
    "bridge_ip",
    ["bridge.local", "127.0.0.1", "169.254.169.254", "8.8.8.8", "::1", ""],
)
@pytest.mark.asyncio
async def test_hue_rejects_non_lan_or_non_ipv4_bridge_addresses(bridge_ip):
    connector = _connector_for("philips_hue")
    client = AsyncMock()

    with _hue_client_patch(client) as client_class:
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "list_lights",
                {},
                {
                    "credentials": {
                        "philips_hue": {
                            "bridge_ip": bridge_ip,
                            "application_key": "test-application-key",
                        }
                    }
                },
            )

    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    client_class.assert_not_called()
    client.request.assert_not_called()


@pytest.mark.parametrize(
    "application_key",
    ["", "bad/key", "bad key", "../config"],
)
@pytest.mark.asyncio
async def test_hue_rejects_unsafe_application_keys(application_key):
    connector = _connector_for("philips_hue")
    client = AsyncMock()

    with _hue_client_patch(client) as client_class:
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "list_lights",
                {},
                {
                    "credentials": {
                        "philips_hue": {
                            "bridge_ip": "192.168.1.50",
                            "application_key": application_key,
                        }
                    }
                },
            )

    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value
    client_class.assert_not_called()


@pytest.mark.parametrize("light_id", ["../config", "1/2", "a?b", "a#b", ""])
@pytest.mark.asyncio
async def test_hue_rejects_unsafe_resource_ids(light_id):
    connector = _connector_for("philips_hue")
    client = AsyncMock()

    with _hue_client_patch(client):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "get_light",
                {"params": {"light_id": light_id}},
                {"credentials": {"philips_hue": _HUE_CREDENTIALS}},
            )

    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    client.request.assert_not_called()


@pytest.mark.asyncio
async def test_hue_http_200_error_payload_is_not_a_fake_success():
    connector = _connector_for("philips_hue")
    client = AsyncMock()
    client.request.return_value = FakeResponse(
        status_code=200,
        payload=[
            {
                "error": {
                    "type": 1,
                    "address": "/lights",
                    "description": "unauthorized user",
                }
            }
        ],
    )

    with _hue_client_patch(client):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "list_lights",
                {},
                {"credentials": {"philips_hue": _HUE_CREDENTIALS}},
            )

    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value
    assert "unauthorized user" in str(exc_info.value)


@pytest.mark.asyncio
async def test_hue_missing_resource_error_maps_to_not_found():
    connector = _connector_for("philips_hue")
    client = AsyncMock()
    client.request.return_value = FakeResponse(
        status_code=200,
        payload=[
            {
                "error": {
                    "type": 3,
                    "address": "/lights/99",
                    "description": "resource, /lights/99, not available",
                }
            }
        ],
    )

    with _hue_client_patch(client):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "get_light",
                {"params": {"light_id": "99"}},
                {"credentials": {"philips_hue": _HUE_CREDENTIALS}},
            )

    assert exc_info.value.code == ConnectorErrorCode.NOT_FOUND.value


@pytest.mark.asyncio
async def test_hue_non_json_success_body_is_not_reported_as_success():
    connector = _connector_for("philips_hue")
    client = AsyncMock()
    client.request.return_value = FakeResponse(
        status_code=200,
        text="<html>captive portal</html>",
    )

    with _hue_client_patch(client):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "list_lights",
                {},
                {"credentials": {"philips_hue": _HUE_CREDENTIALS}},
            )

    assert exc_info.value.code == ConnectorErrorCode.PROVIDER_ERROR.value
    assert "non-JSON" in str(exc_info.value)


@pytest.mark.asyncio
async def test_hue_http_error_status_is_mapped_and_rejected():
    connector = _connector_for("philips_hue")
    client = AsyncMock()
    client.request.return_value = FakeResponse(
        status_code=503,
        payload={"error": "bridge unavailable"},
    )

    with _hue_client_patch(client):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "get_bridge_config",
                {},
                {"credentials": {"philips_hue": _HUE_CREDENTIALS}},
            )

    assert exc_info.value.code == ConnectorErrorCode.UNAVAILABLE.value
    assert exc_info.value.retryable is True


@pytest.mark.asyncio
async def test_hue_rejects_endpoint_url_override():
    connector = _connector_for("philips_hue")
    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "list_lights",
            {"params": {"endpoint_url": "http://169.254.169.254/latest"}},
            {"credentials": {"philips_hue": _HUE_CREDENTIALS}},
        )
    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value


def test_hue_operation_set_is_read_only():
    assert set(PHILIPS_HUE_OPERATIONS) == {
        "get_bridge_config",
        "list_lights",
        "get_light",
        "list_groups",
        "get_group",
        "list_scenes",
        "list_schedules",
        "list_sensors",
        "get_sensor",
        "list_rules",
        "list_resourcelinks",
    }
    for operation in PHILIPS_HUE_OPERATIONS.values():
        assert operation.method == "GET"
