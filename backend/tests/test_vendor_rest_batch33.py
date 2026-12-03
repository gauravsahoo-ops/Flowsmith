"""Contract tests for native Firebase catalog-conversion batch 33."""

from __future__ import annotations

import json
import time
from typing import Any
from unittest.mock import AsyncMock, patch

import jwt as pyjwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.connectors import ConnectorError, ConnectorErrorCode
from app.connectors.firebase_native import (
    DEFAULT_TOKEN_URI,
    FIRESTORE_API_BASE,
    FIRESTORE_SCOPE,
    REALTIME_DATABASE_SCOPE,
    FirestoreConnector,
    RealtimeDatabaseConnector,
)
from app.connectors.vendor_rest_batch33 import (
    BATCH33_CATALOG_KEYS,
    UNSUPPORTED_BATCH33_KEYS,
    VENDOR_SPECS,
    build_batch33_connectors,
)


class FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        payload: Any = None,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self._payload = {} if payload is None else payload
        self.text = json.dumps(self._payload)
        self.headers = headers or {}

    def json(self) -> Any:
        return self._payload


_RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_PRIVATE_KEY_PEM = _RSA_KEY.private_bytes(
    encoding=serialization.Encoding.PEM,
    format=serialization.PrivateFormat.PKCS8,
    encryption_algorithm=serialization.NoEncryption(),
).decode("ascii")
_PUBLIC_KEY = _RSA_KEY.public_key()

_PROJECT_ID = "demo-project"
_CLIENT_EMAIL = f"batch33@{_PROJECT_ID}.iam.gserviceaccount.com"

_FIRESTORE_METHODS = {
    "get_document": "GET",
    "list_documents": "GET",
    "create_document": "POST",
    "patch_document": "PATCH",
    "delete_document": "DELETE",
}
_REALTIME_METHODS = {
    "get": "GET",
    "put": "PUT",
    "patch": "PATCH",
    "push": "POST",
    "delete": "DELETE",
}
_FIRESTORE_PARAMS = {
    "get_document": {"path": "users/alice"},
    "list_documents": {"path": "users"},
    "create_document": {"path": "users", "document_id": "alice"},
    "patch_document": {"path": "users/alice", "update_mask": ["name"]},
    "delete_document": {"path": "users/alice"},
}
_REALTIME_PARAMS = {
    "get": {"path": "users/alice"},
    "put": {"path": "users/alice"},
    "patch": {"path": "users/alice"},
    "push": {"path": "users"},
    "delete": {"path": "users/alice"},
}
def _creds(
    *,
    access_token: str | None = "test-access-token",
    expires_in: float = 3600,
    token_uri: str = "",
) -> dict[str, str]:
    credentials = {
        "project_id": _PROJECT_ID,
        "client_email": _CLIENT_EMAIL,
        "private_key": _PRIVATE_KEY_PEM,
        "access_token": "" if access_token is None else access_token,
        "expires_at": (
            str(time.time() + expires_in) if access_token is not None else ""
        ),
    }
    if token_uri:
        credentials["token_uri"] = token_uri
    return credentials


def _connector(key: str):
    for connector, _definition in build_batch33_connectors():
        if connector.spec.key == key:
            return connector
    raise AssertionError(f"Missing connector for {key}")


def _firestore_url(path: str) -> str:
    return (
        f"{FIRESTORE_API_BASE}/projects/{_PROJECT_ID}"
        f"/databases/(default)/documents/{path}"
    )


def _realtime_url(path: str) -> str:
    return f"https://{_PROJECT_ID}-default-rtdb.firebaseio.com/{path}.json"


def _token_response(token: str = "fresh-access-token") -> FakeResponse:
    return FakeResponse(
        payload={"access_token": token, "expires_in": 3600, "token_type": "Bearer"}
    )


