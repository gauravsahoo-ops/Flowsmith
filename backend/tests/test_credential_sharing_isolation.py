"""Credential sharing isolation, permissions, and lifecycle regressions."""

from __future__ import annotations

import uuid

import pytest

from app.credentials import access
from app.credentials.service import (
    CredentialError,
    add_share,
    create_for_user,
    list_for_user,
    remove_share,
    resolve_credentials,
)
from app.db import get_session
from app.models import Credential, CredentialShare, Workspace, WorkspaceMember
from tests.test_api.conftest import auth_headers, move_user_to_org, register


def _smtp() -> dict:
    return {
        "host": "smtp.example.com",
        "port": 587,
        "username": "u",
        "password": "super-secret-value",
    }


def _make_workspace(owner_id: int, org_id: str, *, is_private: bool = True) -> Workspace:
    db = get_session()
    try:
        workspace = Workspace(
            id=f"ws_{uuid.uuid4().hex[:8]}",
            name="Revenue Ops",
            organization_id=org_id,
            creator_id=owner_id,
            is_private=is_private,
        )
        db.add(workspace)
        db.flush()
        db.add(
            WorkspaceMember(
                workspace_id=workspace.id,
                user_id=owner_id,
                role="admin",
                permission="edit",
            )
        )
        db.commit()
        return workspace
    finally:
        db.close()


def test_direct_share_rejects_users_outside_actor_tenant(client):
    owner = register(client, email="share-owner@example.com")
    outsider = register(client, email="share-outsider@example.com")
    db = get_session()
    try:
        cred = create_for_user(db, owner["user"]["id"], "Private SMTP", "smtp", _smtp())
        with pytest.raises(CredentialError) as exc:
            add_share(
                db,
                owner["user"]["id"],
                cred["id"],
                target_user_id=outsider["user"]["id"],
            )
        assert exc.value.code == "SHARE_TARGET_NOT_FOUND"

        rec = db.get(Credential, cred["id"])
        assert rec is not None
        assert access.can_use(db, outsider["user"]["id"], rec) is False
        assert all(m["id"] != cred["id"] for m in list_for_user(db, outsider["user"]["id"]))
    finally:
        db.close()

    resp = client.post(
        f"/api/credentials/{cred['id']}/shares",
        headers=auth_headers(owner["token"]),
        json={"target_user_id": outsider["user"]["id"], "permission": "use"},
    )
    assert resp.status_code == 404, resp.text

    targets = client.get(
        "/api/credentials/share-targets", headers=auth_headers(owner["token"])
    )
    assert targets.status_code == 200, targets.text
    assert all(u["id"] != outsider["user"]["id"] for u in targets.json()["data"]["users"])


def test_moving_shared_user_to_another_tenant_revokes_access(client):
    owner = register(client, email="move-owner@example.com")
    viewer = register(client, email="move-viewer@example.com")
    viewer_org = viewer["user"]["organization_id"]
    move_user_to_org(viewer["user"]["id"], owner["user"]["organization_id"])

    db = get_session()
    try:
        cred = create_for_user(db, owner["user"]["id"], "Shared SMTP", "smtp", _smtp())
        add_share(
            db,
            owner["user"]["id"],
            cred["id"],
            target_user_id=viewer["user"]["id"],
            permission=access.PERMISSION_USE,
        )
        rec = db.get(Credential, cred["id"])
        assert rec is not None
        assert access.can_use(db, viewer["user"]["id"], rec) is True
    finally:
        db.close()

    # Moving the recipient to a different tenant must not leave a permanent
    # share row granting access to old-tenant credentials.
    move_user_to_org(viewer["user"]["id"], viewer_org)
    db = get_session()
    try:
        rec = db.get(Credential, cred["id"])
        assert rec is not None
        assert access.can_use(db, viewer["user"]["id"], rec) is False
        assert all(m["id"] != cred["id"] for m in list_for_user(db, viewer["user"]["id"]))
        with pytest.raises(CredentialError):
            resolve_credentials(db, viewer["user"]["id"], {"smtp": cred["id"]})
    finally:
        db.close()


def test_private_workspace_share_does_not_leak_to_other_org_members(client):
    owner = register(client, email="ws-share-owner@example.com")
    colleague = register(client, email="ws-share-colleague@example.com")
    member = register(client, email="ws-share-member@example.com")
    move_user_to_org(colleague["user"]["id"], owner["user"]["organization_id"])
    move_user_to_org(member["user"]["id"], owner["user"]["organization_id"])

    workspace = _make_workspace(owner["user"]["id"], owner["user"]["organization_id"], is_private=True)
    db = get_session()
    try:
        # Add ``member`` as an explicit view-only workspace member. ``colleague``
        # is in the organization but has no workspace membership.
        db.add(
            WorkspaceMember(
                workspace_id=workspace.id,
                user_id=member["user"]["id"],
                role="member",
                permission="view",
            )
        )
        db.commit()

        cred = create_for_user(db, owner["user"]["id"], "Team SMTP", "smtp", _smtp())
        add_share(
            db,
            owner["user"]["id"],
            cred["id"],
            target_workspace_id=workspace.id,
            permission=access.PERMISSION_USE,
        )
        rec = db.get(Credential, cred["id"])
        assert rec is not None

        assert access.can_use(db, member["user"]["id"], rec) is True
        assert access.can_manage(db, member["user"]["id"], rec) is False
        assert resolve_credentials(db, member["user"]["id"], {"smtp": cred["id"]})["smtp"]["host"] == "smtp.example.com"

        # Org membership alone must not bypass private workspace isolation.
        assert access.can_use(db, colleague["user"]["id"], rec) is False
        assert all(m["id"] != cred["id"] for m in list_for_user(db, colleague["user"]["id"]))
        with pytest.raises(CredentialError):
            resolve_credentials(db, colleague["user"]["id"], {"smtp": cred["id"]})
    finally:
        db.close()


