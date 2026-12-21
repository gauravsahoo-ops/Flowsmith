"""Unit and API contract tests for the Emma's Diary connector."""

from __future__ import annotations

import pytest

from app.connectors import (
    ConnectorError,
    ConnectorErrorCode,
    get_registry,
    register_builtin_connectors,
)
from app.connectors.emmas_diary_connector import EmmasDiaryConnector
from app.connectors.emmas_diary_definition import (
    EMMAS_DIARY_PRODUCTION_URL,
    EMMAS_DIARY_STAGING_URL,
)


class _FakeResponse:
    def __init__(
        self,
        status_code: int = 201,
        payload: object = None,
        *,
        headers: dict[str, str] | None = None,
        text: str = "",
    ) -> None:
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}
        self.text = text

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class _FakeHTTPClient:
    def __init__(self, response):
        self.response = response
        self.calls: list[tuple[str, str, dict]] = []

    async def request(self, method: str, url: str, **kwargs):
        self.calls.append((method, url, kwargs))
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


@pytest.fixture(autouse=True)
def _connectors():
    register_builtin_connectors()


def _patch_client(monkeypatch, response):
    fake = _FakeHTTPClient(response)
    monkeypatch.setattr(
        "app.security.safe_http_client.get_safe_http_client",
        lambda: fake,
    )
    return fake


def test_emmas_diary_definition_registered_without_credentials():
    registry = get_registry()
    definition = registry.get_definition("emmas_diary")
    assert definition is not None
    assert definition.display_name == "Emma's Diary"
    assert definition.category == "marketing"
    assert definition.lifecycle_status == "beta"
    assert definition.icon == "emmas_diary"
    assert definition.credential_types == {}
    assert list(definition.operations) == ["upsert_product"]

    operation = definition.operations["upsert_product"]
    assert operation.display_name == "Upsert Product"
    assert operation.credential_require is None
    assert operation.idempotency == "idempotent"
    assert operation.retryable is True
    assert operation.node_types == ["emmas_diary"]

    properties = operation.input_schema["properties"]
    assert list(properties) == ["environment", "operation", "url", "api_key", "fields"]
    assert operation.input_schema["required"] == [
        "environment",
        "operation",
        "api_key",
        "fields",
    ]
    assert properties["environment"]["enum"] == ["staging", "production"]
    assert properties["environment"]["default"] == "staging"
    assert properties["operation"]["title"] == "Method"
    assert properties["operation"]["enum"] == ["upsert_product"]
    assert properties["operation"]["options"] == {"upsert_product": "Upsert Product"}
    assert properties["url"]["default"] == EMMAS_DIARY_STAGING_URL
    assert properties["api_key"]["format"] == "password"
    assert properties["fields"]["type"] == "object"

    connector = registry.get("emmas_diary")
    assert isinstance(connector, EmmasDiaryConnector)
    assert connector.node_types == ["emmas_diary"]


def test_emmas_diary_has_no_credential_type_in_credential_catalog():
    from app.credentials.registry import list_types, validate_data

    types = {entry["type"] for entry in list_types()}
    assert "emmas_diary" not in types
    with pytest.raises(ValueError, match="Unknown credential type"):
        validate_data("emmas_diary", {"api_key": "k"})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("environment", "expected_url"),
    [
        ("staging", EMMAS_DIARY_STAGING_URL),
        ("production", EMMAS_DIARY_PRODUCTION_URL),
    ],
)
async def test_emmas_diary_upsert_product_uses_environment_url(
    monkeypatch, environment, expected_url
):
    fake = _patch_client(monkeypatch, _FakeResponse(201, [{"status": "201"}]))
    connector = EmmasDiaryConnector()
    product_fields = {
        "ProductMerchantID": "SKU-1",
        "Title": "Test Product",
        "SalePrice": "12.50",
    }

    result = await connector.op_execute(
        "upsert_product",
        {
            "environment": environment,
            "operation": "upsert_product",
            "url": expected_url,
            "api_key": "test-auth-key",
            "fields": product_fields,
        },
    )

    assert len(fake.calls) == 1
    method, url, kwargs = fake.calls[0]
    assert method == "POST"
    assert url == expected_url
    assert kwargs["headers"]["AuthKey"] == "test-auth-key"
    assert kwargs["headers"]["Accept"] == "application/json"
    assert kwargs["headers"]["Content-Type"] == "application/json; charset=utf-8"
    assert kwargs["json"] == {"products": {"product": [product_fields]}}
    assert kwargs["timeout"] == 60.0
    assert kwargs["max_response_bytes"] == 1_048_576

    assert result["success"] is True
    assert result["connector"] == "emmas_diary"
    assert result["operation"] == "upsert_product"
    assert result["environment"] == environment
    assert result["url"] == expected_url
    assert result["status_code"] == 201
    assert result["data"] == [{"status": "201"}]
    assert result["output"] == {
        "status_code": 201,
        "environment": environment,
        "url": expected_url,
        "data": [{"status": "201"}],
    }