def test_batch33_catalog_keys_are_native():
    assert BATCH33_CATALOG_KEYS == frozenset({
        "google_firebase_cloud_firestore",
        "google_firebase_realtime_database",
    })
    assert BATCH33_CATALOG_KEYS == frozenset(VENDOR_SPECS)
    assert UNSUPPORTED_BATCH33_KEYS == {}


@pytest.mark.parametrize("operation_key", sorted(_FIRESTORE_METHODS))
@pytest.mark.asyncio
async def test_firestore_operations_use_fixed_host_and_bearer(operation_key: str):
    connector = FirestoreConnector()
    client = AsyncMock()
    client.request.return_value = FakeResponse(payload={"ok": True})

    with patch(
        "app.connectors.firebase_native.get_safe_http_client", return_value=client
    ):
        result = await connector.op_execute(
            operation_key,
            {
                "params": _FIRESTORE_PARAMS[operation_key],
                "body": {"name": "Ada", "age": 36},
                "endpoint_url": "https://evil.example/steal",
            },
            {"credentials": {connector.spec.key: _creds()}},
        )

    assert result["success"] is True
    assert result["connector"] == connector.spec.key
    assert result["operation"] == operation_key
    assert client.request.await_count == 1

    method, url = client.request.await_args.args
    assert method == _FIRESTORE_METHODS[operation_key]
    assert url == _firestore_url(
        _FIRESTORE_PARAMS[operation_key]["path"]
    )
    assert url.startswith(FIRESTORE_API_BASE)
    assert "evil.example" not in url
    assert "endpoint_url" not in url

    kwargs = client.request.await_args.kwargs
    assert kwargs["headers"]["Authorization"] == "Bearer test-access-token"
    if operation_key in {"get_document", "list_documents", "delete_document"}:
        assert kwargs["json"] is None
    else:
        assert kwargs["headers"]["Content-Type"] == "application/json"
        assert kwargs["json"]["fields"]["name"] == {"stringValue": "Ada"}
        assert kwargs["json"]["fields"]["age"] == {"integerValue": "36"}


@pytest.mark.parametrize("operation_key", sorted(_REALTIME_METHODS))
@pytest.mark.asyncio
async def test_realtime_operations_use_fixed_host_and_bearer(operation_key: str):
    connector = RealtimeDatabaseConnector()
    client = AsyncMock()
    client.request.return_value = FakeResponse(payload={"ok": True})

    with patch(
        "app.connectors.firebase_native.get_safe_http_client", return_value=client
    ):
        result = await connector.op_execute(
            operation_key,
            {
                "params": _REALTIME_PARAMS[operation_key],
                "body": {"name": "Ada"},
                "endpoint_url": "https://evil.example/steal",
            },
            {"credentials": {connector.spec.key: _creds()}},
        )

    assert result["success"] is True
    assert result["connector"] == connector.spec.key
    assert result["operation"] == operation_key

    method, url = client.request.await_args.args
    assert method == _REALTIME_METHODS[operation_key]
    assert url == _realtime_url(_REALTIME_PARAMS[operation_key]["path"])
    assert url.startswith(
        f"https://{_PROJECT_ID}-default-rtdb.firebaseio.com/"
    )
    assert "evil.example" not in url
    assert "endpoint_url" not in url

    kwargs = client.request.await_args.kwargs
    assert kwargs["headers"]["Authorization"] == "Bearer test-access-token"
    if operation_key in {"get", "delete"}:
        assert kwargs["json"] is None
    else:
        assert kwargs["json"] == {"name": "Ada"}


