"""Contract tests for native YouTube batch 35."""

from __future__ import annotations

import json
import time
from typing import Any
from urllib.parse import urlparse

import pytest

from app.connectors import (
    ConnectorError,
    ConnectorErrorCode,
    ConnectorLifecycle,
)
from app.connectors.google_native import GOOGLE_TOKEN_URL
from app.connectors.vendor_rest_batch35 import (
    BATCH35_CATALOG_KEYS,
    UNSUPPORTED_BATCH35_KEYS,
    VENDOR_SPECS,
    build_batch35_connectors,
)
from app.connectors.youtube_native import (
    YOUTUBE_API_BASE,
    YOUTUBE_CREDENTIAL_FIELDS,
)


class FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        payload: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self._payload = payload if payload is not None else {"ok": True}
        self.text = json.dumps(self._payload)
        self.headers = headers or {}

    def json(self) -> dict[str, Any]:
        return self._payload


class FakeClient:
    """Minimal SafeHTTPClient double for token and YouTube API calls."""

    def __init__(
        self,
        token_responses: list[Any] | None = None,
        api_responses: list[Any] | None = None,
    ) -> None:
        self.token_responses = list(
            token_responses
            if token_responses is not None
            else [{"access_token": "access-1", "expires_in": 3600}]
        )
        self.api_responses = list(
            api_responses if api_responses is not None else [{"ok": True}]
        )
        self.calls: list[dict[str, Any]] = []
        self._token_index = 0
        self._api_index = 0

    async def request(self, method: str, url: str, **kwargs: Any) -> FakeResponse:
        self.calls.append({"method": method, "url": url, "kwargs": kwargs})
        if url == GOOGLE_TOKEN_URL:
            item = self.token_responses[
                min(self._token_index, len(self.token_responses) - 1)
            ]
            self._token_index += 1
        else:
            item = self.api_responses[
                min(self._api_index, len(self.api_responses) - 1)
            ]
            self._api_index += 1
        return item if isinstance(item, FakeResponse) else FakeResponse(payload=item)

    @property
    def token_calls(self) -> list[dict[str, Any]]:
        return [call for call in self.calls if call["url"] == GOOGLE_TOKEN_URL]

    @property
    def api_calls(self) -> list[dict[str, Any]]:
        return [call for call in self.calls if call["url"] != GOOGLE_TOKEN_URL]


_PARAM_VALUES: dict[str, str] = {
    "q": "flowsmith",
    "id": "dQw4w9WgXcQ",
    "channelId": "UC1234567890",
    "playlistId": "PL1234567890",
    "mine": "true",
}

_OPERATION_CASES = sorted(
    (key, operation_key)
    for key, spec in VENDOR_SPECS.items()
    for operation_key in spec.operations
)

_REQUIRED_CASES = sorted(
    (key, operation_key, operation.requires[0])
    for key, spec in VENDOR_SPECS.items()
    for operation_key, operation in spec.operations.items()
    if operation.requires
)


def _pairs():
    return build_batch35_connectors()


def _connector_for(key: str):
    for connector, _definition in _pairs():
        if connector.spec.key == key:
            return connector
    raise AssertionError(f"Missing connector for {key}")


def _definition_for(key: str):
    for connector, definition in _pairs():
        if connector.spec.key == key:
            return definition
    raise AssertionError(f"Missing definition for {key}")


def _params(operation) -> dict[str, str]:
    params = {name: _PARAM_VALUES[name] for name in operation.requires}
    if operation.key == "list_playlists":
        params["mine"] = "true"
    return params


def _creds() -> dict[str, str]:
    values = {
        "client_id": "test-client-id",
        "client_secret": "test-client-secret",
        "refresh_token": "test-refresh-token",
        "access_token": "",
        "expires_at": "",
    }
    return {field: values[field] for field in YOUTUBE_CREDENTIAL_FIELDS}


def _context(spec, creds: dict[str, Any]) -> dict[str, Any]:
    return {"credentials": {spec.key: creds}}


