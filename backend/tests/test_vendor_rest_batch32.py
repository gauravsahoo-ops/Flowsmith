"""Contract tests for native Google OAuth2 batch 32."""

from __future__ import annotations

import json
import re
import time
from typing import Any
from urllib.parse import quote, urlparse

import pytest

from app.connectors import (
    ConnectorError,
    ConnectorErrorCode,
    ConnectorLifecycle,
)
from app.connectors.google_native import GOOGLE_TOKEN_URL
from app.connectors.vendor_rest_batch32 import (
    BATCH32_CATALOG_KEYS,
    UNSUPPORTED_BATCH32_KEYS,
    VENDOR_SPECS,
    build_batch32_connectors,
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
    """Minimal SafeHTTPClient double for token and API calls."""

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
    "customer": "my_customer",
    "user_key": "user@example.com",
    "customer_id": "1234567890",
    "property_id": "123456789",
    "account_id": "1234567890",
    "location_id": "9876543210",
    "space_id": "AAAAAAA",
    "person_id": "12345",
    "personFields": "names,emailAddresses",
    "query": "alice",
    "readMask": "names,emailAddresses",
    "presentation_id": "presentation-123",
    "tasklist_id": "tasklist-123",
    "task_id": "task-123",
    "project": "flowsmith-project",
    "bucket": "flowsmith-bucket",
    "object": "folder/file.txt",
}

_OPERATION_CASES = sorted(
    (key, operation_key)
    for key, spec in VENDOR_SPECS.items()
    for operation_key in spec.operations
)

_REQUIRED_CASES = sorted(
    (key, operation_key)
    for key, spec in VENDOR_SPECS.items()
    for operation_key, operation in spec.operations.items()
    if operation.requires
)

_FIXED_HOSTS = {
    "g_suite_admin": "admin.googleapis.com",
    "google_ads": "googleads.googleapis.com",
    "google_analytics": "analyticsdata.googleapis.com",
    "google_business_profile": "mybusinessbusinessinformation.googleapis.com",
    "google_chat": "chat.googleapis.com",
    "google_contacts": "people.googleapis.com",
    "google_slides": "slides.googleapis.com",
    "google_tasks": "tasks.googleapis.com",
    "google_cloud_storage": "storage.googleapis.com",
}


def _pairs():
    return build_batch32_connectors()


def _connector_for(key: str):
    for connector, _definition in _pairs():
        if connector.spec.key == key:
            return connector
    raise AssertionError(f"Missing connector for {key}")


def _params(spec) -> dict[str, str]:
    required = set()
    for operation in spec.operations.values():
        required.update(operation.requires)
    missing = required - set(_PARAM_VALUES)
    assert not missing, f"Test parameter values missing for: {sorted(missing)}"
    return {name: _PARAM_VALUES[name] for name in required}


def _creds(spec) -> dict[str, str]:
    values = {
        "client_id": "test-client-id",
        "client_secret": "test-client-secret",
        "refresh_token": "test-refresh-token",
        "access_token": "",
        "expires_at": "",
        "developer_token": "test-developer-token",
        "login_customer_id": "1112223333",
    }
    return {field: values.get(field, "") for field in spec.credential_fields}


def _context(spec, creds: dict[str, Any]) -> dict[str, Any]:
    return {"credentials": {spec.key: creds}}


def _install(monkeypatch, client: FakeClient) -> None:
    monkeypatch.setattr(
        "app.security.safe_http_client.get_safe_http_client", lambda: client
    )


def _expected_path(operation, params: dict[str, Any]) -> str:
    values = dict(params)
    for name in operation.encoded_path_params:
        values[name] = quote(str(values[name]), safe="")
    return operation.path.format(**values)