@pytest.mark.parametrize(
    ("connector", "key", "operation_key", "path", "scope"),
    [
        (
            FirestoreConnector(),
            "google_firebase_cloud_firestore",
            "get_document",
            "users/alice",
            FIRESTORE_SCOPE,
        ),
        (
            RealtimeDatabaseConnector(),
            "google_firebase_realtime_database",
            "get",
            "users/alice",
            REALTIME_DATABASE_SCOPE,
        ),
    ],
)
@pytest.mark.asyncio
async def test_service_account_jwt_is_signed_and_exchanged(
    connector, key, operation_key, path, scope
):
    credentials = _creds(access_token=None)
    client = AsyncMock()
    client.request.side_effect = [
        _token_response(),
        FakeResponse(payload={"ok": True}),
    ]

    with patch(
        "app.connectors.firebase_native.get_safe_http_client", return_value=client
    ):
        result = await connector.op_execute(
            operation_key,
            {"params": {"path": path}},
            {"credentials": {key: credentials}},
        )

    assert result["success"] is True

    token_call, api_call = client.request.await_args_list
    assert token_call.args == ("POST", DEFAULT_TOKEN_URI)
    token_kwargs = token_call.kwargs
    assert token_kwargs.get("json") is None
    assert token_kwargs["headers"]["Content-Type"] == (
        "application/x-www-form-urlencoded"
    )
    assert token_kwargs["data"]["grant_type"] == (
        "urn:ietf:params:oauth:grant-type:jwt-bearer"
    )
    assertion = token_kwargs["data"]["assertion"]
    assert isinstance(assertion, str)
    assert pyjwt.get_unverified_header(assertion)["alg"] == "RS256"
    claims = pyjwt.decode(
        assertion,
        _PUBLIC_KEY,
        algorithms=["RS256"],
        audience=DEFAULT_TOKEN_URI,
    )
    assert claims["iss"] == _CLIENT_EMAIL
    assert claims["scope"] == scope
    assert claims["aud"] == DEFAULT_TOKEN_URI
    assert claims["exp"] > claims["iat"]

    api_kwargs = api_call.kwargs
    assert api_kwargs["headers"]["Authorization"] == "Bearer fresh-access-token"


@pytest.mark.asyncio
async def test_access_token_is_cached_in_memory():
    connector = FirestoreConnector()
    credentials = _creds(access_token=None)
    client = AsyncMock()
    client.request.side_effect = [
        _token_response(),
        FakeResponse(payload={"ok": True}),
        FakeResponse(payload={"ok": True}),
    ]

    with patch(
        "app.connectors.firebase_native.get_safe_http_client", return_value=client
    ):
        first = await connector.op_execute(
            "get_document",
            {"params": {"path": "users/alice"}},
            {"credentials": {connector.spec.key: credentials}},
        )
        second = await connector.op_execute(
            "get_document",
            {"params": {"path": "users/alice"}},
            {"credentials": {connector.spec.key: credentials}},
        )

    assert first["success"] is True
    assert second["success"] is True
    assert client.request.await_count == 3
    token_calls = [
        call
        for call in client.request.await_args_list
        if call.args[1] == DEFAULT_TOKEN_URI
    ]
    assert len(token_calls) == 1
    assert client.request.await_args_list[1].kwargs["headers"]["Authorization"] == (
        "Bearer fresh-access-token"
    )
    assert client.request.await_args_list[2].kwargs["headers"]["Authorization"] == (
        "Bearer fresh-access-token"
    )


@pytest.mark.asyncio
async def test_expired_static_access_token_triggers_exchange():
    connector = RealtimeDatabaseConnector()
    credentials = _creds(access_token="stale-token", expires_in=-120)
    client = AsyncMock()
    client.request.side_effect = [
        _token_response(),
        FakeResponse(payload={"ok": True}),
    ]

    with patch(
        "app.connectors.firebase_native.get_safe_http_client", return_value=client
    ):
        result = await connector.op_execute(
            "get",
            {"params": {"path": "users/alice"}},
            {"credentials": {connector.spec.key: credentials}},
        )

    assert result["success"] is True
    assert client.request.await_count == 2
    assert client.request.await_args_list[0].args[1] == DEFAULT_TOKEN_URI
    assert client.request.await_args_list[1].kwargs["headers"]["Authorization"] == (
        "Bearer fresh-access-token"
    )


