"""Workspace-scoped secret vault configuration tests."""

from __future__ import annotations

from app.db import get_session
from app.models import SecretVaultConfig, Workspace
from tests.test_api.conftest import auth_headers, register


def test_workspace_vault_config_is_encrypted_and_scoped(client):
    data = register(client, "vault-scope@example.com")
    headers = auth_headers(data["token"])
    db = get_session()
    try:
        ws = Workspace(
            id=f"ws_vault_{data['user']['id']}",
            name="Vault workspace",
            organization_id=data["user"]["organization_id"],
            creator_id=data["user"]["id"],
            is_private=True,
        )
        db.add(ws)
        db.commit()
        workspace_id = ws.id
    finally:
        db.close()

    saved = client.put(
        "/api/secret-vaults",
        json={
            "workspace_id": workspace_id,
            "provider": "vault",
            "config": {"addr": "https://vault.example.com", "token": "workspace-token"},
        },
        headers=headers,
    )
    assert saved.status_code == 200, saved.text

    listed = client.get(f"/api/secret-vaults?workspace_id={workspace_id}", headers=headers)
    assert listed.status_code == 200, listed.text
    body = listed.json()["data"]
    assert body[0]["provider"] == "vault"
    assert "workspace-token" not in listed.text
    assert "token" in body[0]["fields"]

    db = get_session()
    try:
        row = db.query(SecretVaultConfig).filter_by(workspace_id=workspace_id).one()
        assert "workspace-token" not in row.config_encrypted
        from app.credentials.external_secrets import workspace_secret_configs

        configs = workspace_secret_configs(db, workspace_id)
        assert configs["vault"]["token"] == "workspace-token"

        from app.credentials import external_secrets

        def fake_vault(path, field, config=None):
            assert config["token"] == "workspace-token"
            return "resolved"

        original = external_secrets._read_vault
        external_secrets._read_vault = fake_vault
        try:
            assert external_secrets.resolve_refs("${secret:vault/crm#api_key}", configs) == "resolved"
            assert external_secrets.resolve_refs(
                {"password": "${secret:vault/crm#api_key}"}, configs
            ) == {"password": "resolved"}
        finally:
            external_secrets._read_vault = original
    finally:
        db.close()


def test_workspace_vault_rejects_other_workspace(client):
    first = register(client, "vault-one@example.com")
    second = register(client, "vault-two@example.com")
    db = get_session()
    try:
        ws = Workspace(
            id=f"ws_vault_other_{first['user']['id']}",
            name="Private",
            organization_id=first["user"]["organization_id"],
            creator_id=first["user"]["id"],
            is_private=True,
        )
        db.add(ws)
        db.commit()
        workspace_id = ws.id
    finally:
        db.close()
    headers = auth_headers(second["token"])
    resp = client.get(f"/api/secret-vaults?workspace_id={workspace_id}", headers=headers)
    assert resp.status_code == 404
