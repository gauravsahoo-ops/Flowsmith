"""Unit and API contract tests for the Emma's Diary connector scaffold."""

from __future__ import annotations

import pytest

from app.connectors import (
    ConnectorError,
    ConnectorErrorCode,
    get_registry,
    register_builtin_connectors,
)
from app.connectors.emmas_diary_connector import EmmasDiaryConnector


@pytest.fixture(autouse=True)
def _connectors():
    register_builtin_connectors()


def test_emmas_diary_definition_registered():
    registry = get_registry()
    definition = registry.get_definition("emmas_diary")
    assert definition is not None
    assert definition.display_name == "Emma's Diary"
    assert definition.category == "marketing"
    assert definition.lifecycle_status == "draft"
    assert definition.icon == "emmas_diary"
    assert "emmas_diary" in definition.credential_types
    assert "execute" in definition.operations

    operation = definition.operations["execute"]
    assert operation.node_types == ["emmas_diary"]
    assert operation.credential_require == "emmas_diary"

    connector = registry.get("emmas_diary")
    assert isinstance(connector, EmmasDiaryConnector)
    assert connector.node_types == ["emmas_diary"]


def test_emmas_diary_credential_type_is_available_and_redacts_auth_key():
    from app.credentials.registry import list_types, redact_data, validate_data

    validated = validate_data("emmas_diary", {"api_key": "test-auth-key", "base_url": "https://example.test"})
    assert validated["api_key"] == "test-auth-key"
    assert redact_data("emmas_diary", validated)["api_key"] != "test-auth-key"

    with pytest.raises(ValueError, match="api_key"):
        validate_data("emmas_diary", {})

    types = {entry["type"]: entry for entry in list_types()}
    assert "emmas_diary" in types
    assert "api_key" in types["emmas_diary"]["secret_fields"]
    assert types["emmas_diary"]["auth_method"] == "API Key"


@pytest.mark.asyncio
async def test_emmas_diary_operations_fail_loudly_until_defined():
    connector = EmmasDiaryConnector()

    with pytest.raises(ConnectorError) as no_key:
        await connector.op_execute("execute", {}, context={"credentials": {"emmas_diary": {}}})
    assert no_key.value.code == ConnectorErrorCode.NOT_CONFIGURED.value

    with pytest.raises(ConnectorError) as pending:
        await connector.op_execute(
            "execute",
            {},
            context={"credentials": {"emmas_diary": {"api_key": "test-auth-key"}}},
        )
    assert pending.value.code == ConnectorErrorCode.NOT_CONFIGURED.value
    assert "not configured" in str(pending.value).lower()

    with pytest.raises(ConnectorError) as bad_op:
        await connector.op_execute(
            "unknown",
            {},
            context={"credentials": {"emmas_diary": {"api_key": "test-auth-key"}}},
        )
    assert bad_op.value.code == ConnectorErrorCode.INVALID_OPERATION.value

    assert (await connector.test_connection({}))["ok"] is False
    assert (await connector.test_connection({"api_key": "test-auth-key"}))["ok"] is False
    health = await connector.op_health_check()
    assert health.healthy is False


def test_emmas_diary_appears_in_connector_and_node_catalogs(client):
    from tests.test_api.conftest import auth_headers, register

    headers = auth_headers(register(client)["token"])

    connectors_response = client.get("/api/connectors", headers=headers)
    assert connectors_response.status_code == 200, connectors_response.text
    connectors = {entry["connector_key"]: entry for entry in connectors_response.json()["data"]}
    assert "emmas_diary" in connectors
    connector = connectors["emmas_diary"]
    assert connector["display_name"] == "Emma's Diary"
    assert connector["icon"] == "emmas_diary"
    assert connector["operations"] == ["execute"]
    assert connector["credential_types"] == ["emmas_diary"]

    nodes_response = client.get("/api/nodes", headers=headers)
    assert nodes_response.status_code == 200, nodes_response.text
    nodes = {entry["type"]: entry for entry in nodes_response.json()["data"]}
    assert "emmas_diary" in nodes
    node = nodes["emmas_diary"]
    assert node["display_name"] == "Emma's Diary"
    assert node["is_connector"] is True
    assert "operation" in node["parameters_schema"]["properties"]

    detail_response = client.get("/api/connectors/emmas_diary", headers=headers)
    assert detail_response.status_code == 200, detail_response.text
    detail = detail_response.json()["data"]
    assert detail["lifecycle_status"] == "draft"
    assert "emmas_diary" in detail["credential_types"]
    assert "emma's diary" in detail["operations"]["execute"]["description"].lower()
