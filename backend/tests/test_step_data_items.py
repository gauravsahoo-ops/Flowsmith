"""Step Data exposes per-record item traces instead of collapsing them."""

from __future__ import annotations

from datetime import UTC, datetime

from app.db import get_session
from app.models import Execution, ExecutionStep, WorkflowRecord
from tests.test_api.conftest import auth_headers, register


def _seed_items_workflow(client):
    owner = register(client, "step-items@example.com")
    headers = auth_headers(owner["token"])
    workflow_id = "wf_step_items"
    now = datetime.now(UTC)
    db = get_session()
    try:
        db.add(
            WorkflowRecord(
                id=workflow_id,
                user_id=owner["user"]["id"],
                workspace_id=None,
                name="Step items",
                version=1,
                data={
                    "id": workflow_id,
                    "name": "Step items",
                    "nodes": [
                        {"id": "code_1", "type": "code", "parameters": {}},
                        {"id": "if_condition_1", "type": "if_condition", "parameters": {}},
                    ],
                    "connections": [],
                    "settings": {},
                },
                active=False,
            )
        )
        db.flush()
        db.add(
            Execution(
                id="exec_step_items",
                workflow_id=workflow_id,
                user_id=owner["user"]["id"],
                workflow_version=1,
                workflow_data={
                    "id": workflow_id,
                    "nodes": [
                        {"id": "code_1", "type": "code", "parameters": {}},
                        {"id": "if_condition_1", "type": "if_condition", "parameters": {}},
                    ],
                    "connections": [],
                },
                trigger="manual",
                status="success",
                started_at=now,
                finished_at=now,
                results={
                    "outputs": {
                        "if_condition_1": {
                            "true": [{"id": 1}, {"id": 3}],
                            "false": [{"id": 2}],
                        },
                        "code_1": {"main": [{"id": 1}, {"id": 2}, {"id": 3}]},
                    }
                },
            )
        )
        db.flush()
        for index in range(1, 4):
            db.add(
                ExecutionStep(
                    id=f"step_code_{index}",
                    execution_id="exec_step_items",
                    node_id="code_1",
                    node_type="code",
                    sequence_number=index,
                    status="success",
                    started_at=now,
                    duration_ms=5,
                    input_record_count=1,
                    output_record_count=1,
                    inputs={"main": [{"id": index}]},
                    outputs={"main": [{"id": index, "built": True}]},
                    error_details={"note": f"Record {index}/3."},
                )
            )
        db.add(
            ExecutionStep(
                id="step_if_1",
                execution_id="exec_step_items",
                node_id="if_condition_1",
                node_type="if_condition",
                sequence_number=10,
                status="success",
                started_at=now,
                duration_ms=4,
                input_record_count=3,
                output_record_count=2,
                inputs=[{"id": 1}, {"id": 2}, {"id": 3}],
                outputs={"true": [{"id": 1}], "false": [{"id": 2}]},
            )
        )
        db.commit()
    finally:
        db.close()
    return headers, workflow_id


def test_step_data_pages_every_itemized_code_record(client):
    headers, workflow_id = _seed_items_workflow(client)
    first = client.get(
        f"/api/workflows/{workflow_id}/step-data",
        params={
            "node_id": "code_1",
            "execution_id": "exec_step_items",
            "include_payload": "false",
            "request_limit": 2,
        },
        headers=headers,
    )
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["meta"] == {"total": 3, "offset": 0, "limit": 2, "has_more": True}
    runs = body["data"]["runs"]
    assert len(runs) == 2
    assert all(run["payload_loaded"] is True for run in runs)
    assert runs[0]["step"]["inputs"] == {"main": [{"id": 1}]}
    assert runs[0]["step"]["outputs"] == {"main": [{"id": 1, "built": True}]}

    second = client.get(
        f"/api/workflows/{workflow_id}/step-data",
        params={
            "node_id": "code_1",
            "execution_id": "exec_step_items",
            "include_payload": "false",
            "request_limit": 2,
            "offset": 2,
        },
        headers=headers,
    ).json()
    assert second["meta"]["has_more"] is False
    assert [run["id"] for run in second["data"]["runs"]] == ["step_code_3"]


def test_step_data_expands_if_condition_branch_records(client):
    headers, workflow_id = _seed_items_workflow(client)
    first = client.get(
        f"/api/workflows/{workflow_id}/step-data",
        params={
            "node_id": "if_condition_1",
            "execution_id": "exec_step_items",
            "include_payload": "false",
            "request_limit": 2,
        },
        headers=headers,
    )
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["meta"] == {"total": 3, "offset": 0, "limit": 2, "has_more": True}
    runs = body["data"]["runs"]
    assert len(runs) == 2
    assert runs[0]["step"]["outputs"] == {"true": [{"id": 1}]}
    assert runs[1]["step"]["outputs"] == {"true": [{"id": 3}]}
    assert all(run["payload_loaded"] is True for run in runs)

    rest = client.get(
        f"/api/workflows/{workflow_id}/step-data",
        params={
            "node_id": "if_condition_1",
            "execution_id": "exec_step_items",
            "include_payload": "false",
            "request_limit": 2,
            "offset": 2,
        },
        headers=headers,
    ).json()
    assert [run["step"]["outputs"] for run in rest["data"]["runs"]] == [{"false": [{"id": 2}]}]
