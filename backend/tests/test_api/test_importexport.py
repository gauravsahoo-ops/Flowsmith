"""Workflow import/export tests (native round-trip + external JSON)."""

from __future__ import annotations

from tests.test_api.conftest import auth_headers, make_workflow, register


def _setup(client):
    return auth_headers(register(client)["token"])


def _external_doc(name="External Import"):
    return {
        "name": name,
        "nodes": [
            {
                "id": "11111111-1111-1111-1111-111111111111",
                "name": "When clicking",
                "type": "manualTrigger",
                "typeVersion": 1,
                "position": [0, 0],
                "parameters": {},
            },
            {
                "id": "22222222-2222-2222-2222-222222222222",
                "name": "Set",
                "type": "set",
                "typeVersion": 3.4,
                "position": [240, 0],
                "parameters": {
                    "assignments": [
                        {"id": "a1", "name": "greeting", "value": "hello", "type": "string"},
                    ]
                },
            },
            {
                "id": "33333333-3333-3333-3333-333333333333",
                "name": "If",
                "type": "if",
                "typeVersion": 2,
                "position": [480, 0],
                "parameters": {
                    "conditions": {
                        "options": {},
                        "conditions": [
                            {
                                "id": "c1",
                                "leftValue": "={{ $json.greeting }}",
                                "rightValue": "hello",
                                "operator": "string:equals",
                            }
                        ],
                    }
                },
            },
        ],
        "connections": {
            "11111111-1111-1111-1111-111111111111": {
                "main": [[{"node": "22222222-2222-2222-2222-222222222222", "type": "main", "index": 0}]]
            },
            "22222222-2222-2222-2222-222222222222": {
                "main": [[{"node": "33333333-3333-3333-3333-333333333333", "type": "main", "index": 0}]]
            },
            "33333333-3333-3333-3333-333333333333": {
                "true": [[{"node": "44444444-4444-4444-4444-444444444444", "type": "main", "index": 0}]],
                "false": [],
            },
        },
    }


def test_export_roundtrip(client):
    headers = _setup(client)
    client.post("/api/workflows", json=make_workflow(), headers=headers)
    resp = client.get("/api/workflows/wf_1/export", headers=headers)
    assert resp.status_code == 200
    doc = resp.json()["data"]
    assert doc["format"] == "opencode-workflow"
    assert doc["workflow"]["name"] == "My Workflow"
    assert doc["workflow"]["id"] == "wf_1"
    assert [n["type"] for n in doc["workflow"]["nodes"]] == ["manual_trigger", "set_data"]

    imported = client.post("/api/workflows/import", json=doc, headers=headers)
    assert imported.status_code == 201
    data = imported.json()["data"]
    assert data["id"].startswith("wf_import_")  # original id taken -> fresh id
    assert imported.json()["meta"]["source_id"] == "wf_1"


def test_import_native_document_creates_workflow(client):
    headers = _setup(client)
    resp = client.post("/api/workflows/import", json=make_workflow("wf_native"), headers=headers)
    assert resp.status_code == 201
    data = resp.json()["data"]
    assert data["id"] == "wf_native"
    assert data["version"] == 1
    assert client.get("/api/workflows/wf_native", headers=headers).status_code == 200


def test_import_conflicting_id_gets_fresh_id(client):
    headers = _setup(client)
    client.post("/api/workflows", json=make_workflow(), headers=headers)
    resp = client.post("/api/workflows/import", json=make_workflow(), headers=headers)
    assert resp.status_code == 201
    data = resp.json()["data"]
    assert data["id"] != "wf_1"
    assert data["id"].startswith("wf_import_")
    assert resp.json()["meta"]["source_id"] == "wf_1"


def test_import_external_document_converts(client):
    headers = _setup(client)
    resp = client.post("/api/workflows/import", json=_external_doc(), headers=headers)
    assert resp.status_code == 201, resp.text
    wf = resp.json()["data"]
    assert wf["name"] == "External Import"
    assert wf["id"].startswith("wf_import_")

    types = {n["id"]: n["type"] for n in wf["nodes"]}
    assert types == {"n1": "manual_trigger", "n2": "set_data", "n3": "if_condition"}
    set_node = next(n for n in wf["nodes"] if n["id"] == "n2")
    assert set_node["parameters"]["fields"] == {"greeting": "hello"}
    if_node = next(n for n in wf["nodes"] if n["id"] == "n3")
    assert if_node["parameters"]["condition"] == {
        "left": "={{ $json.greeting }}",
        "operator": "equals",
        "right": "hello",
    }
    assert if_node["position"] == {"x": 480, "y": 0}

    conns = wf["connections"]
    edge_map = {c["source"]: c["target"] for c in conns}
    assert edge_map.get("n1") == "n2"
    assert edge_map.get("n2") == "n3"
    true_edge = [c for c in conns if c["source"] == "n3" and c["sourceHandle"] == "true"]
    assert len(true_edge) == 0  # dangling branch (unknown target) dropped
    assert not any(c["source"] == "n3" for c in conns)


def test_import_external_unknown_node_type_rejected(client):
    headers = _setup(client)
    doc = _external_doc()
    doc["nodes"].append(
        {
            "id": "99999999-9999-9999-9999-999999999999",
            "name": "Fancy",
            "type": "external.unsupportedType",
            "typeVersion": 2,
            "position": [900, 0],
            "parameters": {},
        }
    )
    resp = client.post("/api/workflows/import", json=doc, headers=headers)
    assert resp.status_code == 422
    assert "external.unsupportedType" in resp.json()["detail"]


def test_import_pinned_salesforce_get_many_alias_roundtrip(client):
    headers = _setup(client)
    doc = {
        "id": "wf_sf_pinned_get_many",
        "name": "Salesforce Get Many Import",
        "version": 1,
        "status": "draft",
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
    resp = client.post("/api/workflows/import", json=doc, headers=headers)
    assert resp.status_code == 201, resp.text
    data = resp.json()["data"]
    sf = next(n for n in data["nodes"] if n["type"] == "salesforce")
    assert sf["parameters"]["operation"] == "get_many"
    assert sf["connector_version"] == "1.2.1"


def test_import_garbage_rejected(client):
    headers = _setup(client)
    assert client.post("/api/workflows/import", json={"foo": 1}, headers=headers).status_code == 422
    assert client.post("/api/workflows/import", json=[1, 2], headers=headers).status_code == 422


def test_export_requires_auth(client):
    assert client.get("/api/workflows/x/export").status_code == 401
    assert client.post("/api/workflows/import", json={}).status_code == 401