def test_sharing_to_workspace_requires_workspace_manage_permission(client):
    owner = register(client, email="ws-target-owner@example.com")
    manager = register(client, email="ws-target-manager@example.com")
    move_user_to_org(manager["user"]["id"], owner["user"]["organization_id"])
    workspace = _make_workspace(owner["user"]["id"], owner["user"]["organization_id"], is_private=True)

    db = get_session()
    try:
        cred = create_for_user(db, owner["user"]["id"], "Owner SMTP", "smtp", _smtp())
        add_share(
            db,
            owner["user"]["id"],
            cred["id"],
            target_user_id=manager["user"]["id"],
            permission=access.PERMISSION_MANAGE,
        )
        # The manager can manage the credential via direct share but is not a
        # workspace member, so it must not publish the credential to it.
        with pytest.raises(CredentialError) as exc:
            add_share(
                db,
                manager["user"]["id"],
                cred["id"],
                target_workspace_id=workspace.id,
            )
        assert exc.value.code == "SHARE_TARGET_NOT_FOUND"
    finally:
        db.close()

    targets = client.get(
        "/api/credentials/share-targets", headers=auth_headers(manager["token"])
    )
    assert targets.status_code == 200, targets.text
    assert all(w["id"] != workspace.id for w in targets.json()["data"]["workspaces"])


def test_share_validation_and_removal(client):
    owner = register(client, email="validate-owner@example.com")
    viewer = register(client, email="validate-viewer@example.com")
    move_user_to_org(viewer["user"]["id"], owner["user"]["organization_id"])
    db = get_session()
    try:
        cred = create_for_user(db, owner["user"]["id"], "Validated SMTP", "smtp", _smtp())
        with pytest.raises(CredentialError) as exc:
            add_share(db, owner["user"]["id"], cred["id"], target_user_id=owner["user"]["id"])
        assert exc.value.code == "INVALID_SHARE_TARGET"

        with pytest.raises(CredentialError) as exc:
            add_share(
                db,
                owner["user"]["id"],
                cred["id"],
                target_user_id=viewer["user"]["id"],
                permission="admin",
            )
        assert exc.value.code == "INVALID_SHARE_PERMISSION"

        share = add_share(
            db,
            owner["user"]["id"],
            cred["id"],
            target_user_id=viewer["user"]["id"],
            permission=access.PERMISSION_USE,
        )
        rec = db.get(Credential, cred["id"])
        assert rec is not None and access.can_use(db, viewer["user"]["id"], rec) is True

        remove_share(db, owner["user"]["id"], cred["id"], share["id"])
        assert access.can_use(db, viewer["user"]["id"], rec) is False
        assert db.get(CredentialShare, share["id"]) is None
    finally:
        db.close()


def test_shared_credential_api_enforces_use_vs_manage(client):
    owner = register(client, email="api-share-owner@example.com")
    viewer = register(client, email="api-share-viewer@example.com")
    move_user_to_org(viewer["user"]["id"], owner["user"]["organization_id"])

    db = get_session()
    try:
        cred = create_for_user(db, owner["user"]["id"], "API SMTP", "smtp", _smtp())
        add_share(
            db,
            owner["user"]["id"],
            cred["id"],
            target_user_id=viewer["user"]["id"],
            permission=access.PERMISSION_USE,
        )
    finally:
        db.close()

    viewer_headers = auth_headers(viewer["token"])
    owner_headers = auth_headers(owner["token"])

    listed = client.get("/api/credentials", headers=viewer_headers)
    assert listed.status_code == 200, listed.text
    row = next(c for c in listed.json()["data"] if c["id"] == cred["id"])
    assert row["permission"] == "use"
    assert row["is_owner"] is False
    assert "password" not in row
    assert "super-secret-value" not in listed.text

    # Use-only recipients can inspect health/policy history but not mutate state.
    assert client.get(f"/api/credentials/{cred['id']}/policy", headers=viewer_headers).status_code == 200
    assert client.get(f"/api/credentials/{cred['id']}/history", headers=viewer_headers).status_code == 200
    assert client.patch(
        f"/api/credentials/{cred['id']}/policy", headers=viewer_headers, json={"mode": "manual"}
    ).status_code == 404
    assert client.patch(
        f"/api/credentials/{cred['id']}", headers=viewer_headers, json={"name": "Hijacked"}
    ).status_code == 404
    assert client.get(f"/api/credentials/{cred['id']}/shares", headers=viewer_headers).status_code == 404
    assert client.post(
        f"/api/credentials/{cred['id']}/shares",
        headers=viewer_headers,
        json={"target_workspace_id": "ws_x", "permission": "use"},
    ).status_code == 404
    assert client.delete(f"/api/credentials/{cred['id']}", headers=viewer_headers).status_code == 404

    # The owner retains manage access, including policy mutation.
    updated = client.patch(
        f"/api/credentials/{cred['id']}/policy", headers=owner_headers, json={"mode": "manual"}
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["data"]["mode"] == "manual"
