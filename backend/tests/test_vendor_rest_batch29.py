"""Contract tests for native protocol connectors in catalog batch 29."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app.connectors import ConnectorError, ConnectorErrorCode
from app.connectors.protocol_rest import (
    FileMakerConnector,
    MindeeConnector,
    NextcloudConnector,
    OdooConnector,
    UnleashedConnector,
)
from app.connectors.vendor_rest_batch29 import (
    BATCH29_CATALOG_KEYS,
    UNSUPPORTED_BATCH29_KEYS,
    VENDOR_SPECS,
    build_batch29_connectors,
)


@pytest.fixture(scope="session", autouse=True)
def _pg_harness() -> None:
    """These contract tests mock HTTP and never use the database."""


@pytest.fixture(autouse=True)
def _clean_db() -> None:
    """Override the shared DB cleanup fixture; nothing here touches PostgreSQL."""


_UNSET = object()


class FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        text: str = "",
        *,
        payload: Any = _UNSET,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self.text = text
        self._payload = payload
        self.headers = headers or {}

    def json(self) -> Any:
        if self._payload is not _UNSET:
            return self._payload
        return json.loads(self.text)


_CREDS: dict[str, dict[str, str]] = {
    "mindee": {"api_key": "test-api-key"},
    "file_maker": {"username": "fmuser", "password": "fmpass"},
    "next_cloud": {"username": "alice", "password": "app-password"},
    "odoo": {"api_key": "test-api-key"},
    "unleashed_software": {"api_id": "test-api-id", "api_key": "test-api-key"},
}

_PARAMS: dict[str, dict[str, str]] = {
    "mindee": {},
    "file_maker": {"host": "fms.example.com", "database": "Sales"},
    "next_cloud": {"host": "cloud.example.com"},
    "odoo": {"host": "odoo.example.com", "database": "prod"},
    "unleashed_software": {},
}

_REQUIRED_VALUES: dict[str, Any] = {
    "layout": "Invoices",
    "record_id": "42",
    "path": "Docs",
    "to_path": "Archive",
    "share_id": "12",
    "user_id": "alice",
    "userid": "bob",
    "password": "s3cret",
    "shareType": 0,
    "model": "res.partner",
    "file_base64": "dGVzdA==",
    "file_name": "test.pdf",
}


def _params_for(key: str, operation) -> dict[str, Any]:
    params: dict[str, Any] = dict(_PARAMS[key])
    for name in operation.requires:
        params[name] = _REQUIRED_VALUES[name]
    return params


def _pairs():
    return build_batch29_connectors()


def _connector_for(key: str):
    for connector, _definition in _pairs():
        if connector.spec.key == key:
            return connector
    raise AssertionError(f"Missing connector for {key}")


def _patch_client(client: AsyncMock):
    return patch(
        "app.security.safe_http_client.get_safe_http_client", return_value=client
    )


def _call(client: AsyncMock, index: int = 0):
    call = client.request.await_args_list[index]
    return call.args, call.kwargs


def _assert_fixed_host(url: str, host: str) -> None:
    assert url.startswith(f"https://{host}/")
    assert "endpoint_url" not in url


# ----------------------------------------------------------------------
# Mindee
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("operation", "path"),
    [
        ("parse_invoice", "/v1/products/mindee/invoices/v4/predict"),
        ("parse_receipt", "/v1/products/mindee/expense_receipts/v4/predict"),
    ],
)
@pytest.mark.asyncio
async def test_mindee_uploads_multipart_to_fixed_host(operation, path):
    connector = _connector_for("mindee")
    client = AsyncMock()
    client.request.return_value = FakeResponse(201, payload={"ok": True})
    content = b"%PDF-1.7 test"

    with _patch_client(client):
        result = await connector.op_execute(
            operation,
            {
                "file_base64": base64.b64encode(content).decode(),
                "file_name": "invoice.pdf",
                "mime_type": "application/pdf",
            },
            {"credentials": {"mindee": _CREDS["mindee"]}},
        )

    assert result["success"] is True
    assert result["connector"] == "mindee"
    assert result["operation"] == operation
    args, kwargs = _call(client)
    assert args == ("POST", f"https://api.mindee.net{path}")
    _assert_fixed_host(args[1], "api.mindee.net")
    assert kwargs["headers"]["Authorization"] == "Token test-api-key"
    assert kwargs["headers"]["Accept"] == "application/json"
    assert kwargs["files"] == {
        "document": ("invoice.pdf", content, "application/pdf")
    }
    assert kwargs["json"] is None
    assert kwargs["data"] is None


@pytest.mark.asyncio
async def test_mindee_requires_api_key_and_file():
    connector = _connector_for("mindee")
    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "parse_invoice",
            {"file_base64": "dGVzdA==", "file_name": "invoice.pdf"},
            {"credentials": {"mindee": {"api_key": ""}}},
        )
    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "parse_invoice",
            {"file_base64": "", "file_name": "invoice.pdf"},
            {"credentials": {"mindee": _CREDS["mindee"]}},
        )
    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value


# ----------------------------------------------------------------------
# FileMaker
# ----------------------------------------------------------------------


_FILEMAKER_CASES = [
    (
        "list_records",
        "GET",
        "/layouts/Invoices/records",
        {"layout": "Invoices"},
        None,
        {"_limit": "10"},
    ),
    (
        "get_record",
        "GET",
        "/layouts/Invoices/records/42",
        {"layout": "Invoices", "record_id": "42"},
        None,
        None,
    ),
    (
        "create_record",
        "POST",
        "/layouts/Invoices/records",
        {"layout": "Invoices"},
        {"fieldData": {"Name": "Acme"}},
        None,
    ),
    (
        "update_record",
        "PATCH",
        "/layouts/Invoices/records/42",
        {"layout": "Invoices", "record_id": "42"},
        {"fieldData": {"Name": "Acme Updated"}},
        None,
    ),
    (
        "delete_record",
        "DELETE",
        "/layouts/Invoices/records/42",
        {"layout": "Invoices", "record_id": "42"},
        None,
        None,
    ),
]


@pytest.mark.parametrize(
    ("operation", "method", "path", "extra_params", "body", "query"),
    _FILEMAKER_CASES,
)
@pytest.mark.asyncio
async def test_filemaker_logs_in_uses_bearer_and_logs_out(
    operation, method, path, extra_params, body, query
):
    connector = _connector_for("file_maker")
    client = AsyncMock()
    client.request.side_effect = [
        FakeResponse(200, payload={"response": {"token": "fm-session-token"}}),
        FakeResponse(200, payload={"response": {}}),
        FakeResponse(200, payload={"response": {}}),
    ]
    params = {**_PARAMS["file_maker"], **extra_params}
    payload: dict[str, Any] = {"params": params}
    if body is not None:
        payload["body"] = body
    if query is not None:
        payload["query"] = query

    with _patch_client(client):
        result = await connector.op_execute(
            operation,
            payload,
            {"credentials": {"file_maker": _CREDS["file_maker"]}},
        )

    assert result["success"] is True
    assert len(client.request.await_args_list) == 3

    login_args, login_kwargs = _call(client, 0)
    assert login_args == (
        "POST",
        "https://fms.example.com/fmi/data/v1/databases/Sales/sessions",
    )
    expected_basic = base64.b64encode(b"fmuser:fmpass").decode()
    assert login_kwargs["headers"]["Authorization"] == f"Basic {expected_basic}"
    assert login_kwargs["headers"]["Content-Type"] == "application/json"
    assert login_kwargs["json"] == {}

    op_args, op_kwargs = _call(client, 1)
    assert op_args == (
        method,
        f"https://fms.example.com/fmi/data/v1/databases/Sales{path}",
    )
    _assert_fixed_host(op_args[1], "fms.example.com")
    assert op_kwargs["headers"]["Authorization"] == "Bearer fm-session-token"
    assert op_kwargs["headers"]["Content-Type"] == "application/json"
    assert op_kwargs["json"] == body
    assert op_kwargs["params"] == query

    logout_args, logout_kwargs = _call(client, 2)
    assert logout_args == (
        "DELETE",
        "https://fms.example.com/fmi/data/v1/databases/Sales/sessions/"
        "fm-session-token",
    )
    assert logout_kwargs["headers"]["Authorization"] == "Bearer fm-session-token"


@pytest.mark.asyncio
async def test_filemaker_login_without_token_is_provider_error():
    connector = _connector_for("file_maker")
    client = AsyncMock()
    client.request.return_value = FakeResponse(200, payload={"response": {}})

    with _patch_client(client):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "list_records",
                {"params": {**_PARAMS["file_maker"], "layout": "Invoices"}},
                {"credentials": {"file_maker": _CREDS["file_maker"]}},
            )

    assert exc_info.value.code == ConnectorErrorCode.PROVIDER_ERROR.value


@pytest.mark.asyncio
async def test_filemaker_create_requires_field_data():
    connector = _connector_for("file_maker")
    client = AsyncMock()
    client.request.side_effect = [
        FakeResponse(200, payload={"response": {"token": "fm-session-token"}}),
        FakeResponse(200, payload={"response": {}}),
    ]
    with _patch_client(client):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "create_record",
                {
                    "params": {**_PARAMS["file_maker"], "layout": "Invoices"},
                    "body": {"Name": "missing wrapper"},
                },
                {"credentials": {"file_maker": _CREDS["file_maker"]}},
            )

    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value


# ----------------------------------------------------------------------
# Nextcloud
# ----------------------------------------------------------------------


_PROPFIND_XML = """<?xml version="1.0"?>
<d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">
  <d:response>
    <d:href>/remote.php/dav/files/alice/Docs/</d:href>
    <d:propstat>
      <d:prop>
        <d:resourcetype><d:collection/></d:resourcetype>
        <oc:fileid>7</oc:fileid>
        <oc:permissions>RGDNVCK</oc:permissions>
      </d:prop>
      <d:status>HTTP/1.1 200 OK</d:status>
    </d:propstat>
  </d:response>