@pytest.mark.parametrize(("key", "operation_key"), _OPERATION_CASES)
@pytest.mark.asyncio
async def test_every_batch32_operation_uses_fixed_google_hosts(
    monkeypatch, key, operation_key
):
    spec = VENDOR_SPECS[key]
    connector = _connector_for(key)
    operation = spec.operations[operation_key]
    params = _params(spec)
    credentials = _creds(spec)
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
    expected_url = spec.base_url.rstrip("/") + _expected_path(operation, params)
    assert api_call["method"] == operation.method
    assert api_call["url"] == expected_url
    parsed = urlparse(api_call["url"])
    assert parsed.scheme == "https"
    assert parsed.hostname == _FIXED_HOSTS[key]
    assert "endpoint_url" not in api_call["url"]
    assert "token_url" not in api_call["url"]

    headers = api_call["kwargs"]["headers"]
    assert headers["Authorization"] == "Bearer access-1"
    if key == "google_ads":
        assert headers["developer-token"] == "test-developer-token"
        assert headers["login-customer-id"] == "1112223333"
    else:
        assert "developer-token" not in headers
        assert "login-customer-id" not in headers

    if operation.method == "GET":
        assert api_call["kwargs"].get("json") is None
        query = api_call["kwargs"].get("params") or {}
        for name in re.findall(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", operation.path):
            assert name not in query
        assert "endpoint_url" not in query
    else:
        assert api_call["kwargs"]["json"] == {"name": "test"}
        assert headers["Content-Type"] == "application/json"


def test_batch32_definitions_are_native_beta_and_fixed_host():
    pairs = _pairs()
    assert len(pairs) == len(VENDOR_SPECS) == 9
    assert {connector.spec.key for connector, _definition in pairs} == set(
        BATCH32_CATALOG_KEYS
    )
    assert sum(len(spec.operations) for spec in VENDOR_SPECS.values()) == 30

    for connector, definition in pairs:
        spec = VENDOR_SPECS[definition.connector_key]
        assert connector.spec.key == definition.connector_key
        assert definition.lifecycle_status == ConnectorLifecycle.BETA.value
        assert definition.metadata["implementation"] == "native"
        assert definition.metadata["batch"] == "catalog_conversion_32"
        assert definition.metadata["auth"] == "oauth2_refresh_token"
        assert definition.metadata["token_url"] == GOOGLE_TOKEN_URL
        assert definition.metadata["api_base"] == spec.base_url
        assert definition.connector_version == "1.0.0"
        assert definition.triggers == {}

        assert "{" not in spec.base_url
        assert spec.base_url.startswith("https://")
        assert urlparse(spec.base_url).hostname == _FIXED_HOSTS[spec.key]

        credential_type = definition.credential_types[spec.key]
        assert credential_type.encryption_required is True
        assert set(credential_type.secret_fields) == set(spec.secret_fields)
        for secret in ("client_secret", "refresh_token", "access_token"):
            assert secret in credential_type.secret_fields
        properties = credential_type.validation_schema["properties"]
        for field in ("client_id", "client_secret", "refresh_token", "access_token"):
            assert field in properties
        assert "expires_at" in properties
        assert "token_url" not in properties
        assert "endpoint_url" not in properties
        assert "private_key" not in properties
        assert "token_uri" not in properties

        assert len(definition.operations) == len(spec.operations)
        for operation_key, operation in definition.operations.items():
            assert operation.connector_key == spec.key
            assert operation.credential_require == spec.key
            assert operation.node_types == [spec.key]
            assert operation.input_schema["required"] == list(
                spec.operations[operation_key].requires
            )
            assert "endpoint_url" not in operation.input_schema["properties"]


@pytest.mark.asyncio
async def test_access_token_is_cached_between_operations(monkeypatch):
    spec = VENDOR_SPECS["google_chat"]
    connector = _connector_for("google_chat")
    params = _params(spec)
    credentials = _creds(spec)
    client = FakeClient(
        token_responses=[{"access_token": "cached-token", "expires_in": 3600}],
        api_responses=[{"ok": True}, {"ok": True}],
    )
    _install(monkeypatch, client)

    first = await connector.op_execute(
        "list_spaces", {"params": params}, _context(spec, credentials)
    )
    second = await connector.op_execute(
        "list_spaces", {"params": params}, _context(spec, credentials)
    )

    assert first["success"] is True
    assert second["success"] is True
    assert len(client.token_calls) == 1
    assert len(client.api_calls) == 2
    for call in client.api_calls:
        assert call["kwargs"]["headers"]["Authorization"] == "Bearer cached-token"


@pytest.mark.asyncio
async def test_unexpired_static_access_token_is_not_refreshed(monkeypatch):
    spec = VENDOR_SPECS["google_tasks"]
    connector = _connector_for("google_tasks")
    credentials = _creds(spec)
    credentials["access_token"] = "static-token"
    credentials["expires_at"] = str(time.time() + 3600)
    client = FakeClient(api_responses=[{"ok": True}])
    _install(monkeypatch, client)

    result = await connector.op_execute(
        "list_tasklists", {"params": _params(spec)}, _context(spec, credentials)
    )

    assert result["success"] is True
    assert client.token_calls == []
    assert client.api_calls[0]["kwargs"]["headers"]["Authorization"] == (
        "Bearer static-token"
    )


@pytest.mark.asyncio
async def test_expired_access_token_is_refreshed(monkeypatch):
    spec = VENDOR_SPECS["google_tasks"]
    connector = _connector_for("google_tasks")
    credentials = _creds(spec)
    credentials["access_token"] = "stale-token"
    credentials["expires_at"] = str(time.time() - 3600)
    client = FakeClient(
        token_responses=[{"access_token": "fresh-token", "expires_in": 3600}],
        api_responses=[{"ok": True}],
    )
    _install(monkeypatch, client)

    result = await connector.op_execute(
        "list_tasklists", {"params": _params(spec)}, _context(spec, credentials)
    )

    assert result["success"] is True
    assert len(client.token_calls) == 1
    assert client.api_calls[0]["kwargs"]["headers"]["Authorization"] == (
        "Bearer fresh-token"
    )


@pytest.mark.asyncio
async def test_401_refreshes_once_and_retries(monkeypatch):
    spec = VENDOR_SPECS["google_tasks"]
    connector = _connector_for("google_tasks")
    credentials = _creds(spec)
    client = FakeClient(
        token_responses=[
            {"access_token": "access-1", "expires_in": 3600},
            {"access_token": "access-2", "expires_in": 3600},
        ],
        api_responses=[FakeResponse(401, {"error": "expired"}), {"ok": True}],
    )
    _install(monkeypatch, client)

    result = await connector.op_execute(
        "list_tasklists", {"params": _params(spec)}, _context(spec, credentials)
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
    spec = VENDOR_SPECS["google_tasks"]
    connector = _connector_for("google_tasks")
    credentials = _creds(spec)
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
            "list_tasklists", {"params": _params(spec)}, _context(spec, credentials)
        )

    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value
    assert exc_info.value.retryable is False
    assert len(client.token_calls) == 2
    assert len(client.api_calls) == 2


@pytest.mark.parametrize("key", sorted(VENDOR_SPECS))
@pytest.mark.asyncio
async def test_batch32_connectors_require_oauth_credentials(monkeypatch, key):
    spec = VENDOR_SPECS[key]
    connector = _connector_for(key)
    operation = next(iter(spec.operations.values()))
    blank = {field: "" for field in spec.credential_fields}
    client = FakeClient()
    _install(monkeypatch, client)

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            operation.key,
            {"params": _params(spec)},
            _context(spec, blank),
        )

    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value
    assert client.calls == []


