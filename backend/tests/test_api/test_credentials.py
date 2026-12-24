"""Credential endpoint tests (spec 12, 29): CRUD, encryption at rest,
never-return-data, isolation, validation."""

from __future__ import annotations

from app.db import get_session
from app.models import Credential
from app.security.crypto import decrypt_text
from tests.test_api.conftest import auth_headers, register

SMTP_DATA = {"host": "smtp.example.com", "port": 587, "username": "u", "password": "s3cret!"}


def _setup(client):
    return auth_headers(register(client)["token"])


def _create(client, headers, name="My SMTP", type_="smtp", data=SMTP_DATA):
    resp = client.post(
        "/api/credentials",
        json={"name": name, "type": type_, "data": data},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["data"]


def test_types_include_declarative_ui_metadata(client):
    headers = _setup(client)
    resp = client.get("/api/credentials/types", headers=headers)
    assert resp.status_code == 200, resp.text
    types = {item["type"]: item for item in resp.json()["data"]}
    assert types["hubspot"]["ui"]["flow"] == "connected_app"
    assert types["hubspot"]["ui"]["supports_connect"] is True
    assert types["meta_ads"]["ui"]["flow"] == "oauth_token"
    assert types["meta_ads"]["ui"]["field_widgets"]["static_token"] == "boolean"
    assert "leads_retrieval" in types["meta_ads"]["ui"]["scopes"]
    assert types["meta_ads"]["parameters_schema"]["required"] == ["access_token"]
    assert types["linkedin_ads"]["parameters_schema"]["required"] == ["access_token"]
    wp_schema = types["wordpress"]["parameters_schema"]
    wp_props = wp_schema["properties"]
    assert {"username", "password", "access_token", "oauth"} <= set(wp_props)
    assert "refresh_token" in types["google_sheets"]["parameters_schema"]["properties"]
    assert types["wordpress"]["ui"]["flow"] == "basic"
    assert types["wordpress"]["ui"]["docs_url"].startswith("https://developer.wordpress.com")
    assert types["wordpress"]["supportsOAuth"] is True
    assert types["google_ads"]["ui"]["flow"] == "managed_oauth"
    assert types["google_ads"]["ui"]["supports_connect"] is True
    assert types["google_ads"]["parameters_schema"]["required"] == [
        "client_id",
        "client_secret",
        "refresh_token",
    ]
    assert types["google_analytics"]["ui"]["flow"] == "managed_oauth"
    assert types["google_analytics"]["ui"]["supports_connect"] is True
    assert types["google_analytics"]["parameters_schema"]["required"] == [
        "client_id",
        "client_secret",
        "refresh_token",
    ]


def test_connector_credential_required_fields_enforced(client):
    headers = _setup(client)
    for type_ in ("meta_ads", "linkedin_ads", "google_ads"):
        resp = client.post(
            "/api/credentials",
            json={"name": f"empty {type_}", "type": type_, "data": {}},
            headers=headers,
        )
        assert resp.status_code == 422, (type_, resp.text)
        assert "Missing required credential field" in resp.text, (type_, resp.text)

    wp_empty = client.post(
        "/api/credentials",
        json={"name": "empty wordpress", "type": "wordpress", "data": {}},
        headers=headers,
    )
    assert wp_empty.status_code == 422, wp_empty.text
    assert "WordPress credential needs" in wp_empty.text

    wp_oauth = client.post(
        "/api/credentials",
        json={"name": "WP OAuth", "type": "wordpress", "data": {"access_token": "wp-oauth-token"}},
        headers=headers,
    )
    assert wp_oauth.status_code == 201, wp_oauth.text

    valid = client.post(
        "/api/credentials",
        json={
            "name": "Meta test",
            "type": "meta_ads",
            "data": {"access_token": "test-page-token"},
        },
        headers=headers,
    )
    assert valid.status_code == 201, valid.text


def test_create_and_list_returns_metadata_only(client):
    headers = _setup(client)
    meta = _create(client, headers)
    assert {"id", "name", "type"}.issubset(set(meta))
    assert set(meta).issubset({
        "id", "name", "type", "expired", "state", "mode",
        "auth_method", "credential_mode", "can_reconnect", "supports_refresh",
        "token_expired", "reauth_required", "owner_scope", "workspace_id",
        "last_tested_at", "last_test_ok", "last_test_message", "last_used_at",
        "created_at", "updated_at", "permission", "is_owner", "is_template",
        "end_user_connected", "end_user_connection_id", "end_user_connection_credential_id",
    })
    assert "data" not in meta
    assert meta["name"] == "My SMTP"
    assert meta["type"] == "smtp"

    listed = client.get("/api/credentials", headers=headers).json()["data"]
    assert listed == [meta]


def test_create_requires_auth(client):
    assert client.post("/api/credentials", json={"name": "x", "type": "smtp", "data": SMTP_DATA}).status_code == 401


def test_create_rejects_unknown_type(client):
    headers = _setup(client)
    resp = client.post(
        "/api/credentials",
        json={"name": "x", "type": "slack", "data": {}},
        headers=headers,
    )
    assert resp.status_code == 422


def test_create_validates_data(client):
    headers = _setup(client)
    resp = client.post(
        "/api/credentials",
        json={"name": "x", "type": "smtp", "data": {"host": ""}},
        headers=headers,
    )
    assert resp.status_code == 422


def test_validation_error_does_not_echo_secret_input(client):
    headers = _setup(client)
    secret = "DO_NOT_ECHO_THIS_SECRET_123"
    resp = client.post(
        "/api/credentials",
        json={
            "name": "bad shape",
            "type": "http",
            "data": {"api_key": {"unexpected": secret}},
        },
        headers=headers,
    )
    assert resp.status_code == 422
    assert secret not in resp.text
    assert "api_key" in resp.text


def test_stored_blob_is_encrypted_and_round_trips(client):
    headers = _setup(client)
    meta = _create(client, headers, data={"host": "smtp.example.com", "password": "topsecret"})

    db = get_session()
    try:
        rec = db.get(Credential, meta["id"])
        assert rec is not None
        assert b"topsecret" not in rec.data
        assert b"smtp.example.com" not in rec.data
        assert "topsecret" not in str(rec.data)
        import json

        decrypted = json.loads(decrypt_text(rec.data))
        assert decrypted["password"] == "topsecret"
    finally:
        db.close()


def test_delete(client):
    headers = _setup(client)
    meta = _create(client, headers)
    assert client.delete(f"/api/credentials/{meta['id']}", headers=headers).status_code == 204
    assert client.get("/api/credentials", headers=headers).json()["data"] == []


def test_delete_foreign_credential_404(client):
    headers = _setup(client)
    meta = _create(client, headers)
    token_b = register(client, email="b@b.com", password="Password123!")["token"]
    assert client.delete(f"/api/credentials/{meta['id']}", headers=auth_headers(token_b)).status_code == 404


def test_list_isolated_between_users(client):
    headers_a = _setup(client)
    _create(client, headers_a)
    token_b = register(client, email="c@c.com", password="Password123!")["token"]
    assert client.get("/api/credentials", headers=auth_headers(token_b)).json()["data"] == []


def test_credential_types_catalog(client):
    headers = _setup(client)
    types = client.get("/api/credentials/types", headers=headers).json()["data"]
    kinds = {t["type"] for t in types}
    assert {"smtp", "database", "http", "llm", "salesforce"} <= kinds
    smtp = next(t for t in types if t["type"] == "smtp")
    assert "host" in smtp["parameters_schema"]["properties"]
    assert smtp["secret_fields"] == ["password"]
    http = next(t for t in types if t["type"] == "http")
    assert set(http["secret_fields"]) == {"api_key", "password"}
    sf = next(t for t in types if t["type"] == "salesforce")
    assert set(sf["secret_fields"]) == {"client_secret", "password", "refresh_token", "private_key"}
    assert "instance_url" in sf["parameters_schema"]["properties"]


def test_create_salesforce_credential_roundtrip(client):
    headers = _setup(client)
    data = {
        "instance_url": "https://login.salesforce.com",
        "client_id": "cid",
        "client_secret": "secret",
        "username": "u@example.com",
        "password": "pw+token",
    }
    resp = client.post("/api/credentials", json={"name": "SF", "type": "salesforce", "data": data}, headers=headers)
    assert resp.status_code == 201, resp.text
    meta = resp.json()["data"]
    assert {"id", "name", "type"}.issubset(set(meta))
    assert set(meta).issubset({
        "id", "name", "type", "expired", "state", "mode",
        "auth_method", "credential_mode", "can_reconnect", "supports_refresh",
        "token_expired", "reauth_required", "owner_scope", "workspace_id",
        "last_tested_at", "last_test_ok", "last_test_message", "last_used_at",
        "created_at", "updated_at", "permission", "is_owner", "is_template",
        "end_user_connected", "end_user_connection_id", "end_user_connection_credential_id",
    })
    assert "data" not in meta

    # Metadata only: decrypted payload must round-trip, never be echoed
    from app.db import get_session
    from app.models import Credential
    from app.security.crypto import decrypt_text

    db = get_session()
    rec = db.get(Credential, meta["id"])
    assert rec is not None
    plaintext = decrypt_text(rec.data)
    assert '"client_secret": "secret"' in plaintext
    db.close()


def test_list_surfaces_expired_access_token_state(client):
    """Expired OAuth tokens must surface EXPIRING_SOON (with refresh_token) or expired=True (without refresh)."""
    import json
    import time

    from app.security.crypto import encrypt_text

    headers = _setup(client)
    sf_seed = {
        "instance_url": "https://login.salesforce.com",
        "client_id": "cid",
        "client_secret": "secret",
        "username": "u@example.com",
        "password": "pw",
    }
    with_refresh = _create(
        client,
        headers,
        name="Salesforce With Refresh",
        type_="salesforce",
        data=sf_seed,
    )
    without_refresh = _create(
        client,
        headers,
        name="Salesforce No Refresh",
        type_="salesforce",
        data=sf_seed,
    )

    # Also ensure raw expires_at timestamp is persisted encrypted for _auth_metadata
    db = get_session()
    try:
        for cid, has_ref in ((with_refresh["id"], True), (without_refresh["id"], False)):
            rec = db.get(Credential, cid)
            assert rec is not None
            payload = {
                "oauth": True,
                "access_token": "old_access",
                "expires_at": time.time() - 3600,
            }
            if has_ref:
                payload["refresh_token"] = "valid_refresh"
            rec.data = encrypt_text(json.dumps(payload))
        db.commit()
    finally:
        db.close()

    listed = {item["id"]: item for item in client.get("/api/credentials", headers=headers).json()["data"]}
    ref_meta = listed[with_refresh["id"]]
    assert ref_meta["token_expired"] is True
    assert ref_meta["reauth_required"] is False
    assert ref_meta["state"] == "EXPIRING_SOON"

    no_ref_meta = listed[without_refresh["id"]]
    assert no_ref_meta["token_expired"] is True
    assert no_ref_meta["reauth_required"] is True
    assert no_ref_meta["expired"] is True