@pytest.mark.asyncio
async def test_401_refreshes_once_and_retries():
    connector = FirestoreConnector()
    credentials = _creds()
    client = AsyncMock()
    client.request.side_effect = [
        FakeResponse(401, {"error": "unauthenticated"}),
        _token_response(),
        FakeResponse(payload={"ok": True}),
    ]

    with patch(
        "app.connectors.firebase_native.get_safe_http_client", return_value=client
    ):
        result = await connector.op_execute(
            "get_document",
            {"params": {"path": "users/alice"}},
            {"credentials": {connector.spec.key: credentials}},
        )

    assert result["success"] is True
    assert client.request.await_count == 3
    token_calls = [
        call
        for call in client.request.await_args_list
        if call.args[1] == DEFAULT_TOKEN_URI
    ]
    assert len(token_calls) == 1
    assert client.request.await_args_list[2].kwargs["headers"]["Authorization"] == (
        "Bearer fresh-access-token"
    )


@pytest.mark.asyncio
async def test_token_uri_override_is_used_and_audience_matches():
    connector = FirestoreConnector()
    override = "https://oauth2.example.test/token"
    credentials = _creds(access_token=None, token_uri=override)
    client = AsyncMock()
    client.request.side_effect = [
        _token_response(),
        FakeResponse(payload={"ok": True}),
    ]

    with patch(
        "app.connectors.firebase_native.get_safe_http_client", return_value=client
    ):
        result = await connector.op_execute(
            "get_document",
            {"params": {"path": "users/alice"}},
            {"credentials": {connector.spec.key: credentials}},
        )

    assert result["success"] is True
    token_call = client.request.await_args_list[0]
    assert token_call.args[1] == override
    claims = pyjwt.decode(
        token_call.kwargs["data"]["assertion"],
        _PUBLIC_KEY,
        algorithms=["RS256"],
        audience=override,
    )
    assert claims["aud"] == override


@pytest.mark.asyncio
async def test_token_endpoint_rejection_never_fakes_success():
    connector = RealtimeDatabaseConnector()
    credentials = _creds(access_token=None)
    client = AsyncMock()
    client.request.return_value = FakeResponse(401, {"error": "invalid_grant"})

    with patch(
        "app.connectors.firebase_native.get_safe_http_client", return_value=client
    ):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "get",
                {"params": {"path": "users/alice"}},
                {"credentials": {connector.spec.key: credentials}},
            )

    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value
    assert exc_info.value.retryable is False
    assert client.request.await_count == 1


@pytest.mark.parametrize(
    ("connector", "key"),
    [
        (FirestoreConnector(), "google_firebase_cloud_firestore"),
        (RealtimeDatabaseConnector(), "google_firebase_realtime_database"),
    ],
)
@pytest.mark.asyncio
async def test_blank_credentials_fail(connector, key):
    blank = {
        "project_id": "",
        "client_email": "",
        "private_key": "",
        "token_uri": "",
        "access_token": "",
        "expires_at": "",
    }
    client = AsyncMock()

    assert await connector.connect(blank) is False
    with patch(
        "app.connectors.firebase_native.get_safe_http_client", return_value=client
    ):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                next(iter(connector.spec.operations)),
                {"params": {"path": "users"}},
                {"credentials": {key: blank}},
            )
    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value
    assert client.request.await_count == 0


@pytest.mark.parametrize("key", sorted(VENDOR_SPECS))
@pytest.mark.asyncio
async def test_every_operation_requires_a_path(key):
    connector = _connector(key)
    operation_key = next(iter(connector.spec.operations))
    credentials = _creds()
    client = AsyncMock()

    with patch(
        "app.connectors.firebase_native.get_safe_http_client", return_value=client
    ):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                operation_key,
                {"params": {}},
                {"credentials": {key: credentials}},
            )

    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    assert client.request.await_count == 0