@pytest.mark.parametrize(("key", "operation_key"), _REQUIRED_CASES)
@pytest.mark.asyncio
async def test_batch32_operation_requires_path_and_query_fields(
    monkeypatch, key, operation_key
):
    spec = VENDOR_SPECS[key]
    connector = _connector_for(key)
    operation = spec.operations[operation_key]
    params = _params(spec)
    params.pop(operation.requires[0])
    client = FakeClient()
    _install(monkeypatch, client)

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            operation_key,
            {"params": params},
            _context(spec, _creds(spec)),
        )

    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    assert client.calls == []


@pytest.mark.parametrize("key", sorted(VENDOR_SPECS))
@pytest.mark.asyncio
async def test_endpoint_url_cannot_override_fixed_host(monkeypatch, key):
    spec = VENDOR_SPECS[key]
    connector = _connector_for(key)
    operation = next(iter(spec.operations.values()))
    params = _params(spec)
    credentials = _creds(spec)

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
                operation.key, payload, _context(spec, credentials)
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
    spec = VENDOR_SPECS["google_chat"]
    connector = _connector_for("google_chat")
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
            "list_spaces",
            {"params": _params(spec)},
            _context(spec, _creds(spec)),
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
    spec = VENDOR_SPECS["google_chat"]
    connector = _connector_for("google_chat")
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
            "get_space",
            {"params": _params(spec)},
            _context(spec, _creds(spec)),
        )

    assert exc_info.value.code == code.value
    assert exc_info.value.retryable is retryable
    if status == 429:
        assert exc_info.value.retry_after == 5.0