def _install(monkeypatch, client: FakeClient) -> None:
    monkeypatch.setattr(
        "app.security.safe_http_client.get_safe_http_client", lambda: client
    )


@pytest.mark.parametrize(("key", "operation_key"), _OPERATION_CASES)
@pytest.mark.asyncio
async def test_every_batch35_operation_uses_fixed_youtube_hosts(
    monkeypatch, key, operation_key
):
    spec = VENDOR_SPECS[key]
    connector = _connector_for(key)
    operation = spec.operations[operation_key]
    params = _params(operation)
    credentials = _creds()
    client = FakeClient(
        token_responses=[{"access_token": "access-1", "expires_in": 3600}],
        api_responses=[{"ok": True}],
    )
    _install(monkeypatch, client)

    result = await connector.op_execute(
        operation_key,
        {"params": params, "body": {"name": "test"}},
        _context(spec, credentials),
    )

    assert result["success"] is True
    assert result["connector"] == key
    assert result["operation"] == operation_key

    assert len(client.token_calls) == 1
    token_call = client.token_calls[0]
    assert token_call["method"] == "POST"
    assert token_call["url"] == GOOGLE_TOKEN_URL
    assert token_call["url"] == "https://oauth2.googleapis.com/token"
    assert token_call["kwargs"]["data"] == {
        "grant_type": "refresh_token",
        "refresh_token": "test-refresh-token",
        "client_id": "test-client-id",
        "client_secret": "test-client-secret",
    }
    assert (
        token_call["kwargs"]["headers"]["Content-Type"]
        == "application/x-www-form-urlencoded"
    )

    assert len(client.api_calls) == 1
    api_call = client.api_calls[0]
    expected_url = spec.base_url.rstrip("/") + operation.path
    assert api_call["method"] == operation.method
    assert api_call["url"] == expected_url
    parsed = urlparse(api_call["url"])
    assert parsed.scheme == "https"
    assert parsed.hostname == "www.googleapis.com"
    assert parsed.path.startswith("/youtube/v3/")
    assert "endpoint_url" not in api_call["url"]
    assert "token_url" not in api_call["url"]

    headers = api_call["kwargs"]["headers"]
    assert headers["Authorization"] == "Bearer access-1"
    assert "endpoint_url" not in headers

    if operation.method == "GET":
        assert api_call["kwargs"].get("json") is None
        query = api_call["kwargs"].get("params") or {}
        for name in operation.requires:
            assert query[name] == _PARAM_VALUES[name]
        assert query["part"] == "snippet"
        if operation_key == "list_playlists":
            assert query["mine"] == "true"
        if operation_key == "list_channel_videos":
            assert query["type"] == "video"
            assert query["order"] == "date"
        assert "endpoint_url" not in query
        assert "token_url" not in query
    else:
        assert api_call["kwargs"]["json"] == {"name": "test"}
        assert headers["Content-Type"] == "application/json"


