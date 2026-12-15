"""End-user credential template and per-user connection tests."""

from __future__ import annotations

import pytest

from app.credentials import service
from app.db import get_session
from tests.test_api.conftest import auth_headers, move_user_to_org, register


def _register(client, email):
    return register(client, email=email)


def _template(db, owner_id, name="User Google Sheets"):
    return service.create_template_for_user(
        db,
        owner_id,
        name,
        "google_sheets",
        {"client_id": "app-client", "client_secret": "app-secret"},
    )


def test_end_user_template_requires_connection_and_isolates_users(client):
    owner = _register(client, "eu-owner@example.com")
    user_a = _register(client, "eu-a@example.com")
    user_b = _register(client, "eu-b@example.com")
    move_user_to_org(user_a["user"]["id"], owner["user"]["organization_id"])
    move_user_to_org(user_b["user"]["id"], owner["user"]["organization_id"])
    db = get_session()
    try:
        tpl = _template(db, owner["user"]["id"])
        assert tpl["is_template"] is True
        service.add_share(
            db,
            owner["user"]["id"],
            tpl["id"],
            target_user_id=user_a["user"]["id"],
            permission="use",
        )
        service.add_share(
            db,
            owner["user"]["id"],
            tpl["id"],
            target_user_id=user_b["user"]["id"],
            permission="use",
        )

        with pytest.raises(service.CredentialError) as exc:
            service.resolve_credentials(db, user_a["user"]["id"], {"google_sheets": tpl["id"]})
        assert exc.value.code == "END_USER_CONNECTION_REQUIRED"

        from app.models import Credential

        template = db.get(Credential, tpl["id"])
        connected = service.connect_end_user(
            db,
            template,
            user_a["user"]["id"],
            {"refresh_token": "refresh-a", "access_token": "access-a"},
            name="User A Sheets",
        )
        resolved_a = service.resolve_credentials(
            db, user_a["user"]["id"], {"google_sheets": tpl["id"]}
        )
        assert resolved_a["google_sheets"]["refresh_token"] == "refresh-a"
        assert resolved_a["google_sheets"]["client_id"] == "app-client"
        assert resolved_a["google_sheets"]["_credential_id"] == connected.id

        with pytest.raises(service.CredentialError) as exc:
            service.resolve_credentials(db, user_b["user"]["id"], {"google_sheets": tpl["id"]})
        assert exc.value.code == "END_USER_CONNECTION_REQUIRED"

        listed = service.list_for_user(db, user_a["user"]["id"])
        meta = next(row for row in listed if row["id"] == tpl["id"])
        assert meta["end_user_connected"] is True
        assert meta["end_user_connection_credential_id"] == connected.id
    finally:
        db.close()


def test_end_user_template_rejects_stored_tokens(client):
    owner = _register(client, "eu-reject@example.com")
    db = get_session()
    try:
        with pytest.raises(service.CredentialError):
            service.create_template_for_user(
                db,
                owner["user"]["id"],
                "Bad template",
                "google_sheets",
                {"refresh_token": "should-not-be-here"},
            )
    finally:
        db.close()


def test_template_create_api_and_token_rejection(client):
    headers = auth_headers(_register(client, "eu-api@example.com")["token"])
    created = client.post(
        "/api/credentials",
        json={
            "name": "User Sheets template",
            "type": "google_sheets",
            "data": {"client_id": "app-id", "client_secret": "app-secret"},
            "is_template": True,
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    data = created.json()["data"]
    assert data["is_template"] is True
    assert data["end_user_connected"] is False

    rejected = client.post(
        "/api/credentials",
        json={
            "name": "Bad template",
            "type": "google_sheets",
            "data": {"refresh_token": "must-not-store"},
            "is_template": True,
        },
        headers=headers,
    )
    assert rejected.status_code == 422, rejected.text