@pytest.mark.parametrize("key", sorted(VENDOR_SPECS))
@pytest.mark.asyncio
async def test_connect_requires_oauth_material(key):
    spec = VENDOR_SPECS[key]
    connector = _connector_for(key)

    assert await connector.connect({}) is False
    assert await connector.connect(_creds(spec)) is True

    if key == "google_ads":
        # Developer tokens were sunset on 2026-09-09; OAuth alone is enough.
        missing_developer_token = _creds(spec)
        missing_developer_token["developer_token"] = ""
        assert await connector.connect(missing_developer_token) is True


@pytest.mark.asyncio
async def test_google_ads_oauth_only_uses_v26_and_omits_legacy_developer_token(
    monkeypatch,
):
    spec = VENDOR_SPECS["google_ads"]
    connector = _connector_for("google_ads")
    params = _params(spec)
    credentials = _creds(spec)
    credentials["developer_token"] = ""
    credentials["login_customer_id"] = ""
    client = FakeClient(
        token_responses=[{"access_token": "access-1", "expires_in": 3600}],
        api_responses=[{"resourceNames": ["customers/1234567890"]}],
    )
    _install(monkeypatch, client)

    result = await connector.op_execute(
        "list_accessible_customers",
        {"params": params},
        _context(spec, credentials),
    )

    assert result["success"] is True
    assert spec.base_url == "https://googleads.googleapis.com/v26"
    call = client.api_calls[0]
    assert call["url"] == "https://googleads.googleapis.com/v26/customers:listAccessibleCustomers"
    headers = call["kwargs"]["headers"]
    assert "developer-token" not in headers
    assert "login-customer-id" not in headers


@pytest.mark.asyncio
async def test_google_ads_connection_probe_is_live_and_secret_safe(monkeypatch):
    spec = VENDOR_SPECS["google_ads"]
    connector = _connector_for("google_ads")
    credentials = _creds(spec)
    client = FakeClient(
        token_responses=[{"access_token": "access-1", "expires_in": 3600}],
        api_responses=[{"resourceNames": ["customers/1234567890"]}],
    )
    _install(monkeypatch, client)

    result = await connector.test_connection(credentials)
    assert result["ok"] is True
    assert "1 accessible customer" in result["message"]
    assert client.api_calls[0]["url"].startswith(
        "https://googleads.googleapis.com/v26/customers:listAccessibleCustomers"
    )

    failing_client = FakeClient(
        token_responses=[{"access_token": "access-1", "expires_in": 3600}],
        api_responses=[FakeResponse(403, {"error": {"message": "secret-detail"}})],
    )
    _install(monkeypatch, failing_client)
    failed = await connector.test_connection(credentials)
    assert failed["ok"] is False
    assert "secret-detail" not in failed["message"]


@pytest.mark.asyncio
async def test_google_analytics_connection_probe_lists_ga4_properties(monkeypatch):
    spec = VENDOR_SPECS["google_analytics"]
    connector = _connector_for("google_analytics")
    credentials = _creds(spec)
    client = FakeClient(
        token_responses=[{"access_token": "access-1", "expires_in": 3600}],
        api_responses=[
            {
                "accountSummaries": [
                    {
                        "propertySummaries": [
                            {"property": "properties/123456789"},
                            {"property": "properties/987654321"},
                        ]
                    }
                ]
            }
        ],
    )
    _install(monkeypatch, client)

    result = await connector.test_connection(credentials)
    assert result["ok"] is True
    assert result["message"] == "Connected to Google Analytics (2 properties accessible)."
    call = client.api_calls[0]
    assert call["method"] == "GET"
    assert call["url"] == "https://analyticsadmin.googleapis.com/v1beta/accountSummaries"
    assert call["kwargs"]["headers"]["Authorization"] == "Bearer access-1"

    failing = FakeClient(
        token_responses=[{"access_token": "access-1", "expires_in": 3600}],
        api_responses=[FakeResponse(403, {"error": {"message": "secret-detail"}})],
    )
    _install(monkeypatch, failing)
    failed = await connector.test_connection(credentials)
    assert failed["ok"] is False
    assert failed["message"] == "Google Analytics connection failed (HTTP 403)."