def test_batch35_definition_is_native_beta_and_fixed_host():
    pairs = _pairs()
    assert len(pairs) == len(VENDOR_SPECS) == 1
    assert {connector.spec.key for connector, _definition in pairs} == set(
        BATCH35_CATALOG_KEYS
    )
    assert BATCH35_CATALOG_KEYS == frozenset({"you_tube"})

    connector, definition = pairs[0]
    spec = VENDOR_SPECS[definition.connector_key]
    assert connector.spec.key == definition.connector_key == "you_tube"
    assert definition.display_name == "YouTube"
    assert definition.lifecycle_status == ConnectorLifecycle.BETA.value
    assert definition.connector_version == "1.0.0"
    assert definition.triggers == {}

    assert definition.metadata["implementation"] == "native"
    assert definition.metadata["batch"] == "catalog_conversion_35"
    assert definition.metadata["auth"] == "oauth2_refresh_token"
    assert definition.metadata["token_url"] == GOOGLE_TOKEN_URL
    assert definition.metadata["api_base"] == YOUTUBE_API_BASE
    assert definition.metadata["api"] == "youtube_data_v3"
    assert definition.metadata["read_only"] is True

    assert spec.base_url == "https://www.googleapis.com/youtube/v3"
    assert "{" not in spec.base_url
    assert spec.base_url.startswith("https://")
    assert urlparse(spec.base_url).hostname == "www.googleapis.com"

    assert set(definition.operations) == {
        "search",
        "get_video",
        "list_playlists",
        "list_playlist_items",
        "list_channel_videos",
    }
    assert len(definition.operations) == len(spec.operations) == 5
    for operation_key, operation in definition.operations.items():
        assert operation.connector_key == spec.key
        assert operation.credential_require == spec.key
        assert operation.node_types == [spec.key]
        assert operation.input_schema["required"] == list(
            spec.operations[operation_key].requires
        )
        assert "endpoint_url" not in operation.input_schema["properties"]
        assert "token_url" not in operation.input_schema["properties"]

    credential_type = definition.credential_types[spec.key]
    assert credential_type.encryption_required is True
    assert set(credential_type.secret_fields) == {
        "client_secret",
        "refresh_token",
        "access_token",
    }
    properties = credential_type.validation_schema["properties"]
    assert set(properties) == set(YOUTUBE_CREDENTIAL_FIELDS)
    for field in ("refresh_token", "client_id", "client_secret", "access_token"):
        assert field in properties
    assert "expires_at" in properties
    assert set(credential_type.validation_schema["required"]) == {
        "client_id",
        "client_secret",
        "refresh_token",
    }
    assert "token_url" not in properties
    assert "endpoint_url" not in properties
    assert "private_key" not in properties
    assert "token_uri" not in properties


@pytest.mark.asyncio
async def test_access_token_is_cached_between_operations(monkeypatch):
    spec = VENDOR_SPECS["you_tube"]
    connector = _connector_for("you_tube")
    operation = spec.operations["get_video"]
    params = _params(operation)
    credentials = _creds()
    client = FakeClient(
        token_responses=[{"access_token": "cached-token", "expires_in": 3600}],
        api_responses=[{"ok": True}, {"ok": True}],
    )
    _install(monkeypatch, client)

    first = await connector.op_execute(
        "get_video", {"params": params}, _context(spec, credentials)
    )
    second = await connector.op_execute(
        "get_video", {"params": params}, _context(spec, credentials)
    )

    assert first["success"] is True
    assert second["success"] is True
    assert len(client.token_calls) == 1
    assert len(client.api_calls) == 2
    for call in client.api_calls:
        assert call["kwargs"]["headers"]["Authorization"] == "Bearer cached-token"


@pytest.mark.asyncio
async def test_unexpired_static_access_token_is_not_refreshed(monkeypatch):
    spec = VENDOR_SPECS["you_tube"]
    connector = _connector_for("you_tube")
    credentials = _creds()
    credentials["access_token"] = "static-token"
    credentials["expires_at"] = str(time.time() + 3600)
    client = FakeClient(api_responses=[{"ok": True}])
    _install(monkeypatch, client)

    result = await connector.op_execute(
        "get_video", {"params": _params(spec.operations["get_video"])},
        _context(spec, credentials),
    )

    assert result["success"] is True
    assert client.token_calls == []
    assert client.api_calls[0]["kwargs"]["headers"]["Authorization"] == (
        "Bearer static-token"
    )


@pytest.mark.asyncio
async def test_expired_access_token_is_refreshed(monkeypatch):
    spec = VENDOR_SPECS["you_tube"]
    connector = _connector_for("you_tube")
    credentials = _creds()
    credentials["access_token"] = "stale-token"
    credentials["expires_at"] = str(time.time() - 3600)
    client = FakeClient(
        token_responses=[{"access_token": "fresh-token", "expires_in": 3600}],
        api_responses=[{"ok": True}],
    )
    _install(monkeypatch, client)

    result = await connector.op_execute(
        "search", {"params": _params(spec.operations["search"])},
        _context(spec, credentials),
    )

    assert result["success"] is True
    assert len(client.token_calls) == 1
    assert client.api_calls[0]["kwargs"]["headers"]["Authorization"] == (
        "Bearer fresh-token"
    )


