"""Ephemeral workflow editor presence WebSocket."""

from __future__ import annotations

import pytest
from starlette.websockets import WebSocketDisconnect

from app.db import get_session
from app.models import WorkflowRecord
from tests.test_api.conftest import register


def _workflow(user: dict, suffix: str) -> str:
    workflow_id = f"wf_presence_{suffix}"
    db = get_session()
    try:
        db.add(
            WorkflowRecord(
                id=workflow_id,
                user_id=user["user"]["id"],
                workspace_id=None,
                name="Presence workflow",
                version=1,
                data={
                    "id": workflow_id,
                    "name": "Presence workflow",
                    "nodes": [],
                    "connections": [],
                    "settings": {},
                },
                active=False,
            )
        )
        db.commit()
    finally:
        db.close()
    return workflow_id


def test_presence_stream_reports_editor_identity(client):
    owner = register(client, "presence-owner@example.com")
    workflow_id = _workflow(owner, "owner")
    with client.websocket_connect(
        f"/api/ws/workflows/{workflow_id}/presence?token={owner['token']}"
    ) as websocket:
        message = websocket.receive_json()
        assert message["type"] == "presence"
        assert message["workflow_id"] == workflow_id
        assert len(message["users"]) == 1
        user = message["users"][0]
        assert user["id"] == owner["user"]["id"]
        assert user["email"] == "presence-owner@example.com"
        assert user["initials"]
        assert user["color"].startswith("#")


def test_presence_rejects_unshared_workflow(client):
    owner = register(client, "presence-private@example.com")
    stranger = register(client, "presence-stranger@example.com")
    workflow_id = _workflow(owner, "private")
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(
            f"/api/ws/workflows/{workflow_id}/presence?token={stranger['token']}"
        ):
            pass
    assert exc.value.code == 4404
