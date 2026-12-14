"""Git source-control export/import tests (local bare repository)."""

from __future__ import annotations

from pathlib import Path

from app.db import get_session
from app.models import WorkflowRecord, WorkflowVersionRecord, Workspace
from tests.test_api.conftest import auth_headers, register


def _workspace(client, email: str) -> tuple[dict, dict, str]:
    data = register(client, email=email)
    headers = auth_headers(data["token"])
    db = get_session()
    try:
        ws = Workspace(
            id=f"ws_sc_{data['user']['id']}",
            name="Source control",
            organization_id=data["user"]["organization_id"],
            creator_id=data["user"]["id"],
            is_private=True,
        )
        db.add(ws)
        db.commit()
        rec = WorkflowRecord(
            id=f"wf_sc_{data['user']['id']}",
            user_id=data["user"]["id"],
            workspace_id=ws.id,
            name="Source workflow",
            description="export me",
            version=1,
            data={
                "id": f"wf_sc_{data['user']['id']}",
                "name": "Source workflow",
                "nodes": [{"id": "t", "type": "manual_trigger", "parameters": {}}],
                "connections": [],
                "settings": {},
                "version": 1,
            },
            active=False,
        )
        db.add(rec)
        db.add(
            WorkflowVersionRecord(
                id=f"ver_sc_{data['user']['id']}",
                workflow_id=rec.id,
                version=1,
                data=rec.data,
                user_id=data["user"]["id"],
                is_active=True,
            )
        )
        db.commit()
    finally:
        db.close()
    return data, headers, ws.id


def _bare_repo(tmp_path: Path) -> Path:
    from git import Repo

    work = tmp_path / "work"
    Repo.init(work)
    (work / ".keep").write_text("seed\n", encoding="utf-8")
    work_repo = Repo(work)
    work_repo.git.add(".keep")
    work_repo.index.commit("seed")
    bare = tmp_path / "remote.git"
    Repo.clone_from(work, bare, bare=True)
    return bare


def test_source_control_export_and_import(client, tmp_path):
    data, headers, workspace_id = _workspace(client, "sc@example.com")
    bare = _bare_repo(tmp_path)
    saved = client.put(
        "/api/source-control/config",
        json={
            "workspace_id": workspace_id,
            "repo_url": str(bare),
            "branch": "main",
            "directory": "flowsmith/workflows",
        },
        headers=headers,
    )
    assert saved.status_code == 200, saved.text

    exported = client.post(
        "/api/source-control/export",
        json={"workspace_id": workspace_id},
        headers=headers,
    )
    assert exported.status_code == 200, exported.text
    assert exported.json()["data"]["exported"] == 1
    assert exported.json()["data"]["committed"] is True

    imported = client.post(
        "/api/source-control/import",
        json={"workspace_id": workspace_id},
        headers=headers,
    )
    assert imported.status_code == 200, imported.text
    body = imported.json()["data"]
    assert body["count"] >= 1
    assert all(wid != f"wf_sc_{data['user']['id']}" for wid in body["imported"])