</d:multistatus>
"""


@pytest.mark.parametrize(
    ("operation", "method", "path", "extra_params", "status"),
    [
        ("list_folder", "PROPFIND", "/Docs", {}, 207),
        ("get_file_info", "PROPFIND", "/Docs/My%20Report.pdf", {"path": "Docs/My Report.pdf"}, 207),
        ("create_folder", "MKCOL", "/Docs/New%20Folder", {"path": "Docs/New Folder"}, 201),
        ("delete", "DELETE", "/Docs/My%20Report.pdf", {"path": "Docs/My Report.pdf"}, 204),
    ],
)
@pytest.mark.asyncio
async def test_nextcloud_webdav_methods_and_headers(
    operation, method, path, extra_params, status
):
    connector = _connector_for("next_cloud")
    client = AsyncMock()
    client.request.return_value = FakeResponse(
        status, text=_PROPFIND_XML if method == "PROPFIND" else ""
    )
    params = {**_PARAMS["next_cloud"], **extra_params}
    if operation == "list_folder":
        params["path"] = "Docs"

    with _patch_client(client):
        result = await connector.op_execute(
            operation, {"params": params}, {"credentials": {"next_cloud": _CREDS["next_cloud"]}}
        )

    assert result["success"] is True
    args, kwargs = _call(client)
    assert args == (
        method,
        f"https://cloud.example.com/remote.php/dav/files/alice{path}",
    )
    _assert_fixed_host(args[1], "cloud.example.com")
    expected_basic = base64.b64encode(b"alice:app-password").decode()
    assert kwargs["headers"]["Authorization"] == f"Basic {expected_basic}"
    if method == "PROPFIND":
        assert kwargs["headers"]["Content-Type"].startswith("application/xml")
        assert kwargs["headers"]["Depth"] == ("1" if operation == "list_folder" else "0")
        assert isinstance(kwargs["data"], bytes)
    else:
        assert kwargs["data"] is None
    assert kwargs["json"] is None

    if operation == "list_folder":
        assert result["data"]["entries"][0]["file_id"] == "7"
        assert result["data"]["entries"][0]["is_collection"] is True


@pytest.mark.asyncio
async def test_nextcloud_move_and_copy_set_destination_header():
    connector = _connector_for("next_cloud")
    for operation, method in (("move", "MOVE"), ("copy", "COPY")):
        client = AsyncMock()
        client.request.return_value = FakeResponse(201, text="")
        params = {
            **_PARAMS["next_cloud"],
            "path": "Docs/My Report.pdf",
            "to_path": "Archive/My Report.pdf",
        }
        with _patch_client(client):
            result = await connector.op_execute(
                operation,
                {"params": params},
                {"credentials": {"next_cloud": _CREDS["next_cloud"]}},
            )
        assert result["success"] is True
        args, kwargs = _call(client)
        assert args == (
            method,
            "https://cloud.example.com/remote.php/dav/files/alice/"
            "Docs/My%20Report.pdf",
        )
        assert kwargs["headers"]["Destination"] == (
            "https://cloud.example.com/remote.php/dav/files/alice/"
            "Archive/My%20Report.pdf"
        )
        assert kwargs["headers"]["Overwrite"] == "T"
        assert kwargs["data"] is None


_NEXTCLOUD_OCS_CASES = [
    (
        "list_shares",
        "GET",
        "/apps/files_sharing/api/v1/shares",
        {},
        None,
        {"path": "/Docs"},
    ),
    (
        "create_share",
        "POST",
        "/apps/files_sharing/api/v1/shares",
        {},
        {"path": "/Docs", "shareType": 0, "shareWith": "bob"},
        None,
    ),
    (
        "delete_share",
        "DELETE",
        "/apps/files_sharing/api/v1/shares/12",
        {"share_id": "12"},
        None,
        None,
    ),
    ("list_users", "GET", "/cloud/users", {}, None, {"search": "alice"}),
    ("get_user", "GET", "/cloud/users/alice", {"user_id": "alice"}, None, None),
    (
        "create_user",
        "POST",
        "/cloud/users",
        {},
        {"userid": "bob", "password": "s3cret"},
        None,
    ),
    ("delete_user", "DELETE", "/cloud/users/bob", {"user_id": "bob"}, None, None),
]


@pytest.mark.parametrize(
    ("operation", "method", "path", "extra_params", "body", "query"),
    _NEXTCLOUD_OCS_CASES,
)
@pytest.mark.asyncio
async def test_nextcloud_ocs_operations_use_form_bodies_and_ocs_header(
    operation, method, path, extra_params, body, query
):
    connector = _connector_for("next_cloud")
    client = AsyncMock()
    client.request.return_value = FakeResponse(200, payload={"ocs": {"meta": {"statuscode": 200}}})
    payload: dict[str, Any] = {
        "params": {**_PARAMS["next_cloud"], **extra_params}
    }
    if body is not None:
        payload["body"] = body
    if query is not None:
        payload["query"] = query

    with _patch_client(client):
        result = await connector.op_execute(
            operation, payload, {"credentials": {"next_cloud": _CREDS["next_cloud"]}}
        )

    assert result["success"] is True
    args, kwargs = _call(client)
    assert args == (method, f"https://cloud.example.com/ocs/v2.php{path}")
    _assert_fixed_host(args[1], "cloud.example.com")
    assert kwargs["headers"]["OCS-APIRequest"] == "true"
    assert kwargs["headers"]["Accept"] == "application/json"
    assert kwargs["params"]["format"] == "json"
    for key, value in (query or {}).items():
        assert kwargs["params"][key] == value
    if method in {"POST", "PUT", "PATCH"}:
        assert kwargs["headers"]["Content-Type"] == "application/x-www-form-urlencoded"
        assert kwargs["data"] == body
    else:
        assert kwargs["data"] is None
        assert kwargs["json"] is None


@pytest.mark.asyncio
async def test_nextcloud_create_share_requires_share_with_for_user_share():
    connector = _connector_for("next_cloud")
    client = AsyncMock()
    with _patch_client(client):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "create_share",
                {
                    "params": _PARAMS["next_cloud"],
                    "body": {"path": "/Docs", "shareType": 0},
                },
                {"credentials": {"next_cloud": _CREDS["next_cloud"]}},
            )
    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    client.request.assert_not_awaited()


# ----------------------------------------------------------------------
# Odoo
# ----------------------------------------------------------------------


_ODOO_CASES = [
    ("search_read", "search_read", {"domain": [["is_company", "=", True]], "fields": ["name"]}),
    ("read", "read", {"ids": [7], "fields": ["name"]}),
    ("create", "create", {"vals_list": [{"name": "Acme"}]}),
    ("update", "write", {"ids": [7], "vals": {"name": "Acme Updated"}}),
    ("delete", "unlink", {"ids": [7]}),
]


@pytest.mark.parametrize(("operation", "method_path", "body"), _ODOO_CASES)
@pytest.mark.asyncio
async def test_odoo_json2_crud_uses_bearer_and_database_header(
    operation, method_path, body
):
    connector = _connector_for("odoo")
    client = AsyncMock()
    client.request.return_value = FakeResponse(200, payload={"ok": True})

    with _patch_client(client):
        result = await connector.op_execute(
            operation,
            {
                "params": {
                    **_PARAMS["odoo"],
                    "model": "res.partner",
                },
                "body": body,
            },
            {"credentials": {"odoo": _CREDS["odoo"]}},
        )

    assert result["success"] is True
    args, kwargs = _call(client)
    assert args == (
        "POST",
        f"https://odoo.example.com/json/2/res.partner/{method_path}",
    )
    _assert_fixed_host(args[1], "odoo.example.com")
    assert kwargs["headers"]["Authorization"] == "bearer test-api-key"
    assert kwargs["headers"]["X-Odoo-Database"] == "prod"
    assert kwargs["headers"]["Content-Type"] == "application/json"
    assert kwargs["json"] == body


@pytest.mark.asyncio
async def test_odoo_rejects_invalid_model_and_missing_key():
    connector = _connector_for("odoo")
    client = AsyncMock()
    with _patch_client(client):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "read",
                {
                    "params": {**_PARAMS["odoo"], "model": "../../etc"},
                    "body": {"ids": [1]},
                },
                {"credentials": {"odoo": _CREDS["odoo"]}},
            )
    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    client.request.assert_not_awaited()

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "read",
            {
                "params": {**_PARAMS["odoo"], "model": "res.partner"},
                "body": {"ids": [1]},
            },
            {"credentials": {"odoo": {"api_key": ""}}},
        )
    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value


# ----------------------------------------------------------------------
# Unleashed Software
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("operation", "path"),
    [
        ("list_customers", "/Customers"),
        ("list_products", "/Products"),
        ("list_sales_orders", "/SalesOrders"),
    ],
)
@pytest.mark.asyncio
async def test_unleashed_hmac_signature_over_query_string(operation, path):
    connector = _connector_for("unleashed_software")
    client = AsyncMock()
    client.request.return_value = FakeResponse(200, payload={"Items": []})
    query = {"pageSize": 2, "pageNumber": 1}

    with _patch_client(client):
        result = await connector.op_execute(
            operation,
            {"query": query},
            {"credentials": {"unleashed_software": _CREDS["unleashed_software"]}},
        )

    assert result["success"] is True
    args, kwargs = _call(client)
    query_string = "pageSize=2&pageNumber=1"
    assert args == (
        "GET",
        f"https://api.unleashedsoftware.com{path}?{query_string}",
    )
    _assert_fixed_host(args[1], "api.unleashedsoftware.com")
    expected = base64.b64encode(
        hmac.new(
            b"test-api-key", query_string.encode("utf-8"), hashlib.sha256
        ).digest()
    ).decode()
    assert kwargs["headers"]["api-auth-id"] == "test-api-id"
    assert kwargs["headers"]["api-auth-signature"] == expected
    assert kwargs["headers"]["Accept"] == "application/json"
    assert kwargs["headers"]["Content-Type"] == "application/json"
    assert kwargs["params"] is None
    assert kwargs["json"] is None
    assert kwargs["data"] is None


@pytest.mark.asyncio
async def test_unleashed_signs_empty_query_string():
    connector = _connector_for("unleashed_software")
    client = AsyncMock()
    client.request.return_value = FakeResponse(200, payload={"Items": []})

    with _patch_client(client):
        await connector.op_execute(
            "list_products",
            {},
            {"credentials": {"unleashed_software": _CREDS["unleashed_software"]}},
        )

    args, kwargs = _call(client)
    assert args == ("GET", "https://api.unleashedsoftware.com/Products")
    expected = base64.b64encode(
        hmac.new(b"test-api-key", b"", hashlib.sha256).digest()
    ).decode()
    assert kwargs["headers"]["api-auth-signature"] == expected


@pytest.mark.asyncio
async def test_unleashed_requires_api_id_and_key():
    connector = _connector_for("unleashed_software")
    for credentials in (
        {"api_id": "", "api_key": "test-api-key"},
        {"api_id": "test-api-id", "api_key": ""},
    ):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "list_customers",
                {},
                {"credentials": {"unleashed_software": credentials}},
            )
        assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value


# ----------------------------------------------------------------------
# Cross-cutting contract
# ----------------------------------------------------------------------


@pytest.mark.parametrize("key", sorted(VENDOR_SPECS))
@pytest.mark.asyncio
async def test_batch29_rejects_endpoint_url_override(key):
    connector = _connector_for(key)
    operation = next(iter(VENDOR_SPECS[key].operations))
    for payload in (
        {"endpoint_url": "https://attacker.example/collect"},
        {"params": {"endpoint_url": "https://attacker.example/collect"}},
        {"query": {"endpoint_url": "https://attacker.example/collect"}},
        {"body": {"endpoint_url": "https://attacker.example/collect"}},
    ):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                operation,
                payload,
                {"credentials": {key: _CREDS[key]}},
            )
        assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value


@pytest.mark.parametrize("key", sorted(VENDOR_SPECS))
@pytest.mark.asyncio
async def test_batch29_connectors_require_credentials(key):
    connector = _connector_for(key)
    required = VENDOR_SPECS[key].credential_fields
    blank = {field: "" for field in required}
    assert await connector.connect(blank) is False

    operation = next(iter(VENDOR_SPECS[key].operations.values()))
    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            operation.key,
            {"params": _params_for(key, operation)},
            {"credentials": {key: blank}},
        )
    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value


@pytest.mark.asyncio
async def test_batch29_required_fields_are_enforced_without_http():
    checked = 0
    for key, spec in VENDOR_SPECS.items():
        connector = _connector_for(key)
        for operation in spec.operations.values():
            if not operation.requires:
                continue
            params = _params_for(key, operation)
            params.pop(operation.requires[0])
            with pytest.raises(ConnectorError) as exc_info:
                await connector.op_execute(
                    operation.key,
                    {"params": params},
                    {"credentials": {key: _CREDS[key]}},
                )
            assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
            checked += 1
    assert checked >= 10


@pytest.mark.parametrize("key", sorted(VENDOR_SPECS))
@pytest.mark.asyncio
async def test_batch29_maps_rate_limits_with_retry_after(key):
    connector = _connector_for(key)
    operation = next(iter(VENDOR_SPECS[key].operations.values()))
    client = AsyncMock()
    client.request.return_value = FakeResponse(
        429, text='{"error": "slow down"}', headers={"Retry-After": "2"}
    )

    with _patch_client(client):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                operation.key,
                {"params": _params_for(key, operation)},
                {"credentials": {key: _CREDS[key]}},
            )

    assert exc_info.value.code == ConnectorErrorCode.RATE_LIMITED.value
    assert exc_info.value.retryable is True
    assert exc_info.value.retry_after == 2.0


def test_batch29_definitions_are_beta_native_and_explicit():
    pairs = _pairs()
    assert {connector.spec.key for connector, _definition in pairs} == BATCH29_CATALOG_KEYS
    assert BATCH29_CATALOG_KEYS == frozenset(VENDOR_SPECS)
    assert UNSUPPORTED_BATCH29_KEYS == {}
    assert set(UNSUPPORTED_BATCH29_KEYS).isdisjoint(BATCH29_CATALOG_KEYS)

    total_operations = 0
    for connector, definition in pairs:
        assert definition.lifecycle_status == "beta"
        assert definition.metadata["implementation"] == "native"
        assert definition.metadata["batch"] == "catalog_conversion_29"
        assert definition.credential_types[connector.spec.key].encryption_required is True
        assert set(definition.operations) == set(connector.spec.operations)
        total_operations += len(definition.operations)
        for operation in definition.operations.values():
            properties = operation.input_schema["properties"]
            assert "endpoint_url" not in properties
            assert operation.credential_require == connector.spec.key

    assert total_operations == 28


def test_batch29_connector_classes_are_protocol_specific():
    by_key = {connector.spec.key: connector for connector, _definition in _pairs()}
    assert isinstance(by_key["mindee"], MindeeConnector)
    assert isinstance(by_key["file_maker"], FileMakerConnector)
    assert isinstance(by_key["next_cloud"], NextcloudConnector)
    assert isinstance(by_key["odoo"], OdooConnector)
    assert isinstance(by_key["unleashed_software"], UnleashedConnector)