@pytest.mark.parametrize(
    "bad_path",
    [
        "https://evil.example/steal",
        "../secret",
        "users/../secret",
        "//evil.example/x",
        "users/a.b",
        "users/a?b=1",
        "users/a#fragment",
    ],
)
@pytest.mark.asyncio
async def test_realtime_paths_reject_urls_and_traversal(bad_path: str):
    connector = RealtimeDatabaseConnector()
    client = AsyncMock()

    with patch(
        "app.connectors.firebase_native.get_safe_http_client", return_value=client
    ):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "get",
                {"params": {"path": bad_path}},
                {"credentials": {connector.spec.key: _creds()}},
            )

    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    assert client.request.await_count == 0


@pytest.mark.parametrize(
    "bad_path",
    ["https://evil.example/steal", "../users", "users/../alice", "/users"],
)
@pytest.mark.asyncio
async def test_firestore_paths_reject_urls_and_traversal(bad_path: str):
    connector = FirestoreConnector()
    client = AsyncMock()

    with patch(
        "app.connectors.firebase_native.get_safe_http_client", return_value=client
    ):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "get_document",
                {"params": {"path": bad_path}},
                {"credentials": {connector.spec.key: _creds()}},
            )

    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    assert client.request.await_count == 0


@pytest.mark.asyncio
async def test_project_id_must_be_a_valid_host_label():
    connector = RealtimeDatabaseConnector()
    credentials = _creds()
    credentials["project_id"] = "evil.example"
    client = AsyncMock()

    with patch(
        "app.connectors.firebase_native.get_safe_http_client", return_value=client
    ):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "get",
                {"params": {"path": "users"}},
                {"credentials": {connector.spec.key: credentials}},
            )

    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value
    assert client.request.await_count == 0


@pytest.mark.asyncio
async def test_firestore_queries_and_default_update_mask():
    connector = FirestoreConnector()
    credentials = _creds()
    client = AsyncMock()
    client.request.side_effect = [
        FakeResponse(payload={"documents": []}),
        FakeResponse(payload={"name": "users/alice"}),
    ]

    with patch(
        "app.connectors.firebase_native.get_safe_http_client", return_value=client
    ):
        await connector.op_execute(
            "list_documents",
            {
                "params": {
                    "path": "users",
                    "page_size": 2,
                    "page_token": "next",
                    "order_by": "__name__",
                    "show_missing": True,
                }
            },
            {"credentials": {connector.spec.key: credentials}},
        )
        await connector.op_execute(
            "patch_document",
            {"params": {"path": "users/alice"}, "body": {"name": "Ada", "age": 36}},
            {"credentials": {connector.spec.key: credentials}},
        )

    list_kwargs = client.request.await_args_list[0].kwargs
    assert list_kwargs["params"] == {
        "pageSize": 2,
        "pageToken": "next",
        "orderBy": "__name__",
        "showMissing": True,
    }
    patch_kwargs = client.request.await_args_list[1].kwargs
    assert patch_kwargs["params"] == {
        "updateMask.fieldPaths": ["name", "age"]
    }
    assert patch_kwargs["json"] == {
        "fields": {
            "name": {"stringValue": "Ada"},
            "age": {"integerValue": "36"},
        }
    }


@pytest.mark.asyncio
async def test_firestore_accepts_an_already_typed_document():
    connector = FirestoreConnector()
    body = {"fields": {"name": {"stringValue": "Ada"}}}
    client = AsyncMock()
    client.request.return_value = FakeResponse(payload={"ok": True})

    with patch(
        "app.connectors.firebase_native.get_safe_http_client", return_value=client
    ):
        await connector.op_execute(
            "create_document",
            {"params": {"path": "users"}, "body": body},
            {"credentials": {connector.spec.key: _creds()}},
        )

    assert client.request.await_args.kwargs["json"] == body