@pytest.mark.asyncio
async def test_google_ads_headers_include_optional_login_customer_id(monkeypatch):
    # The per-operation test already covers the configured case; this pins the
    # optional header's absence so it is not sent as an empty value.
    spec = VENDOR_SPECS["google_ads"]
    connector = _connector_for("google_ads")
    params = _params(spec)
    credentials = _creds(spec)
    credentials.pop("login_customer_id")
    client = FakeClient(
        token_responses=[{"access_token": "access-1", "expires_in": 3600}],
        api_responses=[{"ok": True}],
    )
    _install(monkeypatch, client)

    result = await connector.op_execute(
        "list_accessible_customers",
        {"params": params},
        _context(spec, credentials),
    )

    assert result["success"] is True
    headers = client.api_calls[0]["kwargs"]["headers"]
    assert headers["developer-token"] == "test-developer-token"
    assert "login-customer-id" not in headers


def test_google_ads_is_production_certified_with_fresh_live_evidence():
    from app.connectors import get_registry, register_builtin_connectors
    from app.integrations.catalog.certification_state_machine import (
        compute_schema_hash,
        get_certification_summary,
    )

    register_builtin_connectors()
    summary = get_certification_summary()
    row = next(c for c in summary["connectors"] if c["connector"] == "google_ads")
    assert row["certification"] == "PRODUCTION_CERTIFIED"
    assert row["availability"] == "PASSED"
    assert row["schema_hash"] == compute_schema_hash(get_registry().get_definition("google_ads"))
    assert row["operations"] == {
        "implemented": 3,
        "contract_validated": 3,
        "live_validated": 3,
    }
    assert row["evidence_timestamp"]
    assert row["expires_at"]
    assert row["is_stale"] is False
    assert row["is_expired"] is False


def test_google_analytics_schema_exposes_guided_builder_fields():
    pairs = _pairs()
    definition = next(
        item for _connector, item in pairs if item.connector_key == "google_analytics"
    )
    assert set(definition.operations) == {
        "run_report",
        "run_realtime_report",
        "run_pivot_report",
        "batch_run_reports",
        "check_compatibility",
        "get_metadata",
    }
    report_props = definition.operations["run_report"].input_schema["properties"]
    for name in (
        "property_id",
        "date_range",
        "start_date",
        "end_date",
        "metrics",
        "dimensions",
        "limit",
        "offset",
        "return_all",
        "keep_empty_rows",
        "metric_aggregations",
        "dimension_filter_logic",
        "dimension_filters",
        "metric_filter_logic",
        "metric_filters",
        "order_by",
        "currency_code",
        "return_property_quota",
    ):
        assert name in report_props
        assert report_props[name]["x-mirror-into-params"] is True
    assert report_props["property_id"]["title"] == "GA4 Property"
    realtime_props = definition.operations["run_realtime_report"].input_schema[
        "properties"
    ]
    assert "date_range" not in realtime_props
    assert "keep_empty_rows" not in realtime_props
    assert "metrics" in realtime_props
    metadata_props = definition.operations["get_metadata"].input_schema["properties"]
    assert "date_range" not in metadata_props
    assert "property_id" in metadata_props


