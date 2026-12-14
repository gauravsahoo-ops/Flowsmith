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