@pytest.mark.asyncio
async def test_emmas_diary_url_autofills_from_environment(monkeypatch):
    fake = _patch_client(monkeypatch, _FakeResponse(201, [{"status": "201"}]))
    result = await EmmasDiaryConnector().op_execute(
        "upsert_product",
        {
            "environment": "production",
            "api_key": "k",
            "fields": {"ProductMerchantID": "SKU-1"},
        },
    )
    assert result["url"] == EMMAS_DIARY_PRODUCTION_URL
    assert fake.calls[0][1] == EMMAS_DIARY_PRODUCTION_URL


@pytest.mark.asyncio
async def test_emmas_diary_accepts_execute_dispatch_and_json_fields(monkeypatch):
    fake = _patch_client(monkeypatch, _FakeResponse(201, [{"status": "201"}]))
    result = await EmmasDiaryConnector().op_execute(
        "execute",
        {
            "environment": "staging",
            "method": "upsert product",
            "api_key": "k",
            "fields": '{"ProductMerchantID": "SKU-2"}',
        },
    )
    assert result["success"] is True
    assert fake.calls[0][2]["json"] == {
        "products": {"product": [{"ProductMerchantID": "SKU-2"}]}
    }


@pytest.mark.asyncio
async def test_emmas_diary_validation_errors(monkeypatch):
    connector = EmmasDiaryConnector()

    with pytest.raises(ConnectorError) as no_key:
        await connector.op_execute(
            "upsert_product",
            {"environment": "staging", "fields": {"ProductMerchantID": "SKU-1"}},
        )
    assert no_key.value.code == ConnectorErrorCode.NOT_CONFIGURED.value

    with pytest.raises(ConnectorError) as no_fields:
        await connector.op_execute(
            "upsert_product",
            {"environment": "staging", "api_key": "k", "fields": {}},
        )
    assert no_fields.value.code == ConnectorErrorCode.BAD_REQUEST.value

    with pytest.raises(ConnectorError) as bad_fields:
        await connector.op_execute(
            "upsert_product",
            {"environment": "staging", "api_key": "k", "fields": "not-json"},
        )
    assert bad_fields.value.code == ConnectorErrorCode.BAD_REQUEST.value

    with pytest.raises(ConnectorError) as bad_env:
        await connector.op_execute(
            "upsert_product",
            {"environment": "qa", "api_key": "k", "fields": {"Title": "x"}},
        )
    assert bad_env.value.code == ConnectorErrorCode.BAD_REQUEST.value

    with pytest.raises(ConnectorError) as bad_url:
        await connector.op_execute(
            "upsert_product",
            {
                "environment": "production",
                "url": EMMAS_DIARY_STAGING_URL,
                "api_key": "k",
                "fields": {"Title": "x"},
            },
        )
    assert bad_url.value.code == ConnectorErrorCode.BAD_REQUEST.value

    with pytest.raises(ConnectorError) as bad_op:
        await connector.op_execute(
            "delete_product",
            {"environment": "staging", "api_key": "k", "fields": {"Title": "x"}},
        )
    assert bad_op.value.code == ConnectorErrorCode.INVALID_OPERATION.value

    with pytest.raises(ConnectorError) as oversized:
        await connector.op_execute(
            "upsert_product",
            {
                "environment": "staging",
                "api_key": "k",
                "fields": {"Title": "x" * 1_000_000},
            },
        )
    assert oversized.value.code == ConnectorErrorCode.BAD_REQUEST.value


@pytest.mark.asyncio
async def test_emmas_diary_http_error_mapping(monkeypatch):
    connector = EmmasDiaryConnector()
    base = {"environment": "staging", "api_key": "secret-key", "fields": {"Title": "x"}}

    _patch_client(monkeypatch, _FakeResponse(401, text="unauthorized"))
    with pytest.raises(ConnectorError) as unauthorized:
        await connector.op_execute("upsert_product", base)
    assert unauthorized.value.code == ConnectorErrorCode.AUTH_FAILED.value
    assert unauthorized.value.retryable is False
    assert "secret-key" not in str(unauthorized.value)

    _patch_client(monkeypatch, _FakeResponse(429, headers={"Retry-After": "30"}, text="slow down"))
    with pytest.raises(ConnectorError) as limited:
        await connector.op_execute("upsert_product", base)
    assert limited.value.code == ConnectorErrorCode.RATE_LIMITED.value
    assert limited.value.retryable is True
    assert limited.value.retry_after == 30.0

    _patch_client(monkeypatch, _FakeResponse(503, text="unavailable"))
    with pytest.raises(ConnectorError) as unavailable:
        await connector.op_execute("upsert_product", base)
    assert unavailable.value.code == ConnectorErrorCode.UNAVAILABLE.value
    assert unavailable.value.retryable is True

    _patch_client(monkeypatch, RuntimeError("network down"))
    with pytest.raises(ConnectorError) as network:
        await connector.op_execute("upsert_product", base)
    assert network.value.code == ConnectorErrorCode.UNAVAILABLE.value
    assert network.value.retryable is True