@pytest.mark.asyncio
async def test_google_analytics_guided_report_fields_build_official_ga4_body(
    monkeypatch,
):
    spec = VENDOR_SPECS["google_analytics"]
    connector = _connector_for("google_analytics")
    client = FakeClient(
        token_responses=[{"access_token": "access-1", "expires_in": 3600}],
        api_responses=[{"rows": [], "rowCount": 0}],
    )
    _install(monkeypatch, client)

    result = await connector.op_execute(
        "run_report",
        {
            "params": {"property_id": "123456789"},
            "date_range": "last_30_days",
            "metrics": ["activeUsers", "sessions"],
            "dimensions": ["date", "country"],
            "limit": 2,
            "offset": 0,
            "keep_empty_rows": True,
            "metric_aggregations": ["TOTAL", "MINIMUM"],
            "dimension_filter_logic": "or",
            "dimension_filters": [
                {
                    "field": "country",
                    "filter_type": "string",
                    "match_type": "CONTAINS",
                    "value": "United",
                    "case_sensitive": False,
                },
                {
                    "field": "eventName",
                    "filter_type": "in_list",
                    "value": "page_view, session_start",
                    "case_sensitive": True,
                },
                {
                    "field": "date",
                    "filter_type": "numeric",
                    "operation": "GREATER_THAN",
                    "value": "20260101",
                    "value_type": "integer",
                    "negate": True,
                },
            ],
            "metric_filter_logic": "and",
            "metric_filters": [
                {
                    "field": "activeUsers",
                    "filter_type": "numeric",
                    "operation": "GREATER_THAN",
                    "value": "5",
                    "value_type": "integer",
                },
                {
                    "field": "sessions",
                    "filter_type": "between",
                    "from_value": "1",
                    "to_value": "100",
                    "value_type": "double",
                    "negate": True,
                },
            ],
            "order_by": [
                {
                    "field_type": "dimension",
                    "field": "date",
                    "desc": False,
                    "order_type": "ALPHANUMERIC",
                },
                {"field_type": "metric", "field": "activeUsers", "desc": True},
            ],
            "currency_code": "usd",
            "return_property_quota": True,
        },
        _context(spec, _creds(spec)),
    )

    assert result["success"] is True
    call = client.api_calls[0]
    assert call["method"] == "POST"
    assert call["url"] == (
        "https://analyticsdata.googleapis.com/v1beta/properties/123456789:runReport"
    )
    body = call["kwargs"]["json"]
    assert body["dateRanges"] == [{"startDate": "30daysAgo", "endDate": "today"}]
    assert body["metrics"] == [{"name": "activeUsers"}, {"name": "sessions"}]
    assert body["dimensions"] == [{"name": "date"}, {"name": "country"}]
    assert body["limit"] == 2
    assert body["offset"] == 0
    assert body["keepEmptyRows"] is True
    assert body["metricAggregations"] == ["TOTAL", "MINIMUM"]
    assert body["currencyCode"] == "USD"
    assert body["returnPropertyQuota"] is True
    dim_filters = body["dimensionFilter"]["orGroup"]["expressions"]
    assert dim_filters[0] == {
        "filter": {
            "fieldName": "country",
            "stringFilter": {
                "matchType": "CONTAINS",
                "value": "United",
                "caseSensitive": False,
            },
        }
    }
    assert dim_filters[1]["filter"]["inListFilter"] == {
        "values": ["page_view", "session_start"],
        "caseSensitive": True,
    }
    assert dim_filters[2]["notExpression"]["filter"]["numericFilter"] == {
        "operation": "GREATER_THAN",
        "value": {"int64Value": 20260101},
    }
    metric_filters = body["metricFilter"]["andGroup"]["expressions"]
    assert metric_filters[0]["filter"]["numericFilter"] == {
        "operation": "GREATER_THAN",
        "value": {"int64Value": 5},
    }
    assert metric_filters[1]["notExpression"]["filter"]["betweenFilter"] == {
        "fromValue": {"doubleValue": 1.0},
        "toValue": {"doubleValue": 100.0},
    }
    assert body["orderBys"] == [
        {
            "desc": False,
            "dimension": {
                "dimensionName": "date",
                "orderType": "ALPHANUMERIC",
            },
        },
        {"desc": True, "metric": {"metricName": "activeUsers"}},
    ]


