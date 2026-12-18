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
    assert definition.credential_types == {}
    assert "execute" in definition.operations

    operation = definition.operations["execute"]
    assert operation.node_types == ["emmas_diary"]
    assert operation.credential_require is None

    connector = registry.get("emmas_diary")
    assert isinstance(connector, EmmasDiaryConnector)
    assert connector.node_types == ["emmas_diary"]


def test_emmas_diary_declares_no_credential_type():
    from app.credentials.registry import list_types

    types = {entry["type"] for entry in list_types()}
    assert "emmas_diary" not in types


@pytest.mark.asyncio
async def test_emmas_diary_operations_fail_loudly_until_defined():
    connector = EmmasDiaryConnector()

    with pytest.raises(ConnectorError) as pending:
        await connector.op_execute("execute", {})
    assert pending.value.code == ConnectorErrorCode.NOT_CONFIGURED.value
    assert "not configured" in str(pending.value).lower()

    with pytest.raises(ConnectorError) as bad_op:
        await connector.op_execute("unknown", {})
    assert bad_op.value.code == ConnectorErrorCode.INVALID_OPERATION.value

    assert (await connector.test_connection({}))["ok"] is False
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
    assert connector["credential_types"] == []

    nodes_response = client.get("/api/nodes", headers=headers)
    assert nodes_response.status_code == 200, nodes_response.text
    nodes = {entry["type"]: entry for entry in nodes_response.json()["data"]}
    assert "emmas_diary" in nodes
    node = nodes["emmas_diary"]
    assert node["display_name"] == "Emma's Diary"
    assert node["is_connector"] is True
    assert node["credential_types"] == []
    assert "operation" in node["parameters_schema"]["properties"]

    detail_response = client.get("/api/connectors/emmas_diary", headers=headers)
    assert detail_response.status_code == 200, detail_response.text
    detail = detail_response.json()["data"]
    assert detail["lifecycle_status"] == "draft"
    assert detail["credential_types"] == {}
    assert detail["operations"]["execute"]["credential_require"] is None
    assert "emma's diary" in detail["operations"]["execute"]["description"].lower()