@pytest.mark.asyncio
async def test_emmas_diary_timeout_is_mapped(monkeypatch):
    import httpx

    _patch_client(monkeypatch, httpx.ReadTimeout("timed out"))
    with pytest.raises(ConnectorError) as exc:
        await EmmasDiaryConnector().op_execute(
            "upsert_product",
            {"environment": "staging", "api_key": "k", "fields": {"Title": "x"}},
        )
    assert exc.value.code == ConnectorErrorCode.TIMEOUT.value
    assert exc.value.retryable is True


@pytest.mark.asyncio
async def test_emmas_diary_test_connection_probe(monkeypatch):
    connector = EmmasDiaryConnector()
    assert (await connector.test_connection({}))["ok"] is False

    fake = _patch_client(monkeypatch, _FakeResponse(422, [{"status": "422"}]))
    ok = await connector.test_connection({"api_key": "valid-key", "environment": "staging"})
    assert ok["ok"] is True
    assert "accepted" in ok["message"].lower()
    assert fake.calls[0][0] == "POST"
    assert fake.calls[0][1] == EMMAS_DIARY_STAGING_URL
    assert fake.calls[0][2]["headers"]["AuthKey"] == "valid-key"
    assert fake.calls[0][2]["json"] == {}

    _patch_client(monkeypatch, _FakeResponse(401, text="invalid"))
    rejected = await connector.test_connection({"api_key": "bad-key"})
    assert rejected["ok"] is False
    assert "rejected" in rejected["message"].lower()


def test_emmas_diary_has_live_certification_evidence():
    from app.integrations.catalog.certification_state_machine import (
        compute_schema_hash,
        get_certification_summary,
    )

    register_builtin_connectors()
    definition = get_registry().get_definition("emmas_diary")
    assert definition is not None

    summary = get_certification_summary()
    row = next(
        item for item in summary["connectors"]
        if item["connector"] == "emmas_diary"
    )

    assert row["certification"] == "PRODUCTION_CERTIFIED"
    assert row["availability"] == "PASSED"
    assert row["schema_hash"] == compute_schema_hash(definition)
    assert row["operations"]["implemented"] == 1
    assert row["operations"]["live_validated"] == 1
    assert row["evidence_timestamp"]
    assert row["expires_at"]
    assert row["is_stale"] is False
    assert row["is_expired"] is False


def test_emmas_diary_appears_in_connector_and_node_catalogs(client):
    from tests.test_api.conftest import auth_headers, register

    headers = auth_headers(register(client)["token"])

    connectors_response = client.get("/api/connectors", headers=headers)
    assert connectors_response.status_code == 200, connectors_response.text
    connectors = {entry["connector_key"]: entry for entry in connectors_response.json()["data"]}
    assert "emmas_diary" in connectors
    connector = connectors["emmas_diary"]
    assert connector["display_name"] == "Emma's Diary"
    assert connector["icon"] == "emmas_diary"
    assert connector["operations"] == ["upsert_product"]
    assert connector["credential_types"] == []

    nodes_response = client.get("/api/nodes", headers=headers)
    assert nodes_response.status_code == 200, nodes_response.text
    nodes = {entry["type"]: entry for entry in nodes_response.json()["data"]}
    assert "emmas_diary" in nodes
    node = nodes["emmas_diary"]
    assert node["display_name"] == "Emma's Diary"
    assert node["is_connector"] is True
    assert node["credential_types"] == []
    props = node["parameters_schema"]["properties"]
    for field in ("operation", "environment", "url", "api_key", "fields"):
        assert field in props

    detail_response = client.get("/api/connectors/emmas_diary", headers=headers)
    assert detail_response.status_code == 200, detail_response.text
    detail = detail_response.json()["data"]
    assert detail["lifecycle_status"] == "beta"
    assert detail["credential_types"] == {}
    operation = detail["operations"]["upsert_product"]
    assert "pushproducts" in operation["description"]
    assert operation["credential_require"] is None

    cred_response = client.get("/api/credentials/types", headers=headers)
    assert cred_response.status_code == 200
    cred_types = {entry["type"] for entry in cred_response.json()["data"]}
    assert "emmas_diary" not in cred_types

    parameters_response = client.get("/api/nodes/emmas_diary/parameters", headers=headers)
    assert parameters_response.status_code == 200, parameters_response.text
    parameters = parameters_response.json()["data"]
    assert parameters["credential_types"] == []
    fields_by_name = {field["name"]: field for field in parameters["fields"]}
    assert fields_by_name["environment"]["type"] == "select"
    assert fields_by_name["url"]["default"] == EMMAS_DIARY_STAGING_URL
    assert fields_by_name["api_key"]["format"] == "password"
    assert fields_by_name["fields"]["type"] == "json"

    trust_response = client.get("/api/connectors/emmas_diary/trust", headers=headers)
    assert trust_response.status_code == 200, trust_response.text
    trust = trust_response.json()["data"]
    assert trust["certification"]["state"] == "PRODUCTION_CERTIFIED"
    assert trust["certification"]["availability"] == "PASSED"
    assert trust["live_evidence"]["status"] == "LIVE_SUCCESS"
    assert trust["live_evidence"]["environment"] == "vendor_sandbox"
    assert trust["probe_supported"] is True