@pytest.mark.asyncio
async def test_google_analytics_defaults_and_raw_body_precedence(monkeypatch):
    spec = VENDOR_SPECS["google_analytics"]
    connector = _connector_for("google_analytics")
    credentials = _creds(spec)
    client = FakeClient(
        token_responses=[{"access_token": "access-1", "expires_in": 3600}],
        api_responses=[{"rows": []}, {"rows": []}, {"rows": []}],
    )
    _install(monkeypatch, client)

    await connector.op_execute(
        "run_report",
        {"params": {"property_id": "123456789"}},
        _context(spec, credentials),
    )
    default_body = client.api_calls[0]["kwargs"]["json"]
    assert default_body == {
        "dateRanges": [{"startDate": "7daysAgo", "endDate": "today"}],
        "metrics": [{"name": "activeUsers"}],
        "limit": 10000,
    }

    await connector.op_execute(
        "run_report",
        {
            "params": {"property_id": "123456789"},
            "body": {"name": "test"},
        },
        _context(spec, credentials),
    )
    assert client.api_calls[1]["kwargs"]["json"] == {"name": "test"}

    await connector.op_execute(
        "run_report",
        {
            "params": {"property_id": "123456789"},
            "date_range": "today",
            "metrics": ["activeUsers"],
            "body": {"metrics": [{"name": "sessions"}], "limit": 5},
        },
        _context(spec, credentials),
    )
    overridden = client.api_calls[2]["kwargs"]["json"]
    assert overridden["dateRanges"] == [{"startDate": "today", "endDate": "today"}]
    assert overridden["metrics"] == [{"name": "sessions"}]
    assert overridden["limit"] == 5


@pytest.mark.asyncio
async def test_google_analytics_custom_date_validation(monkeypatch):
    spec = VENDOR_SPECS["google_analytics"]
    connector = _connector_for("google_analytics")
    credentials = _creds(spec)
    client = FakeClient()
    _install(monkeypatch, client)

    for payload in (
        {
            "params": {"property_id": "123456789"},
            "date_range": "custom",
            "start_date": "2026-01-01",
        },
        {
            "params": {"property_id": "123456789"},
            "date_range": "custom",
            "start_date": "2026-02-01",
            "end_date": "2026-01-01",
        },
        {
            "params": {"property_id": "123456789"},
            "start_date": "2026-01-01",
            "end_date": "2026-01-07",
            "metrics": [],
        },
    ):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute("run_report", payload, _context(spec, credentials))
        assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    assert client.calls == []


@pytest.mark.asyncio
async def test_google_analytics_auto_pagination_collects_every_page(monkeypatch):
    spec = VENDOR_SPECS["google_analytics"]
    connector = _connector_for("google_analytics")
    credentials = _creds(spec)
    page_rows = [
        [{"dimensionValues": [{"value": "1"}]}, {"dimensionValues": [{"value": "2"}]}],
        [{"dimensionValues": [{"value": "3"}]}, {"dimensionValues": [{"value": "4"}]}],
        [{"dimensionValues": [{"value": "5"}]}],
    ]
    client = FakeClient(
        token_responses=[{"access_token": "access-1", "expires_in": 3600}],
        api_responses=[
            {"rows": page_rows[0], "rowCount": 5},
            {"rows": page_rows[1], "rowCount": 5},
            {"rows": page_rows[2], "rowCount": 5},
        ],
    )
    _install(monkeypatch, client)

    result = await connector.op_execute(
        "run_report",
        {
            "params": {"property_id": "123456789"},
            "date_range": "last_7_days",
            "metrics": ["activeUsers"],
            "dimensions": ["date"],
            "limit": 2,
            "return_all": True,
        },
        _context(spec, credentials),
    )

    assert result["success"] is True
    assert len(client.api_calls) == 3
    bodies = [call["kwargs"]["json"] for call in client.api_calls]
    assert [body.get("offset") for body in bodies] == [None, 2, 4]
    assert all(body["limit"] == 2 for body in bodies)
    assert all(
        "return_all" not in call["kwargs"]["json"] for call in client.api_calls
    )
    assert len(result["data"]["rows"]) == 5
    assert [row["dimensionValues"][0]["value"] for row in result["data"]["rows"]] == [
        "1",
        "2",
        "3",
        "4",
        "5",
    ]
    assert result["pagination"] == {
        "pages_fetched": 3,
        "rows_returned": 5,
        "row_count": 5,
        "return_all": True,
        "max_pages": 100,
        "truncated": False,
    }
    assert len(client.token_calls) == 1


