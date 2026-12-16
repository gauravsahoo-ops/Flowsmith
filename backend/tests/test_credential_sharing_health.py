"""Credential health metadata and team sharing tests."""

from __future__ import annotations

from app.credentials import access
from app.credentials.service import add_share, create_for_user, list_for_user, resolve_credentials
from app.db import get_session
from tests.test_api.conftest import move_user_to_org, register


def _register(client, email: str) -> dict:
    return register(client, email=email)


def test_credential_can_be_shared_for_use_but_not_management(client):
    owner = _register(client, "owner@example.com")
    viewer = _register(client, "viewer@example.com")
    move_user_to_org(viewer["user"]["id"], owner["user"]["organization_id"])
    db = get_session()
    try:
        cred = create_for_user(
            db,
            owner["user"]["id"],
            "Shared SMTP",
            "smtp",
            {"host": "smtp.example.com", "port": 587, "username": "u", "password": "p"},
        )
        add_share(
            db,
            owner["user"]["id"],
            cred["id"],
            target_user_id=viewer["user"]["id"],
            permission=access.PERMISSION_USE,
        )

        from app.models import Credential

        rec = db.get(Credential, cred["id"])
        assert rec is not None
        assert access.can_use(db, viewer["user"]["id"], rec) is True
        assert access.can_manage(db, viewer["user"]["id"], rec) is False

        resolved = resolve_credentials(db, viewer["user"]["id"], {"smtp": cred["id"]})
        assert resolved["smtp"]["host"] == "smtp.example.com"
        assert rec.last_used_at is not None
    finally:
        db.close()


def test_credential_share_can_grant_management(client):
    owner = _register(client, "owner2@example.com")
    manager = _register(client, "manager2@example.com")
    move_user_to_org(manager["user"]["id"], owner["user"]["organization_id"])
    db = get_session()
    try:
        cred = create_for_user(
            db,
            owner["user"]["id"],
            "Managed SMTP",
            "smtp",
            {"host": "smtp.example.com", "port": 587, "username": "u", "password": "p"},
        )
        add_share(
            db,
            owner["user"]["id"],
            cred["id"],
            target_user_id=manager["user"]["id"],
            permission=access.PERMISSION_MANAGE,
        )
        from app.models import Credential

        rec = db.get(Credential, cred["id"])
        assert access.can_manage(db, manager["user"]["id"], rec) is True
    finally:
        db.close()


def test_workspace_credential_is_usable_by_members_and_manageable_by_editors(client):
    import uuid

    from app.models import Workspace, WorkspaceMember

    owner = _register(client, "ws-owner@example.com")
    viewer = _register(client, "ws-viewer@example.com")
    move_user_to_org(viewer["user"]["id"], owner["user"]["organization_id"])
    db = get_session()
    try:
        workspace = Workspace(
            id=f"ws_{uuid.uuid4().hex[:8]}",
            name="Revenue Ops",
            organization_id=owner["user"]["organization_id"],
            creator_id=owner["user"]["id"],
            is_private=True,
        )
        db.add(workspace)
        db.flush()
        db.add(WorkspaceMember(
            workspace_id=workspace.id,
            user_id=owner["user"]["id"],
            role="admin",
            permission="admin",
        ))
        db.add(WorkspaceMember(
            workspace_id=workspace.id,
            user_id=viewer["user"]["id"],
            role="member",
            permission="view",
        ))
        db.commit()
        cred = create_for_user(
            db,
            owner["user"]["id"],
            "Workspace SMTP",
            "smtp",
            {"host": "smtp.example.com", "port": 587, "username": "u", "password": "p"},
            owner_scope="workspace",
            workspace_id=workspace.id,
        )
        from app.models import Credential

        rec = db.get(Credential, cred["id"])
        assert access.can_use(db, viewer["user"]["id"], rec) is True
        assert access.can_manage(db, viewer["user"]["id"], rec) is False
        assert access.can_manage(db, owner["user"]["id"], rec) is True
        resolved = resolve_credentials(db, viewer["user"]["id"], {"smtp": cred["id"]})
        assert resolved["smtp"]["host"] == "smtp.example.com"
    finally:
        db.close()


def test_health_metadata_persists_without_secrets(client):
    from app.credentials.service import record_test_result

    owner = _register(client, "health@example.com")
    db = get_session()
    try:
        cred = create_for_user(
            db,
            owner["user"]["id"],
            "Health SMTP",
            "smtp",
            {"host": "smtp.example.com", "port": 587, "username": "u", "password": "p"},
        )
        record_test_result(db, cred["id"], ok=False, message="Authentication failed.")
        meta = [m for m in list_for_user(db, owner["user"]["id"]) if m["id"] == cred["id"]][0]
        assert meta["last_test_ok"] is False
        assert meta["last_test_message"] == "Authentication failed."
        assert "password" not in meta
    finally:
        db.close()


def test_resolve_credentials_commits_last_used_without_holding_row_lock(client):
    """Concurrent provider calls must not serialize on the credential row."""
    from sqlalchemy import text

    from app.models import Credential

    owner = _register(client, "used-lock@example.com")
    db = get_session()
    other = None
    try:
        cred = create_for_user(
            db,
            owner["user"]["id"],
            "Lock Check SMTP",
            "smtp",
            {"host": "smtp.example.com", "port": 587, "username": "u", "password": "p"},
        )
        resolved = resolve_credentials(db, owner["user"]["id"], {"smtp": cred["id"]})
        assert resolved["smtp"]["host"] == "smtp.example.com"
        rec = db.get(Credential, cred["id"])
        assert rec is not None and rec.last_used_at is not None

        # If resolve_credentials had flushed an UPDATE and left its transaction
        # open, this second session would block on the credential row lock.
        other = get_session()
        other.execute(text("SET LOCAL lock_timeout = '500ms'"))
        other.execute(
            text("UPDATE credentials SET last_used_at = now() WHERE id = :id"),
            {"id": cred["id"]},
        )
        other.commit()
    finally:
        if other is not None:
            other.close()
        db.close()
