"""Connect Salesforce OAuth tests (Phase 21):

- connect endpoint: auth required, server config required, authorize URL + state
- callback endpoint: state validation (missing/invalid/used/expired), code
  exchange, encrypted credential creation, reconnect replacement, failure path
- provider: server-side client id/secret injection for OAuth connections
- credential model: OAuth-mode validation

The external Salesforce calls (token exchange + identity lookup) are scripted
at the SafeHTTPClient seam, the same pattern used by test_salesforce_credentials.py.
"""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.config import Settings
from app.connectors import get_registry, register_builtin_connectors
from app.credentials import service
from app.db import get_session
from app.models import Credential, OAuthState, User
from app.providers.salesforce import SalesforceProviderClient
from app.security.crypto import decrypt_text
from tests.test_api.conftest import auth_headers, register


def _settings(**overrides) -> Settings:
    defaults = {
        "salesforce_client_id": "SRV_CID_123",
        "salesforce_client_secret": "SRV_SECRET_456",
        "salesforce_redirect_uri": "http://localhost:8000/api/auth/salesforce/callback",
        "salesforce_login_url": "https://login.salesforce.com",
        "salesforce_api_version": "v63.0",
        "salesforce_scopes": "refresh_token full api",
        "oauth_state_ttl_seconds": 600,
    }
    defaults.update(overrides)
    return Settings(**defaults)