@pytest.mark.asyncio
async def test_realtime_query_aliases_are_encoded_as_firebase_parameters():
    connector = RealtimeDatabaseConnector()
    client = AsyncMock()
    client.request.return_value = FakeResponse(payload={"ok": True})

    with patch(
        "app.connectors.firebase_native.get_safe_http_client", return_value=client
    ):
        await connector.op_execute(
            "get",
            {
                "params": {
                    "path": "users",
                    "shallow": True,
                    "order_by": "$key",
                    "limit_to_first": 5,
                }
            },
            {"credentials": {connector.spec.key: _creds()}},
        )

    assert client.request.await_args.kwargs["params"] == {
        "shallow": True,
        "orderBy": "$key",
        "limitToFirst": 5,
    }


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (400, ConnectorErrorCode.BAD_REQUEST, False),
        (401, ConnectorErrorCode.AUTH_FAILED, False),
        (403, ConnectorErrorCode.FORBIDDEN, False),
        (404, ConnectorErrorCode.NOT_FOUND, False),
        (429, ConnectorErrorCode.RATE_LIMITED, True),
        (500, ConnectorErrorCode.UNAVAILABLE, True),
        (503, ConnectorErrorCode.UNAVAILABLE, True),
    ],
)
@pytest.mark.asyncio
async def test_http_status_maps_to_typed_connector_error(status, code, retryable):
    connector = FirestoreConnector()
    credentials = _creds()
    credentials["client_email"] = ""
    credentials["private_key"] = ""
    client = AsyncMock()
    client.request.return_value = FakeResponse(status, {"error": "failed"})

    with patch(
        "app.connectors.firebase_native.get_safe_http_client", return_value=client
    ):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "get_document",
                {"params": {"path": "users/alice"}},
                {"credentials": {connector.spec.key: credentials}},
            )

    assert exc_info.value.code == code.value
    assert exc_info.value.retryable is retryable


def test_batch33_connectors_are_native_beta_definitions():
    pairs = build_batch33_connectors()
    assert {connector.spec.key for connector, _ in pairs} == set(VENDOR_SPECS)
    assert len(pairs) == 2
    assert sum(len(definition.operations) for _, definition in pairs) == 10

    for connector, definition in pairs:
        key = connector.spec.key
        assert definition.connector_key == key
        assert definition.connector_version == "1.0.0"
        assert definition.lifecycle_status == "beta"
        assert definition.metadata["implementation"] == "native"
        assert definition.metadata["batch"] == "catalog_conversion_33"
        assert definition.metadata["auth"] == "google_service_account_jwt"
        assert definition.metadata["unsupported_operations"]

        assert len(definition.operations) == 5
        for operation in definition.operations.values():
            assert operation.input_schema["required"] == ["path"]
            assert "path" in operation.input_schema["properties"]["params"][
                "required"
            ]

        credential_type = definition.credential_types[key]
        properties = credential_type.validation_schema["properties"]
        for field in (
            "project_id",
            "client_email",
            "private_key",
            "token_uri",
            "access_token",
            "expires_at",
        ):
            assert field in properties
        assert "endpoint_url" not in properties
        assert properties["token_uri"]["default"] == DEFAULT_TOKEN_URI
        assert credential_type.validation_schema["required"] == ["project_id"]
        assert credential_type.secret_fields == ["private_key", "access_token"]
        assert credential_type.encryption_required is True


def test_connector_instances_expose_fixed_hosts():
    firestore = FirestoreConnector()
    realtime = RealtimeDatabaseConnector()
    assert firestore.spec.base_url == FIRESTORE_API_BASE
    assert (
        realtime.spec.base_url
        == "https://{project_id}-default-rtdb.firebaseio.com"
    )
    assert firestore.node_types == ["google_firebase_cloud_firestore"]
    assert realtime.node_types == ["google_firebase_realtime_database"]