@pytest.mark.asyncio
async def test_401_refreshes_once_and_retries(monkeypatch):
    spec = VENDOR_SPECS["you_tube"]
    connector = _connector_for("you_tube")
    credentials = _creds()
    client = FakeClient(
        token_responses=[
            {"access_token": "access-1", "expires_in": 3600},
            {"access_token": "access-2", "expires_in": 3600},
        ],
        api_responses=[FakeResponse(401, {"error": "expired"}), {"ok": True}],
    )
    _install(monkeypatch, client)

    result = await connector.op_execute(
        "list_playlist_items",
        {"params": _params(spec.operations["list_playlist_items"])},
        _context(spec, credentials),
    )

    assert result["success"] is True
    assert len(client.token_calls) == 2
    assert len(client.api_calls) == 2
    auth_headers = [
        call["kwargs"]["headers"]["Authorization"] for call in client.api_calls
    ]
    assert auth_headers == ["Bearer access-1", "Bearer access-2"]


@pytest.mark.asyncio
async def test_persistent_401_stops_after_one_retry(monkeypatch):
    spec = VENDOR_SPECS["you_tube"]
    connector = _connector_for("you_tube")
    credentials = _creds()
    client = FakeClient(
        token_responses=[
            {"access_token": "access-1", "expires_in": 3600},
            {"access_token": "access-2", "expires_in": 3600},
        ],
        api_responses=[
            FakeResponse(401, {"error": "expired"}),
            FakeResponse(401, {"error": "still expired"}),
        ],
    )
    _install(monkeypatch, client)

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "search", {"params": _params(spec.operations["search"])},
            _context(spec, credentials),
        )

    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value
    assert exc_info.value.retryable is False
    assert len(client.token_calls) == 2
    assert len(client.api_calls) == 2


@pytest.mark.asyncio
async def test_batch35_connector_requires_oauth_credentials(monkeypatch):
    spec = VENDOR_SPECS["you_tube"]
    connector = _connector_for("you_tube")
    operation = spec.operations["get_video"]
    blank = {field: "" for field in YOUTUBE_CREDENTIAL_FIELDS}
    client = FakeClient()
    _install(monkeypatch, client)

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "get_video",
            {"params": _params(operation)},
            _context(spec, blank),
        )

    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value
    assert client.calls == []


@pytest.mark.asyncio
async def test_connect_requires_oauth_material():
    spec = VENDOR_SPECS["you_tube"]
    connector = _connector_for("you_tube")

    assert await connector.connect({}) is False
    assert await connector.connect(_creds()) is True

    blank = {field: "" for field in YOUTUBE_CREDENTIAL_FIELDS}
    assert await connector.connect(blank) is False


@pytest.mark.parametrize(("key", "operation_key", "missing"), _REQUIRED_CASES)
@pytest.mark.asyncio
async def test_batch35_operation_requires_fields(
    monkeypatch, key, operation_key, missing
):
    spec = VENDOR_SPECS[key]
    connector = _connector_for(key)
    operation = spec.operations[operation_key]
    params = _params(operation)
    params.pop(missing)
    client = FakeClient()
    _install(monkeypatch, client)

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            operation_key,
            {"params": params},
            _context(spec, _creds()),
        )

    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    assert client.calls == []


@pytest.mark.asyncio
async def test_list_playlists_requires_a_selector(monkeypatch):
    spec = VENDOR_SPECS["you_tube"]
    connector = _connector_for("you_tube")
    client = FakeClient()
    _install(monkeypatch, client)

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "list_playlists", {"params": {}}, _context(spec, _creds())
        )

    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    assert "channelId, id, mine" in str(exc_info.value)
    assert client.calls == []

    result = await connector.op_execute(
        "list_playlists",
        {"params": {"channelId": "UC1234567890"}},
        _context(spec, _creds()),
    )

    assert result["success"] is True
    assert client.api_calls[0]["kwargs"]["params"]["channelId"] == "UC1234567890"


