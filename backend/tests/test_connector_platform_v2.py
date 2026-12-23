"""Connector definition pinning and connector-as-tool tests."""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from tests.test_api.conftest import auth_headers, register


def _workflow(version: str | None = None) -> dict:
    node = {
        "id": "hs",
        "type": "hubspot",
        "parameters": {"operation": "list", "object_type": "contacts"},
    }
    if version:
        node["connector_version"] = version
    return {
        "id": "wf_pin",
        "name": "Pin test",
        "nodes": [
            {"id": "trigger", "type": "manual_trigger", "parameters": {}},
            node,
        ],
        "connections": [{"source": "trigger", "target": "hs"}],
        "settings": {},
    }


def test_workflow_save_pins_connector_definition_version():
    from app.api.common import validate_workflow_payload
    from app.connectors import ensure_builtin_connectors

    ensure_builtin_connectors()
    payload = _workflow()
    validate_workflow_payload(payload)
    assert payload["nodes"][1]["connector_version"]


def test_workflow_rejects_unknown_pinned_version():
    from app.api.common import validate_workflow_payload
    from app.connectors import ensure_builtin_connectors

    ensure_builtin_connectors()
    with pytest.raises(HTTPException) as exc:
        validate_workflow_payload(_workflow("9.9.9"))
    assert exc.value.status_code == 422


def test_workflow_accepts_pinned_salesforce_curated_alias():
    from app.api.common import validate_workflow_payload
    from app.connectors import ensure_builtin_connectors

    ensure_builtin_connectors()
    payload = {
        "id": "wf_sf_get_many",
        "name": "Salesforce Get Many",
        "nodes": [
            {"id": "trigger", "type": "manual_trigger", "parameters": {}},
            {
                "id": "sf",
                "type": "salesforce",
                "connector_version": "1.2.1",
                "parameters": {
                    "resource": "Account",
                    "object_name": "Account",
                    "operation": "get_many",
                    "soql": "SELECT Id, Name FROM Account",
                },
            },
        ],
        "connections": [{"source": "trigger", "target": "sf"}],
        "settings": {},
    }
    workflow = validate_workflow_payload(payload)
    sf = next(node for node in workflow.nodes if node.id == "sf")
    assert sf.parameters["operation"] == "get_many"
    assert sf.connector_version == "1.2.1"


def test_workflow_rejects_unknown_salesforce_operation_when_pinned():
    from app.api.common import validate_workflow_payload
    from app.connectors import ensure_builtin_connectors

    ensure_builtin_connectors()
    payload = {
        "id": "wf_sf_bad_op",
        "name": "Salesforce Bad Op",
        "nodes": [
            {"id": "trigger", "type": "manual_trigger", "parameters": {}},
            {
                "id": "sf",
                "type": "salesforce",
                "connector_version": "1.2.1",
                "parameters": {"operation": "made_up_operation"},
            },
        ],
        "connections": [{"source": "trigger", "target": "sf"}],
        "settings": {},
    }
    with pytest.raises(HTTPException) as exc:
        validate_workflow_payload(payload)
    assert exc.value.status_code == 422
    assert "does not exist in pinned version 1.2.1" in str(exc.value.detail)


def test_connector_tool_catalog_exposes_risk(client):
    headers = auth_headers(register(client)["token"])
    resp = client.get("/api/connector-tools", headers=headers)
    assert resp.status_code == 200, resp.text
    tools = {tool["name"]: tool for tool in resp.json()["data"]}
    assert tools["connector__hubspot__list"]["risk"] == "read"
    assert tools["connector__hubspot__create"]["risk"] == "write"
    assert tools["connector__hubspot__create"]["input_schema"]


def test_connector_tool_rejects_unconfirmed_write(client):
    headers = auth_headers(register(client)["token"])
    resp = client.post(
        "/api/connector-tools/execute",
        json={
            "connector_key": "hubspot",
            "operation": "create",
            "params": {"object_type": "contacts"},
        },
        headers=headers,
    )
    assert resp.status_code == 409
    assert "CONFIRM_WRITE_REQUIRED" in resp.text


def test_connector_tool_read_requires_credential(client):
    headers = auth_headers(register(client)["token"])
    resp = client.post(
        "/api/connector-tools/execute",
        json={"connector_key": "hubspot", "operation": "list", "params": {"object_type": "contacts"}},
        headers=headers,
    )
    assert resp.status_code == 404
