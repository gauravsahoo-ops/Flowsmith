"""Regression tests for DB-bound OAuth app credentials on provider refresh."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.providers.base import BaseProviderClient
from app.providers.google_sheets import GoogleSheetsProviderClient
from app.providers.hubspot import HubSpotProviderClient


class FakeHTTPClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        return None

    async def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        self.calls.append((method, url, kwargs))
        return httpx.Response(
            200,
            json={"access_token": "refreshed-token", "expires_in": 3600},
            request=httpx.Request(method, url),
        )


@pytest.mark.asyncio
async def test_hubspot_refresh_prefers_bound_app_credentials(monkeypatch):
    fake = FakeHTTPClient()
    monkeypatch.setattr("app.providers.hubspot.get_safe_http_client", lambda: fake)

    token, _expires_at = await HubSpotProviderClient()._refresh_access_token(
        "refresh-token", "BOUND_CID", "BOUND_SECRET"
    )

    assert token == "refreshed-token"
    body = fake.calls[0][2]["data"]
    assert "client_id=BOUND_CID" in body
    assert "client_secret=BOUND_SECRET" in body


@pytest.mark.asyncio
async def test_base_provider_refresh_prefers_bound_app_credentials(monkeypatch):
    fake = FakeHTTPClient()
    monkeypatch.setattr("app.providers.base.get_safe_http_client", lambda: fake)

    token = await GoogleSheetsProviderClient()._get_access_token({
        "refresh_token": "refresh-token",
        "client_id": "BOUND_CID",
        "client_secret": "BOUND_SECRET",
    })

    assert token == "refreshed-token"
    body = fake.calls[0][2]["data"]
    assert "client_id=BOUND_CID" in body
    assert "client_secret=BOUND_SECRET" in body


@pytest.mark.asyncio
async def test_google_sheets_refresh_resolves_db_bound_app_credentials(monkeypatch):
    """A Google Sheets connection must refresh with its DB Connected App config."""
    from contextlib import contextmanager
    from types import SimpleNamespace

    fake = FakeHTTPClient()
    monkeypatch.setattr("app.providers.base.get_safe_http_client", lambda: fake)

    class _FakeDB:
        def get(self, model, credential_id):
            assert credential_id == "cred-1"
            return SimpleNamespace(user_id=7)

    @contextmanager
    def _fake_session():
        yield _FakeDB()

    class _FakeSpec:
        def server_config(self, settings, *, db=None, user_id=None):
            assert user_id == 7
            return "DB_CID", "DB_SECRET", "http://localhost/cb"

    monkeypatch.setattr(
        "app.providers.google_sheets._get_settings",
        lambda: SimpleNamespace(google_client_id="", google_client_secret=""),
    )
    monkeypatch.setattr("app.db.get_session", _fake_session)
    monkeypatch.setattr("app.oauth_providers.GOOGLE_SHEETS", _FakeSpec())

    token = await GoogleSheetsProviderClient()._get_access_token({
        "refresh_token": "refresh-token",
        "_credential_id": "cred-1",
    })

    assert token == "refreshed-token"
    body = fake.calls[0][2]["data"]
    assert "client_id=DB_CID" in body
    assert "client_secret=DB_SECRET" in body


def test_database_config_prefers_oauth_config_over_connected_credential(monkeypatch):
    """A connected credential can embed app keys without redirect_uri; the
    dedicated *_oauth_config row must win so OAuth uses its redirect URI."""
    import json
    from types import SimpleNamespace

    from app.oauth_providers import GOOGLE_SHEETS
    from app.security.crypto import encrypt_text

    connected = SimpleNamespace(
        id="cred-1",
        type="google_sheets",
        user_id=2904,
        data=encrypt_text(json.dumps({
            "client_id": "CRED_CID",
            "client_secret": "CRED_SECRET",
            "redirect_uri": "",
        })),
    )
    config = SimpleNamespace(
        id="cfg-1",
        type="google_oauth_config",
        user_id=2904,
        data=encrypt_text(json.dumps({
            "client_id": "CFG_CID",
            "client_secret": "CFG_SECRET",
            "redirect_uri": "http://localhost:8000/api/auth/google_sheets/callback",
        })),
    )
    monkeypatch.setattr(
        "app.credentials.access.list_accessible",
        lambda db, user_id, include_oauth_config=False: [connected, config],
    )
    result = GOOGLE_SHEETS.database_config(object(), 2904)
    assert result == (
        "CFG_CID",
        "CFG_SECRET",
        "http://localhost:8000/api/auth/google_sheets/callback",
    )


def test_base_provider_exposes_credential_override():
    """The shared helper must not silently drop explicit app credentials."""
    class _Provider(BaseProviderClient):
        def _client_id_secret(self) -> tuple[str, str]:
            return "ENV_CID", "ENV_SECRET"

        async def _refresh(self, http_client, refresh_token):
            raise NotImplementedError

    provider = _Provider()
    assert provider._resolve_client_id_secret(
        {"client_id": "BOUND_CID", "client_secret": "BOUND_SECRET"}
    ) == ("BOUND_CID", "BOUND_SECRET")
    assert provider._resolve_client_id_secret({}) == ("ENV_CID", "ENV_SECRET")