@pytest.mark.asyncio
async def test_endpoint_url_cannot_override_fixed_host(monkeypatch):
    spec = VENDOR_SPECS["you_tube"]
    connector = _connector_for("you_tube")
    params = _params(spec.operations["get_video"])
    credentials = _creds()

    for nested in (False, True):
        client = FakeClient()
        _install(monkeypatch, client)
        payload: dict[str, Any] = {"params": dict(params)}
        if nested:
            payload["params"]["endpoint_url"] = "https://evil.example"
        else:
            payload["endpoint_url"] = "https://evil.example"

        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "get_video", payload, _context(spec, credentials)
            )

        assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
        assert "endpoint_url" in str(exc_info.value)
        assert client.calls == []


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (400, ConnectorErrorCode.AUTH_FAILED, False),
        (429, ConnectorErrorCode.RATE_LIMITED, True),
        (500, ConnectorErrorCode.UNAVAILABLE, True),
    ],
)
@pytest.mark.asyncio
async def test_token_endpoint_failures_are_typed(
    monkeypatch, status, code, retryable
):
    spec = VENDOR_SPECS["you_tube"]
    connector = _connector_for("you_tube")
    client = FakeClient(
        token_responses=[
            FakeResponse(
                status,
                {"error": "invalid_grant"},
                headers={"Retry-After": "3"} if status == 429 else None,
            )
        ],
        api_responses=[{"ok": True}],
    )
    _install(monkeypatch, client)

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "search",
            {"params": _params(spec.operations["search"])},
            _context(spec, _creds()),
        )

    assert exc_info.value.code == code.value
    assert exc_info.value.retryable is retryable
    if status == 429:
        assert exc_info.value.retry_after == 3.0
    assert client.api_calls == []


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (400, ConnectorErrorCode.BAD_REQUEST, False),
        (403, ConnectorErrorCode.FORBIDDEN, False),
        (404, ConnectorErrorCode.NOT_FOUND, False),
        (429, ConnectorErrorCode.RATE_LIMITED, True),
        (500, ConnectorErrorCode.UNAVAILABLE, True),
    ],
)
@pytest.mark.asyncio
async def test_api_errors_are_typed_and_never_fake_success(
    monkeypatch, status, code, retryable
):
    spec = VENDOR_SPECS["you_tube"]
    connector = _connector_for("you_tube")
    client = FakeClient(
        token_responses=[{"access_token": "access-1", "expires_in": 3600}],
        api_responses=[
            FakeResponse(
                status,
                {"error": "provider failure"},
                headers={"Retry-After": "5"} if status == 429 else None,
            )
        ],
    )
    _install(monkeypatch, client)

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "get_video",
            {"params": _params(spec.operations["get_video"])},
            _context(spec, _creds()),
        )

    assert exc_info.value.code == code.value
    assert exc_info.value.retryable is retryable
    if status == 429:
        assert exc_info.value.retry_after == 5.0


def test_batch35_unsupported_keys_have_concrete_reasons():
    assert BATCH35_CATALOG_KEYS == frozenset(VENDOR_SPECS)
    assert not set(UNSUPPORTED_BATCH35_KEYS) & set(VENDOR_SPECS)
    for key, reason in UNSUPPORTED_BATCH35_KEYS.items():
        assert key
        assert reason.strip()
        assert len(reason) > 30

    assert "you_tube_upload" in UNSUPPORTED_BATCH35_KEYS
    reason = UNSUPPORTED_BATCH35_KEYS["you_tube_upload"]
    assert "resumable" in reason.lower()
    assert "read-only" in reason.lower()

    definition = _definition_for("you_tube")
    assert "upload" not in definition.operations
    assert "upload_video" not in definition.operations
    assert "upload_video" not in VENDOR_SPECS["you_tube"].operations