@pytest.mark.asyncio
async def test_google_analytics_realtime_and_advanced_operations(monkeypatch):
    spec = VENDOR_SPECS["google_analytics"]
    connector = _connector_for("google_analytics")
    credentials = _creds(spec)
    client = FakeClient(
        token_responses=[{"access_token": "access-1", "expires_in": 3600}],
        api_responses=[
            {"rows": [], "rowCount": 0},
            {"pivotHeaders": []},
            {"reports": []},
            {"dimensionCompatibilities": [], "metricCompatibilities": []},
        ],
    )
    _install(monkeypatch, client)

    realtime = await connector.op_execute(
        "run_realtime_report",
        {
            "params": {"property_id": "123456789"},
            "metrics": ["activeUsers"],
            "dimensions": ["city"],
            "limit": 5,
            "return_property_quota": True,
        },
        _context(spec, credentials),
    )
    assert realtime["success"] is True
    realtime_call = client.api_calls[0]
    assert realtime_call["url"].endswith("/properties/123456789:runRealtimeReport")
    realtime_body = realtime_call["kwargs"]["json"]
    assert "dateRanges" not in realtime_body
    assert realtime_body["metrics"] == [{"name": "activeUsers"}]
    assert realtime_body["dimensions"] == [{"name": "city"}]
    assert realtime_body["limit"] == 5
    assert realtime_body["returnPropertyQuota"] is True

    raw_ops = [
        (
            "run_pivot_report",
            "runPivotReport",
            {
                "dateRanges": [{"startDate": "7daysAgo", "endDate": "today"}],
                "metrics": [{"name": "activeUsers"}],
                "dimensions": [{"name": "date"}],
                "pivots": [{"fieldNames": ["date"], "limit": 1}],
            },
        ),
        (
            "batch_run_reports",
            "batchRunReports",
            {
                "requests": [
                    {
                        "dateRanges": [
                            {"startDate": "7daysAgo", "endDate": "today"}
                        ],
                        "metrics": [{"name": "activeUsers"}],
                    }
                ]
            },
        ),
        (
            "check_compatibility",
            "checkCompatibility",
            {
                "dimensions": [{"name": "date"}],
                "metrics": [{"name": "activeUsers"}],
            },
        ),
    ]
    for offset, (operation, suffix, body) in enumerate(raw_ops, start=1):
        result = await connector.op_execute(
            operation,
            {"params": {"property_id": "123456789"}, "body": body},
            _context(spec, credentials),
        )
        assert result["success"] is True
        call = client.api_calls[offset]
        assert call["method"] == "POST"
        assert call["url"] == (
            f"https://analyticsdata.googleapis.com/v1beta/properties/123456789:{suffix}"
        )
        assert call["kwargs"]["json"] == body
        assert "property_id" not in call["kwargs"]["json"]


def test_google_analytics_is_production_certified_with_fresh_live_evidence():
    from app.connectors import get_registry, register_builtin_connectors
    from app.integrations.catalog.certification_state_machine import (
        compute_schema_hash,
        get_certification_summary,
    )

    register_builtin_connectors()
    summary = get_certification_summary()
    row = next(c for c in summary["connectors"] if c["connector"] == "google_analytics")
    assert row["certification"] == "PRODUCTION_CERTIFIED"
    assert row["availability"] == "PASSED"
    assert row["schema_hash"] == compute_schema_hash(
        get_registry().get_definition("google_analytics")
    )
    assert row["operations"] == {
        "implemented": 6,
        "contract_validated": 6,
        "live_validated": 6,
    }
    assert row["evidence_timestamp"]
    assert row["expires_at"]
    assert row["is_stale"] is False
    assert row["is_expired"] is False


def test_unsupported_batch32_keys_have_concrete_reasons():
    assert BATCH32_CATALOG_KEYS == frozenset(VENDOR_SPECS)
    assert not set(UNSUPPORTED_BATCH32_KEYS) & set(VENDOR_SPECS)
    for key, reason in UNSUPPORTED_BATCH32_KEYS.items():
        assert key
        assert reason.strip()
        assert len(reason) > 30
    assert "you_tube" in UNSUPPORTED_BATCH32_KEYS
    assert "google_translate" in UNSUPPORTED_BATCH32_KEYS