class FakeHTTPClient:
    """Scripted SafeHTTPClient replacement: records calls, returns responses in order."""

    def __init__(self, responses: list[httpx.Response]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        pass

    async def request(self, method, url, **kwargs) -> httpx.Response:
        self.calls.append((method, url, kwargs))
        return self.responses.pop(0)

    async def get(self, url, **kwargs) -> httpx.Response:
        self.calls.append(("GET", url, kwargs))
        return self.responses.pop(0)


def _json_response(status: int, payload: Any) -> httpx.Response:
    return httpx.Response(status, json=payload, request=httpx.Request("GET", "http://fake"))


def _patch_client(responses: list[httpx.Response]):
    fake = FakeHTTPClient(responses)
    cm = MagicMock()
    cm.__aenter__.return_value = fake
    cm.__aexit__ = AsyncMock(return_value=False)
    p1 = patch("app.api.oauth.get_safe_http_client", return_value=cm)
    p2 = patch("app.credentials.service.get_safe_http_client", return_value=cm)
    p3 = patch("app.security.safe_http_client.get_safe_http_client", return_value=cm)
    p1.start()
    p2.start()
    p3.start()

    class MultiPatcher:
        def stop(self):
            p1.stop()
            p2.stop()
            p3.stop()

    return MultiPatcher(), fake


@pytest.fixture(autouse=True)
def _configure_oauth(monkeypatch):
    settings = _settings()
    monkeypatch.setattr("app.api.oauth.get_settings", lambda: settings)
    monkeypatch.setattr("app.providers.salesforce.get_settings", lambda: settings)
    yield settings


@pytest.fixture(autouse=True)
def _connectors_registered():
    registry = get_registry()
    registry.initialize()
    register_builtin_connectors()
    yield


@pytest.fixture
def client():
    """TestClient without redirect-following (callback returns 302s)."""
    from fastapi.testclient import TestClient

    from app.main import app as fastapi_app

    return TestClient(fastapi_app, follow_redirects=False)


def _setup(client):
    return auth_headers(register(client)["token"])


def _connect(client, headers, login_url=None) -> dict:
    body = {"login_url": login_url} if login_url else {}
    resp = client.post("/api/auth/salesforce/connect", json=body, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def _error_of(location: str) -> str:
    return parse_qs(urlparse(location).query).get("error", [""])[0]


def _count_sf_credentials(client, headers) -> int:
    creds = client.get("/api/credentials", headers=headers).json()["data"]
    return len([c for c in creds if c["type"] == "salesforce"])
    creds = client.get("/api/credentials", headers=headers).json()["data"]
    return len([c for c in creds if c["type"] == "salesforce"])


TOKEN_PAYLOAD = {
    "access_token": "access123",
    "refresh_token": "refresh_oauth_secret_999",
    "instance_url": "https://orgfarm-a3163db0ee-dev-ed.develop.my.salesforce.com",
    "id": "https://login.salesforce.com/id/00Dfake/005fake",
    "token_type": "Bearer",
    "scope": "refresh_token full api",
}


# ----------------------------------------------------------------------
# Connect endpoint
# ----------------------------------------------------------------------


def test_connect_requires_auth(client):
    resp = client.post("/api/auth/salesforce/connect", json={})
    assert resp.status_code in (401, 403)
    assert "Missing bearer token" in resp.text or "Invalid" in resp.text


def test_connect_requires_server_config(client, monkeypatch):
    from app.api import oauth as oauth_mod

    empty = Settings(
        salesforce_client_id="",
        salesforce_client_secret="",
        salesforce_redirect_uri="",
    )
    monkeypatch.setattr(oauth_mod, "get_settings", lambda: empty)
    headers = _setup(client)
    resp = client.post("/api/auth/salesforce/connect", json={}, headers=headers)
    assert resp.status_code == 422
    assert "not configured" in resp.json()["detail"]


def test_connect_returns_authorize_url_and_persists_state(client, _configure_oauth):
    headers = _setup(client)
    data = _connect(client, headers)

    assert data["authorize_url"].startswith("https://login.salesforce.com/services/oauth2/authorize?")
    assert "response_type=code" in data["authorize_url"]
    assert "client_id=SRV_CID_123" in data["authorize_url"]
    assert "redirect_uri=http%3A%2F%2Flocalhost%3A8000%2Fapi%2Fauth%2Fsalesforce%2Fcallback" in data["authorize_url"]
    params = parse_qs(urlparse(data["authorize_url"]).query)
    assert params["state"][0] == data["state"]
    assert params["code_challenge_method"][0] == "S256"
    challenge = params["code_challenge"][0]

    db = get_session()
    try:
        row = db.get(OAuthState, data["state"])
        assert row is not None
        user = db.get(User, row.user_id)
        assert user is not None
        assert row.user_id == user.id
        assert row.login_url == "https://login.salesforce.com"
        assert row.used is False
        assert row.code_verifier
        assert row.code_verifier not in data["authorize_url"]
        expected = (
            base64.urlsafe_b64encode(hashlib.sha256(row.code_verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        assert challenge == expected
    finally:
        db.close()


def test_connect_uses_custom_login_url(client, _configure_oauth):
    headers = _setup(client)
    data = _connect(client, headers, login_url="https://orgfarm-a3163db0ee-dev-ed.develop.my.salesforce.com")
    assert data["authorize_url"].startswith(
        "https://orgfarm-a3163db0ee-dev-ed.develop.my.salesforce.com/services/oauth2/authorize?"
    )


# ----------------------------------------------------------------------
# Callback endpoint
# ----------------------------------------------------------------------


def test_callback_missing_code_or_state_redirects_failed(client):
    resp = client.get("/api/auth/salesforce/callback")
    assert resp.status_code == 302
    assert "ok=0" in resp.headers["location"]


def test_callback_invalid_state_redirects_failed(client, _configure_oauth):
    resp = client.get("/api/auth/salesforce/callback?code=c1&state=forged")
    assert resp.status_code == 302
    assert "ok=0" in resp.headers["location"]
    assert _error_of(resp.headers["location"]) == "invalid state"


def test_callback_rejects_state_without_browser_cookie(client, _configure_oauth):
    """OAuth login CSRF: a valid server-side state is not enough.

    An attacker can start a flow on their own account and send the authorize
    URL to a victim. The callback must reject the flow unless the browser
    that started it presents the matching HttpOnly cookie.
    """
    headers = _setup(client)
    state = _connect(client, headers)["state"]
    client.cookies.clear()

    resp = client.get(f"/api/auth/salesforce/callback?code=stolen&state={state}")

    assert resp.status_code == 302
    assert _error_of(resp.headers["location"]) == "invalid state"
    assert _count_sf_credentials(client, headers) == 0


def test_callback_rejects_used_state(client, _configure_oauth):
    headers = _setup(client)
    state = _connect(client, headers)["state"]
    patcher, _fake = _patch_client([
        _json_response(200, TOKEN_PAYLOAD),
        _json_response(200, {"username": "user@example.com"}),
    ])
    try:
        first = client.get(f"/api/auth/salesforce/callback?code=good1&state={state}")
        assert first.status_code == 302
        assert "ok=1" in first.headers["location"]
        second = client.get(f"/api/auth/salesforce/callback?code=replay&state={state}")
        assert second.status_code == 302
        assert _error_of(second.headers["location"]) == "state already used"
    finally:
        patcher.stop()


def test_callback_success_creates_encrypted_credential(client, _configure_oauth):
    headers = _setup(client)
    state = _connect(client, headers)["state"]
    patcher, fake = _patch_client([
        _json_response(200, TOKEN_PAYLOAD),
        _json_response(200, {"username": "user@example.com"}),
    ])
    try:
        resp = client.get(f"/api/auth/salesforce/callback?code=good1&state={state}")
    finally:
        patcher.stop()

    assert resp.status_code == 302
    assert "ok=1" in resp.headers["location"]

    # The token exchange hit the org's authorization server with the
    # server-side client id/secret.
    method, url, kwargs = fake.calls[0]
    assert method == "POST"
    assert url == "https://login.salesforce.com/services/oauth2/token"
    assert "grant_type=authorization_code" in kwargs["data"]
    assert "code=good1" in kwargs["data"]
    assert "client_id=SRV_CID_123" in kwargs["data"]
    assert "client_secret=SRV_SECRET_456" in kwargs["data"]
    assert "redirect_uri=http%3A%2F%2Flocalhost%3A8000%2Fapi%2Fauth%2Fsalesforce%2Fcallback" in kwargs["data"]

    # The token exchange asks for an uncompressed body (Salesforce/F5
    # gzip quirk) so the single-use code never needs a replay.
    assert kwargs["headers"]["Accept-Encoding"] == "identity"
    # The body is pre-encoded: the form content type MUST be explicit,
    # otherwise Salesforce answers unsupported_grant_type (Phase 36 fix).
    assert kwargs["headers"]["Content-Type"] == "application/x-www-form-urlencoded"

    # PKCE: the token exchange sends the verifier bound to the state row.
    db = get_session()
    try:
        row = db.get(OAuthState, state)
        assert row is not None
        assert f"code_verifier={row.code_verifier}" in kwargs["data"]
    finally:
        db.close()

# Identity lookup used the access token, which is never persisted.
    _method, _get_url, get_kwargs = fake.calls[1]
    assert get_kwargs["headers"]["Authorization"] == "Bearer access123"
    assert get_kwargs["headers"]["Accept-Encoding"] == "identity"

    creds = client.get("/api/credentials", headers=headers).json()["data"]
    assert len(creds) == 1
    assert creds[0]["type"] == "salesforce"
    assert creds[0]["name"] == "Salesforce (user@example.com)"

    db = get_session()
    try:
        rec = db.get(Credential, creds[0]["id"])
        assert rec is not None
        assert b"refresh_oauth_secret_999" not in rec.data  # encrypted at rest
        plain = json.loads(decrypt_text(rec.data))
        assert plain["refresh_token"] == "refresh_oauth_secret_999"
        assert plain["oauth"] is True
        assert plain["instance_url"] == TOKEN_PAYLOAD["instance_url"]
        assert plain["login_url"] == "https://login.salesforce.com"
        assert plain["username"] == "user@example.com"
        assert plain["client_id"] == ""
        assert plain["client_secret"] == ""
    finally:
        db.close()


def test_callback_reconnect_replaces_previous_connection(client, _configure_oauth):
    headers = _setup(client)
    state1 = _connect(client, headers)["state"]
    patcher, _fake = _patch_client([
        _json_response(200, TOKEN_PAYLOAD),
        _json_response(200, {"username": "user@example.com"}),
    ])
    try:
        client.get(f"/api/auth/salesforce/callback?code=c1&state={state1}")
    finally:
        patcher.stop()
    assert _count_sf_credentials(client, headers) == 1

    state2 = _connect(client, headers)["state"]
    patcher, fake = _patch_client([
        _json_response(200, TOKEN_PAYLOAD),
        _json_response(200, {"username": "user@example.com"}),
    ])
    try:
        client.get(f"/api/auth/salesforce/callback?code=c2&state={state2}")
    finally:
        patcher.stop()

    creds = client.get("/api/credentials", headers=headers).json()["data"]
    assert len(creds) == 1  # previous OAuth connection replaced
    assert creds[0]["name"] == "Salesforce (user@example.com)"


def test_callback_failure_creates_no_credential(client, _configure_oauth):
    headers = _setup(client)
    state = _connect(client, headers)["state"]
    patcher, _fake = _patch_client([
        _json_response(400, {"error": "invalid_grant", "error_description": "expired authorization code"}),
    ])
    try:
        resp = client.get(f"/api/auth/salesforce/callback?code=bad&state={state}")
    finally:
        patcher.stop()

    assert resp.status_code == 302
    assert "ok=0" in resp.headers["location"]
    assert _error_of(resp.headers["location"]) == "expired authorization code"
    assert _count_sf_credentials(client, headers) == 0


# ----------------------------------------------------------------------
# Multi-user isolation
# ----------------------------------------------------------------------


def test_oauth_connection_scoped_to_owning_user(client, _configure_oauth):
    headers_a = _setup(client)
    state = _connect(client, headers_a)["state"]
    patcher, _fake = _patch_client([
        _json_response(200, TOKEN_PAYLOAD),
        _json_response(200, {"username": "a@example.com"}),
    ])
    try:
        client.get(f"/api/auth/salesforce/callback?code=c1&state={state}")
    finally:
        patcher.stop()

    # User B cannot see or use A's connection.
    headers_b = auth_headers(register(client, email="b@b.com")["token"])
    assert _count_sf_credentials(client, headers_b) == 0

    # A forged callback with B's identity cannot reuse A's state (state is
    # bound to A in the oauth_states table).
    resp = client.get(f"/api/auth/salesforce/callback?code=c2&state={state}", headers=headers_b)
    assert resp.status_code == 302
    assert _error_of(resp.headers["location"]) == "state already used"
    assert _count_sf_credentials(client, headers_b) == 0


# ----------------------------------------------------------------------
# Provider: server-side config injection for OAuth connections
# ----------------------------------------------------------------------


async def test_provider_injects_server_config_for_oauth_credentials(_configure_oauth):
    patcher, fake = _patch_provider_client([
        _json_response(200, TOKEN_PAYLOAD),
        _json_response(200, {"totalSize": 0, "done": True, "records": []}),
    ])
    try:
        provider = SalesforceProviderClient()
        creds = {
            "instance_url": "https://orgfarm-a3163db0ee-dev-ed.develop.my.salesforce.com",
            "login_url": "https://login.salesforce.com",
            "refresh_token": "refresh_oauth_secret_999",
            "username": "user@example.com",
            "oauth": True,
            "api_version": "v63.0",
            "client_id": "",
            "client_secret": "",
        }
        await provider.query(creds, "SELECT Id FROM Account")
    finally:
        patcher.stop()

    method, url, kwargs = fake.calls[0]
    assert method == "POST"
    assert url == "https://login.salesforce.com/services/oauth2/token"
    assert "client_id=SRV_CID_123" in kwargs["data"]
    assert "client_secret=SRV_SECRET_456" in kwargs["data"]
    assert "refresh_token=refresh_oauth_secret_999" in kwargs["data"]


def _patch_provider_client(responses: list[httpx.Response]):
    fake = FakeHTTPClient(responses)
    cm = MagicMock()
    cm.__aenter__.return_value = fake
    cm.__aexit__ = AsyncMock(return_value=False)
    patcher = patch("app.providers.salesforce.get_safe_http_client", return_value=cm)
    patcher.start()
    return patcher, fake


# ----------------------------------------------------------------------
# Credential model: OAuth mode
# ----------------------------------------------------------------------


def test_oauth_credential_requires_refresh_token(client):
    headers = _setup(client)
    data = {
        "instance_url": "https://orgfarm-a3163db0ee-dev-ed.develop.my.salesforce.com",
        "oauth": True,
        "client_id": "",
        "client_secret": "",
    }
    resp = client.post("/api/credentials", json={"name": "SF OAuth", "type": "salesforce", "data": data}, headers=headers)
    assert resp.status_code == 422, resp.text


def test_oauth_credential_allows_empty_client_id_secret(client):
    headers = _setup(client)
    data = {
        "instance_url": "https://orgfarm-a3163db0ee-dev-ed.develop.my.salesforce.com",
        "refresh_token": "refresh_oauth_secret_999",
        "oauth": True,
        "username": "user@example.com",
        "client_id": "",
        "client_secret": "",
    }
    resp = client.post("/api/credentials", json={"name": "SF OAuth", "type": "salesforce", "data": data}, headers=headers)
    assert resp.status_code == 201, resp.text

    db = get_session()
    try:
        meta = resp.json()["data"]
        assert meta is not None
        rec = db.get(Credential, meta["id"])
        assert rec is not None
        assert b"refresh_oauth_secret_999" not in rec.data
        plain = json.loads(decrypt_text(rec.data))
        assert plain["oauth"] is True
    finally:
        db.close()


# ----------------------------------------------------------------------
# Multi-account support & Total Logout Revocation
# ----------------------------------------------------------------------


def test_connect_supports_prompt_parameter(client, _configure_oauth):
    headers = _setup(client)
    resp = client.post("/api/auth/salesforce/connect", json={"prompt": "login"}, headers=headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "prompt=login" in data["authorize_url"]


def test_callback_allows_multiple_distinct_accounts(client, _configure_oauth):
    """Multiple distinct accounts (e.g. user1@example.com and user2@example.com)

    coexist as separate credentials rather than overwriting each other.
    """
    headers = _setup(client)

    # 1. Connect Account 1
    state1 = _connect(client, headers)["state"]
    payload1 = dict(TOKEN_PAYLOAD, id="https://login.salesforce.com/id/00Dorg1/005user1")
    patcher1, _ = _patch_client([
        _json_response(200, payload1),
        _json_response(200, {"username": "user1@org1.com"}),
    ])
    try:
        r1 = client.get(f"/api/auth/salesforce/callback?code=c1&state={state1}")
        assert r1.status_code == 302
        assert "ok=1" in r1.headers["location"]
    finally:
        patcher1.stop()

    creds = client.get("/api/credentials", headers=headers).json()["data"]
    sf_creds = [c for c in creds if c["type"] == "salesforce"]
    assert len(sf_creds) == 1
    assert sf_creds[0]["name"] == "Salesforce (user1@org1.com)"
    id1 = sf_creds[0]["id"]

    # 2. Connect Account 2 (different user/org)
    state2 = _connect(client, headers)["state"]
    payload2 = dict(TOKEN_PAYLOAD, id="https://login.salesforce.com/id/00Dorg2/005user2", access_token="acc2", refresh_token="ref2")
    patcher2, _ = _patch_client([
        _json_response(200, payload2),
        _json_response(200, {"username": "user2@org2.com"}),
    ])
    try:
        r2 = client.get(f"/api/auth/salesforce/callback?code=c2&state={state2}")
        assert r2.status_code == 302
        assert "ok=1" in r2.headers["location"]
    finally:
        patcher2.stop()

    creds = client.get("/api/credentials", headers=headers).json()["data"]
    sf_creds = [c for c in creds if c["type"] == "salesforce"]
    assert len(sf_creds) == 2, "Both Salesforce accounts must coexist as separate credentials"
    names = {c["name"] for c in sf_creds}
    assert "Salesforce (user1@org1.com)" in names
    assert "Salesforce (user2@org2.com)" in names

    # 3. Reconnect Account 1: only Account 1 should update, Account 2 is untouched
    state3 = _connect(client, headers)["state"]
    payload1_new = dict(payload1, access_token="acc1_new", refresh_token="ref1_new")
    patcher3, _ = _patch_client([
        _json_response(200, payload1_new),
        _json_response(200, {"username": "user1@org1.com"}),
    ])
    try:
        r3 = client.get(f"/api/auth/salesforce/callback?code=c3&state={state3}")
        assert r3.status_code == 302
        assert "ok=1" in r3.headers["location"]
    finally:
        patcher3.stop()

    creds = client.get("/api/credentials", headers=headers).json()["data"]
    sf_creds = [c for c in creds if c["type"] == "salesforce"]
    assert len(sf_creds) == 2, "Count should remain 2 after reconnecting an existing account"

    # Verify Account 1 ID was preserved and updated
    acc1 = next(c for c in sf_creds if c["name"] == "Salesforce (user1@org1.com)")
    assert acc1["id"] == id1


def test_credential_total_logout_revokes_token_with_provider(client, _configure_oauth):
    """Logout endpoint revokes token with provider and deletes the DB credential."""
    headers = _setup(client)

    # Connect an account first
    state = _connect(client, headers)["state"]
    patcher, _ = _patch_client([
        _json_response(200, TOKEN_PAYLOAD),
        _json_response(200, {"username": "user_logout@example.com"}),
    ])
    try:
        client.get(f"/api/auth/salesforce/callback?code=good&state={state}")
    finally:
        patcher.stop()

    creds = client.get("/api/credentials", headers=headers).json()["data"]
    assert len(creds) == 1
    cred_id = creds[0]["id"]

    # Now test logout with revocation
    patcher_revoke, fake_client = _patch_client([
        _json_response(200, {}),  # Revocation endpoint response
    ])
    try:
        resp = client.post(f"/api/credentials/{cred_id}/logout", headers=headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["revoked"] is True
        assert data["id"] == cred_id
    finally:
        patcher_revoke.stop()

    # Verify revoke call was made to Salesforce revoke URL
    assert len(fake_client.calls) >= 1
    method, url, kwargs = fake_client.calls[0]
    assert method == "POST"
    assert "services/oauth2/revoke" in url
    assert "token=refresh_oauth_secret_999" in kwargs["data"]

    # Verify credential was deleted
    creds_after = client.get("/api/credentials", headers=headers).json()["data"]
    assert len(creds_after) == 0


def test_connect_uses_database_credential_when_env_empty(client, monkeypatch):
    """When server .env has no Salesforce keys, resolve from encrypted DB credential."""
    from app.api import oauth as oauth_mod

    empty = Settings(
        salesforce_client_id="",
        salesforce_client_secret="",
        salesforce_redirect_uri="",
        public_url="https://flowsmith.dev.idslogic.net",
    )
    monkeypatch.setattr(oauth_mod, "get_settings", lambda: empty)

    headers = _setup(client)
    # Save a credential in database with client_id and client_secret
    save_resp = client.post(
        "/api/credentials",
        json={
            "name": "Salesforce Connected App",
            "type": "salesforce",
            "data": {
                "client_id": "DB_CID_789",
                "client_secret": "DB_SEC_999",
                "instance_url": "https://login.salesforce.com",
                "refresh_token": "init_token",
                "oauth": True,
            },
        },
        headers=headers,
    )
    assert save_resp.status_code == 201, save_resp.text

    # Connect should now succeed by reading from database!
    resp = client.post("/api/auth/salesforce/connect", json={}, headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert "client_id=DB_CID_789" in data["authorize_url"]
    assert "redirect_uri=" in data["authorize_url"]


def test_connect_uses_request_body_client_credentials(client, monkeypatch):
    """Client ID and secret passed directly in connect request body override empty server env."""
    from app.api import oauth as oauth_mod

    empty = Settings(
        salesforce_client_id="",
        salesforce_client_secret="",
        salesforce_redirect_uri="",
        public_url="https://flowsmith.dev.idslogic.net",
    )
    monkeypatch.setattr(oauth_mod, "get_settings", lambda: empty)

    headers = _setup(client)
    resp = client.post(
        "/api/auth/salesforce/connect",
        json={
            "client_id": "OVERRIDE_CID_123",
            "client_secret": "OVERRIDE_SEC_456",
        },
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert "client_id=OVERRIDE_CID_123" in data["authorize_url"]


def test_database_oauth_config_save_and_connect(client, monkeypatch):
    """Saving OAuth Connected App config in database allows connecting when env has empty keys."""
    from app.api import oauth as oauth_mod

    empty = Settings(
        salesforce_client_id="",
        salesforce_client_secret="",
        salesforce_redirect_uri="",
        public_url="https://flowsmith.dev.idslogic.net",
    )
    monkeypatch.setattr(oauth_mod, "get_settings", lambda: empty)

    headers = _setup(client)

    # 1. Check initially unconfigured
    get_res = client.get("/api/credentials/oauth-config/salesforce", headers=headers)
    assert get_res.status_code == 200
    assert get_res.json()["data"]["configured"] is False, get_res.text

    # 2. Save Connected App credentials in database
    save_res = client.post(
        "/api/credentials/oauth-config/salesforce",
        json={
            "client_id": "3MVG9_DB_APP_KEY",
            "client_secret": "DB_APP_SECRET_999",
            "login_url": "https://test.salesforce.com",
        },
        headers=headers,
    )
    assert save_res.status_code == 200, save_res.text
    assert save_res.json()["data"]["configured"] is True

    # 3. Check now configured in database
    get_res2 = client.get("/api/credentials/oauth-config/salesforce", headers=headers)
    assert get_res2.status_code == 200
    assert get_res2.json()["data"]["configured"] is True
    assert "3MVG9_DB_APP_KEY" in get_res2.json()["data"]["client_id"]

    # 4. Connect now succeeds without server env!
    resp = client.post("/api/auth/salesforce/connect", json={}, headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert "client_id=3MVG9_DB_APP_KEY" in data["authorize_url"]
    assert data["authorize_url"].startswith("https://test.salesforce.com/services/oauth2/authorize?")


def test_hubspot_config_rotation_updates_existing_credentials(client):
    """Saving a new tenant app secret must invalidate stale encrypted values.

    A credential created before a secret rotation otherwise keeps the old
    client_secret and every background refresh fails with BAD_CLIENT_SECRET.
    """
    from app.providers.hubspot import HubSpotProviderClient

    headers = _setup(client)
    created = client.post(
        "/api/credentials",
        json={
            "name": "HubSpot rotation regression",
            "type": "hubspot",
            "data": {"refresh_token": "refresh-old", "oauth": True},
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    credential_id = created.json()["data"]["id"]

    saved = client.post(
        "/api/credentials/oauth-config/hubspot",
        json={
            "client_id": "HS_ROTATED_CLIENT",
            "client_secret": "HS_ROTATED_SECRET",
        },
        headers=headers,
    )
    assert saved.status_code == 200, saved.text

    with get_session() as db:
        rec = db.get(Credential, credential_id)
        assert rec is not None
        data = json.loads(decrypt_text(rec.data))
        assert data["client_id"] == "HS_ROTATED_CLIENT"
        assert data["client_secret"] == "HS_ROTATED_SECRET"

        resolved = HubSpotProviderClient()._apply_server_oauth_config({
            "_credential_id": credential_id,
            "oauth": True,
        })
        assert resolved["client_id"] == "HS_ROTATED_CLIENT"
        assert resolved["client_secret"] == "HS_ROTATED_SECRET"


@pytest.mark.asyncio
async def test_reconnect_uses_tenant_oauth_config_after_rotation(client, monkeypatch):
    """Background refresh must use the tenant config, not a stale bundle secret."""
    from app.credentials.auto_reconnect import reconnect_credential_data

    headers = _setup(client)
    saved = client.post(
        "/api/credentials/oauth-config/hubspot",
        json={"client_id": "HS_TENANT_CLIENT", "client_secret": "HS_TENANT_SECRET"},
        headers=headers,
    )
    assert saved.status_code == 200, saved.text

    created = client.post(
        "/api/credentials",
        json={
            "name": "HubSpot stale bundle regression",
            "type": "hubspot",
            "data": {
                "refresh_token": "refresh-tenant",
                "oauth": True,
            },
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    credential_id = created.json()["data"]["id"]

    captured: dict[str, Any] = {}

    async def fake_refresh(self, payload):
        captured.update(payload)
        return {
            **payload,
            "access_token": "new-access",
            "refresh_token": "new-refresh",
            "expires_at": 4_000_000_000,
        }

    monkeypatch.setattr(
        "app.credentials.auto_reconnect.OAuthManager.refresh", fake_refresh
    )

    with get_session() as db:
        rec = db.get(Credential, credential_id)
        data = json.loads(decrypt_text(rec.data))
        updated = await reconnect_credential_data(
            "hubspot", data, credential_id=rec.id, db=db
        )

    assert captured["client_id"] == "HS_TENANT_CLIENT"
    assert captured["client_secret"] == "HS_TENANT_SECRET"
    assert updated["refresh_token"] == "new-refresh"


def test_connect_does_not_use_another_users_oauth_config(client, monkeypatch):
    """A user without a Connected App must not inherit another tenant's app."""
    from app.api import oauth as oauth_mod

    empty = Settings(
        salesforce_client_id="",
        salesforce_client_secret="",
        salesforce_redirect_uri="",
        public_url="https://flowsmith.dev.idslogic.net",
    )
    monkeypatch.setattr(oauth_mod, "get_settings", lambda: empty)

    headers_a = _setup(client)
    save_res = client.post(
        "/api/credentials/oauth-config/salesforce",
        json={
            "client_id": "TENANT_A_CLIENT",
            "client_secret": "TENANT_A_SECRET",
            "login_url": "https://login.salesforce.com",
        },
        headers=headers_a,
    )
    assert save_res.status_code == 200, save_res.text

    headers_b = auth_headers(register(client, email="other-tenant@example.com")["token"])
    resp = client.post("/api/auth/salesforce/connect", json={}, headers=headers_b)
    assert resp.status_code == 422, resp.text
    assert "not configured" in resp.json()["detail"]
    assert "TENANT_A_CLIENT" not in resp.text


def test_database_oauth_config_is_embedded_for_refresh(client, monkeypatch):
    """DB-only app credentials are bound to the encrypted OAuth connection.

    This keeps refresh working after the environment-only deployment path is
    removed: the provider can use the credential's app credentials instead of
    expecting process-wide env vars.
    """
    from app.api import oauth as oauth_mod

    empty = Settings(
        salesforce_client_id="",
        salesforce_client_secret="",
        salesforce_redirect_uri="",
        public_url="http://testserver",
    )
    monkeypatch.setattr(oauth_mod, "get_settings", lambda: empty)

    headers = _setup(client)
    save_res = client.post(
        "/api/credentials/oauth-config/salesforce",
        json={
            "client_id": "DB_ONLY_CID",
            "client_secret": "DB_ONLY_SECRET",
            "login_url": "https://login.salesforce.com",
        },
        headers=headers,
    )
    assert save_res.status_code == 200, save_res.text

    connect = client.post("/api/auth/salesforce/connect", json={}, headers=headers)
    assert connect.status_code == 200, connect.text
    state = connect.json()["data"]["state"]

    patcher, fake = _patch_client([
        _json_response(200, TOKEN_PAYLOAD),
        _json_response(200, {"username": "db-config@example.com"}),
    ])
    try:
        callback = client.get(f"/api/auth/salesforce/callback?code=db-config&state={state}")
    finally:
        patcher.stop()

    assert callback.status_code == 302
    assert "ok=1" in callback.headers["location"]

    # The token exchange uses the DB values and the OAuth credential now
    # carries them encrypted for later refresh.
    assert "client_id=DB_ONLY_CID" in fake.calls[0][2]["data"]
    assert "client_secret=DB_ONLY_SECRET" in fake.calls[0][2]["data"]
    creds = client.get("/api/credentials", headers=headers).json()["data"]
    matching = [c for c in creds if c["type"] == "salesforce"]
    assert len(matching) == 1
    db = get_session()
    try:
        rec = db.get(Credential, matching[0]["id"])
        assert rec is not None
        plain = json.loads(decrypt_text(rec.data))
        assert plain["client_id"] == "DB_ONLY_CID"
        assert plain["client_secret"] == "DB_ONLY_SECRET"
    finally:
        db.close()


def test_update_credential_config_patch(client, monkeypatch):
    """PATCH /api/credentials/{id}/config updates credentials directly in database."""
    headers = _setup(client)
    create_res = client.post(
        "/api/credentials",
        json={
            "name": "My Old SF Account",
            "type": "salesforce",
            "data": {
                "instance_url": "https://login.salesforce.com",
                "refresh_token": "token123",
                "oauth": True,
            },
        },
        headers=headers,
    )
    assert create_res.status_code == 201
    cred_id = create_res.json()["data"]["id"]

    patch_res = client.patch(
        f"/api/credentials/{cred_id}/config",
        json={
            "client_id": "PATCHED_CID",
            "client_secret": "PATCHED_SEC",
            "login_url": "https://patched.my.salesforce.com",
        },
        headers=headers,
    )
    assert patch_res.status_code == 200, patch_res.text
    assert patch_res.json()["data"]["id"] == cred_id

    # Editing a credential in the UI shows metadata only, so the secret field
    # is blank. A blank PATCH must preserve the working secret instead of
    # replacing it with an empty string.
    blank_patch = client.patch(
        f"/api/credentials/{cred_id}/config",
        json={"client_id": "", "client_secret": "", "login_url": ""},
        headers=headers,
    )
    assert blank_patch.status_code == 200, blank_patch.text

    masked_patch = client.patch(
        f"/api/credentials/{cred_id}/config",
        json={"client_secret": "••••••••", "private_token": "••••••••"},
        headers=headers,
    )
    assert masked_patch.status_code == 200, masked_patch.text

    db = get_session()
    try:
        rec = db.get(Credential, cred_id)
        assert rec is not None
        plain = json.loads(decrypt_text(rec.data))
        assert plain["client_id"] == "PATCHED_CID"
        assert plain["client_secret"] == "PATCHED_SEC"
        assert plain["login_url"] == "https://patched.my.salesforce.com"
    finally:
        db.close()


def test_update_credential_config_private_token_disables_oauth(client):
    """Replacing OAuth with a private token must disable the OAuth path.

    Otherwise the stored ``oauth`` flag keeps the connector refreshing an
    unusable refresh_token and the newly saved private token is ignored.
    """
    headers = _setup(client)
    create_res = client.post(
        "/api/credentials",
        json={
            "name": "HubSpot OAuth to replace",
            "type": "hubspot",
            "data": {
                "oauth": True,
                "refresh_token": "rt-old",
                "client_id": "old-client",
                "client_secret": "old-secret",
            },
        },
        headers=headers,
    )
    assert create_res.status_code == 201, create_res.text
    cred_id = create_res.json()["data"]["id"]

    patch_res = client.patch(
        f"/api/credentials/{cred_id}/config",
        json={"private_token": "pat-new-static-token"},
        headers=headers,
    )
    assert patch_res.status_code == 200, patch_res.text

    db = get_session()
    try:
        rec = db.get(Credential, cred_id)
        assert rec is not None
        plain = json.loads(decrypt_text(rec.data))
        assert plain["private_token"] == "pat-new-static-token"
        assert plain["oauth"] is False
        assert "refresh_token" not in plain
    finally:
        db.close()


def test_connect_and_callback_with_custom_client_credentials(client):
    """Connecting with custom client_id/secret preserves them in credential data."""
    headers = _setup(client)
    resp = client.post(
        "/api/auth/salesforce/connect",
        json={
            "client_id": "CUSTOM_APP_KEY",
            "client_secret": "CUSTOM_APP_SECRET",
            "name": "Custom Salesforce Account",
            "allowed_domains": "api.salesforce.com",
            "login_url": "https://login.salesforce.com",
        },
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    connect_data = resp.json()["data"]
    assert "client_id=CUSTOM_APP_KEY" in connect_data["authorize_url"]
    state = connect_data["state"]

    patcher, fake = _patch_client([
        _json_response(200, TOKEN_PAYLOAD),
        _json_response(200, {"username": "custom_user@example.com"}),
    ])
    try:
        cb_resp = client.get(f"/api/auth/salesforce/callback?code=custom_good1&state={state}")
    finally:
        patcher.stop()

    assert cb_resp.status_code == 302
    assert "ok=1" in cb_resp.headers["location"]

    # Verify custom credentials were used in the token exchange
    method, url, kwargs = fake.calls[0]
    assert method == "POST"
    assert "client_id=CUSTOM_APP_KEY" in kwargs["data"]
    assert "client_secret=CUSTOM_APP_SECRET" in kwargs["data"]

    # Verify credential was created with custom name and stored custom client credentials
    creds = client.get("/api/credentials", headers=headers).json()["data"]
    matching = [c for c in creds if c["name"] == "Custom Salesforce Account"]
    assert len(matching) == 1
    cred_id = matching[0]["id"]

    db = get_session()
    try:
        rec = db.get(Credential, cred_id)
        assert rec is not None
        plain = json.loads(decrypt_text(rec.data))
        assert plain["client_id"] == "CUSTOM_APP_KEY"
        assert plain["client_secret"] == "CUSTOM_APP_SECRET"
        assert plain["allowed_domains"] == "api.salesforce.com"
        assert plain["username"] == "custom_user@example.com"
    finally:
        db.close()


# ----------------------------------------------------------------------
# login_url allowlist (CRITICAL regression: client_secret exfil via
# attacker-controlled token endpoint host)
# ----------------------------------------------------------------------


def test_connect_rejects_untrusted_login_url(client):
    headers = _setup(client)
    resp = client.post(
        "/api/auth/salesforce/connect",
        json={"login_url": "https://evil.example.com"},
        headers=headers,
    )
    assert resp.status_code == 400, resp.text
    assert "not an allowed" in resp.json()["detail"]


def test_connect_rejects_non_https_login_url(client):
    headers = _setup(client)
    resp = client.post(
        "/api/auth/salesforce/connect",
        json={"login_url": "http://login.salesforce.com"},
        headers=headers,
    )
    assert resp.status_code == 400, resp.text
    assert "https" in resp.json()["detail"]






def test_callback_end_user_template_creates_private_connection(client, _configure_oauth):
    headers = _setup(client)
    me = client.get("/api/auth/me", headers=headers).json()["data"]
    db = get_session()
    try:
        template = service.create_template_for_user(
            db,
            me["id"],
            "Salesforce end-user template",
            "salesforce",
            {"client_id": "TEMPLATE_CID", "client_secret": "TEMPLATE_SECRET"},
        )
    finally:
        db.close()

    connect = client.post(
        "/api/auth/salesforce/connect",
        json={"credential_id": template["id"], "template_id": template["id"]},
        headers=headers,
    )
    assert connect.status_code == 200, connect.text
    state = connect.json()["data"]["state"]

    patcher, fake = _patch_client([
        _json_response(200, TOKEN_PAYLOAD),
        _json_response(200, {"username": "enduser@example.com"}),
    ])
    try:
        resp = client.get(f"/api/auth/salesforce/callback?code=good-eu&state={state}")
    finally:
        patcher.stop()
    assert resp.status_code == 302
    assert "ok=1" in resp.headers["location"]
    assert "template_id=" in resp.headers["location"]
    assert "client_id=TEMPLATE_CID" in fake.calls[0][2]["data"]

    listed = client.get("/api/credentials", headers=headers).json()["data"]
    meta = next(row for row in listed if row["id"] == template["id"])
    assert meta["is_template"] is True
    assert meta["end_user_connected"] is True
    connections = client.get(
        f"/api/credentials/{template['id']}/end-user-connections", headers=headers
    ).json()["data"]
    assert len(connections) == 1
    assert connections[0]["credential_id"] == meta["end_user_connection_credential_id"]
