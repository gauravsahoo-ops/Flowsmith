"""Focused contract tests for native Azure catalog conversion batch 31.

Every request is mocked at the SafeHTTPClient boundary; no test reaches the
network. The tests verify the fixed Azure hosts, the real HMAC-SHA256
Authorization headers (recomputed independently from the documented strings),
required x-ms-date/x-ms-version headers, binary handling, typed errors, and
that credentials never select an arbitrary endpoint_url.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qsl, unquote, urlparse

import httpx
import pytest

from app.connectors import ConnectorError, ConnectorErrorCode
from app.connectors.azure_native import (
    AZURE_COSMOS_DB_KEY,
    AZURE_COSMOS_DB_UNSUPPORTED_OPERATIONS,
    AZURE_STORAGE_KEY,
    AZURE_STORAGE_UNSUPPORTED_OPERATIONS,
    AZURE_STORAGE_UNSUPPORTED_PROTOCOLS,
    COSMOS_API_VERSION,
    STORAGE_API_VERSION,
    azure_storage_canonicalized_resource,
    cosmos_authorization,
    cosmos_shared_key_signature,
)
from app.connectors.registry import validate_definition
from app.connectors.vendor_rest_batch31 import (
    BATCH31_CATALOG_KEYS,
    UNSUPPORTED_BATCH31_KEYS,
    build_batch31_connectors,
)

_COSMOS_ACCOUNT = "flowsmithcosmos"
_COSMOS_KEY = base64.b64encode(b"cosmos-shared-master-key").decode("ascii")
_DATABASE = "testdb"
_CONTAINER = "testcoll"

_STORAGE_ACCOUNT = "flowsmithstore"
_STORAGE_KEY = base64.b64encode(b"storage-shared-access-key").decode("ascii")
_BLOB_CONTAINER = "test-container"


def _cosmos_creds(**overrides: Any) -> dict[str, Any]:
    creds: dict[str, Any] = {
        "account": _COSMOS_ACCOUNT,
        "master_key": _COSMOS_KEY,
        "database": _DATABASE,
        "container": _CONTAINER,
    }
    creds.update(overrides)
    return creds


def _storage_creds(**overrides: Any) -> dict[str, Any]:
    creds: dict[str, Any] = {
        "account": _STORAGE_ACCOUNT,
        "access_key": _STORAGE_KEY,
    }
    creds.update(overrides)
    return creds


def _response(
    status_code: int = 200,
    content: bytes = b"",
    headers: dict[str, str] | None = None,
    url: str = "https://azure.invalid/",
) -> httpx.Response:
    return httpx.Response(
        status_code=status_code,
        content=content,
        headers=headers or {},
        request=httpx.Request("GET", url),
    )


def _json_response(
    payload: Any,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    merged = {"Content-Type": "application/json"}
    merged.update(headers or {})
    return _response(
        status_code,
        json.dumps(payload).encode("utf-8"),
        merged,
    )


def _mock_client(response: httpx.Response) -> AsyncMock:
    client = AsyncMock()
    client.request.return_value = response
    return client


def _cosmos_signature(method: str, resource_type: str, link: str, date: str) -> str:
    """Independent implementation of the documented Cosmos master-key signer."""
    string_to_sign = (
        f"{method.lower()}\n{resource_type.lower()}\n{link}\n{date.lower()}\n\n"
    )
    digest = hmac.new(
        base64.b64decode(_COSMOS_KEY),
        string_to_sign.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return base64.b64encode(digest).decode("ascii")


def _storage_signature(
    method: str,
    url: str,
    headers: dict[str, str],
    account: str = _STORAGE_ACCOUNT,
) -> str:
    """Independent implementation of the documented Blob Shared Key signer."""

    def header(name: str) -> str:
        for key, value in headers.items():
            if key.lower() == name.lower():
                return str(value)
        return ""

    content_length = header("Content-Length")
    if content_length == "0":
        content_length = ""
    fields = [
        method.upper(),
        header("Content-Encoding"),
        header("Content-Language"),
        content_length,
        header("Content-MD5"),
        header("Content-Type"),
        header("Date"),
        header("If-Modified-Since"),
        header("If-Match"),
        header("If-None-Match"),
        header("If-Unmodified-Since"),
        header("Range"),
    ]
    canonical_headers = ""
    for name, value in sorted(
        (key.lower(), " ".join(str(item).strip().split()))
        for key, item in headers.items()
        if key.lower().startswith("x-ms-")
    ):
        canonical_headers += f"{name}:{value}\n"
    parsed = urlparse(url)
    resource = f"/{account}{parsed.path or '/'}"
    grouped: dict[str, list[str]] = {}
    for name, value in parse_qsl(parsed.query, keep_blank_values=True):
        grouped.setdefault(name.lower(), []).append(value)
    for name in sorted(grouped):
        resource += f"\n{name}:{','.join(grouped[name])}"
    string_to_sign = "\n".join(fields) + "\n" + canonical_headers + resource
    digest = hmac.new(
        base64.b64decode(_STORAGE_KEY),
        string_to_sign.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return base64.b64encode(digest).decode("ascii")


def _assert_cosmos_auth(headers: dict[str, str], method: str, link: str) -> None:
    assert headers["x-ms-version"] == COSMOS_API_VERSION
    assert headers["x-ms-date"].endswith(" GMT")
    expected = _cosmos_signature(method, "docs", link, headers["x-ms-date"])
    encoded = headers["Authorization"]
    # The Cosmos REST API requires the authorization string to be URL-encoded.
    assert encoded.startswith("type%3Dmaster%26ver%3D1.0%26sig%3D")
    assert unquote(encoded) == f"type=master&ver=1.0&sig={expected}"


def _assert_storage_auth(headers: dict[str, str], method: str, url: str) -> None:
    assert headers["x-ms-version"] == STORAGE_API_VERSION
    assert headers["x-ms-date"].endswith(" GMT")
    expected = _storage_signature(method, url, headers)
    assert headers["Authorization"] == (
        f"SharedKey {_STORAGE_ACCOUNT}:{expected}"
    )


# ---------------------------------------------------------------------------
# Definitions and builder
# ---------------------------------------------------------------------------


def test_batch31_builds_native_cosmos_and_storage_with_expected_operations():
    pairs = build_batch31_connectors()
    assert [connector.connector_id for connector, _definition in pairs] == [
        AZURE_COSMOS_DB_KEY,
        AZURE_STORAGE_KEY,
    ]

    definitions = {definition.connector_key: definition for _connector, definition in pairs}
    for definition in definitions.values():
        validate_definition(definition)
        assert definition.connector_version == "1.0.0"
        assert definition.lifecycle_status == "beta"
        assert definition.metadata["implementation"] == "native"
        assert definition.metadata["batch"] == "catalog_conversion_31"
        for operation in definition.operations.values():
            assert operation.credential_require == definition.connector_key
            assert operation.node_types == [definition.connector_key]

    assert set(definitions[AZURE_COSMOS_DB_KEY].operations) == {
        "create",
        "read",
        "update",
        "delete",
        "query",
    }
    assert len(definitions[AZURE_COSMOS_DB_KEY].operations) == 5
    assert set(definitions[AZURE_STORAGE_KEY].operations) == {
        "create_container",
        "list_containers",
        "upload_blob",
        "download_blob",
        "delete_blob",
        "list_blobs",
    }
    assert len(definitions[AZURE_STORAGE_KEY].operations) == 6


def test_batch31_keys_are_fully_converted_and_units_are_documented():
    assert BATCH31_CATALOG_KEYS == {AZURE_COSMOS_DB_KEY, AZURE_STORAGE_KEY}
    assert UNSUPPORTED_BATCH31_KEYS == {}
    assert set(AZURE_COSMOS_DB_UNSUPPORTED_OPERATIONS) >= {
        "stored_procedure",
        "trigger",
        "user_defined_function",
        "batch",
    }
    assert set(AZURE_STORAGE_UNSUPPORTED_OPERATIONS) >= {
        "stage_block",
        "commit_block_list",
        "append_block",
        "put_page",
        "copy_blob_from_url",
    }
    assert set(AZURE_STORAGE_UNSUPPORTED_PROTOCOLS) == {
        "queue",
        "table",
        "file",
        "data_lake_gen2",
    }
    assert all(reason.strip() for reason in AZURE_STORAGE_UNSUPPORTED_OPERATIONS.values())
    assert all(reason.strip() for reason in AZURE_STORAGE_UNSUPPORTED_PROTOCOLS.values())


def test_cosmos_credentials_are_fixed_and_do_not_expose_endpoint_url():
    definition = build_batch31_connectors()[0][1]
    credential = definition.credential_types[AZURE_COSMOS_DB_KEY]
    schema = credential.validation_schema
    assert schema["required"] == ["account", "master_key", "database", "container"]
    assert set(schema["properties"]) == {
        "account",
        "master_key",
        "database",
        "container",
    }
    assert "endpoint_url" not in schema["properties"]
    assert credential.secret_fields == ["master_key"]
    assert credential.encryption_required is True


def test_storage_credentials_use_closed_endpoint_suffix_set():
    definition = build_batch31_connectors()[1][1]
    credential = definition.credential_types[AZURE_STORAGE_KEY]
    schema = credential.validation_schema
    assert schema["required"] == ["account", "access_key"]
    assert set(schema["properties"]) == {
        "account",
        "access_key",
        "endpoint_suffix",
    }
    assert "endpoint_url" not in schema["properties"]
    assert schema["properties"]["endpoint_suffix"]["enum"] == [
        "core.chinacloudapi.cn",
        "core.cloudapi.de",
        "core.usgovcloudapi.net",
        "core.windows.net",
    ]
    assert credential.secret_fields == ["access_key"]
    assert definition.metadata["allowed_endpoint_suffixes"] == schema["properties"][
        "endpoint_suffix"
    ]["enum"]


# ---------------------------------------------------------------------------
# Cosmos DB operations
# ---------------------------------------------------------------------------


def test_cosmos_signature_matches_microsoft_documented_vector():
    """Known-answer test from the Cosmos DB access-control documentation."""
    key = (
        "dsZQi3KtZmCv1ljt3VNWNm7sQUF1y5rJfC6kv5JiwvW0EndXdDku/dkKBp8/ufDToSxLzR4y"
        "+O/0H/t4bQtVNw=="
    )
    signature = cosmos_shared_key_signature(
        "GET",
        "dbs",
        "dbs/ToDoList",
        "Thu, 27 Apr 2017 00:51:12 GMT",
        key,
    )
    assert signature == "c09PEVJrgp2uQRkr934kFbTqhByc7TVr3OHyqlu+c+c="
    assert unquote(
        cosmos_authorization(
            "GET",
            "dbs",
            "dbs/ToDoList",
            "Thu, 27 Apr 2017 00:51:12 GMT",
            key,
        )
    ) == f"type=master&ver=1.0&sig={signature}"


@pytest.mark.asyncio
async def test_cosmos_read_signs_fixed_host_and_document_link():
    connector = build_batch31_connectors()[0][0]
    client = _mock_client(_json_response({"id": "doc-1", "name": "alice"}))
    credentials = {
        "credentials": {
            AZURE_COSMOS_DB_KEY: _cosmos_creds(
                endpoint_url="https://attacker.invalid/api"
            )
        }
    }

    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        result = await connector.op_execute(
            "read", {"document_id": "doc-1"}, credentials
        )

    method, url = client.request.await_args.args
    assert method == "GET"
    assert url == (
        "https://flowsmithcosmos.documents.azure.com/"
        "dbs/testdb/colls/testcoll/docs/doc-1"
    )
    assert "attacker" not in url
    headers = client.request.await_args.kwargs["headers"]
    _assert_cosmos_auth(
        headers, "GET", "dbs/testdb/colls/testcoll/docs/doc-1"
    )
    assert client.request.await_args.kwargs["data"] is None
    assert result["success"] is True
    assert result["connector"] == AZURE_COSMOS_DB_KEY
    assert result["data"]["id"] == "doc-1"
    assert result["status_code"] == 200


@pytest.mark.asyncio
async def test_cosmos_path_encodes_names_but_signs_decoded_resource_link():
    connector = build_batch31_connectors()[0][0]
    client = _mock_client(_json_response({"id": "doc 1"}))
    credentials = {
        "credentials": {
            AZURE_COSMOS_DB_KEY: _cosmos_creds(
                database="my db",
                container="my coll",
            )
        }
    }

    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        await connector.op_execute(
            "read", {"document_id": "doc 1"}, credentials
        )

    _method, url = client.request.await_args.args
    assert url == (
        "https://flowsmithcosmos.documents.azure.com/"
        "dbs/my%20db/colls/my%20coll/docs/doc%201"
    )
    _assert_cosmos_auth(
        client.request.await_args.kwargs["headers"],
        "GET",
        "dbs/my db/colls/my coll/docs/doc 1",
    )


@pytest.mark.asyncio
async def test_cosmos_create_update_delete_use_real_verbs_and_bodies():
    connector = build_batch31_connectors()[0][0]
    credentials = {"credentials": {AZURE_COSMOS_DB_KEY: _cosmos_creds()}}

    create_client = _mock_client(_json_response({"id": "doc-2"}, status_code=201))
    with patch(
        "app.security.safe_http_client.get_safe_http_client",
        return_value=create_client,
    ):
        created = await connector.op_execute(
            "create",
            {"document": {"id": "doc-2", "name": "created"}},
            credentials,
        )
    method, url = create_client.request.await_args.args
    assert method == "POST"
    assert url.endswith("/dbs/testdb/colls/testcoll/docs")
    create_headers = create_client.request.await_args.kwargs["headers"]
    _assert_cosmos_auth(create_headers, "POST", "dbs/testdb/colls/testcoll")
    assert create_headers["Content-Type"] == "application/json"
    assert json.loads(create_client.request.await_args.kwargs["data"]) == {
        "id": "doc-2",
        "name": "created",
    }
    assert created["data"]["id"] == "doc-2"

    update_client = _mock_client(_json_response({"id": "doc-2", "name": "updated"}))
    with patch(
        "app.security.safe_http_client.get_safe_http_client",
        return_value=update_client,
    ):
        updated = await connector.op_execute(
            "update",
            {"document_id": "doc-2", "document": {"name": "updated"}},
            credentials,
        )
    method, url = update_client.request.await_args.args
    assert method == "PUT"
    assert url.endswith("/dbs/testdb/colls/testcoll/docs/doc-2")
    update_headers = update_client.request.await_args.kwargs["headers"]
    _assert_cosmos_auth(
        update_headers, "PUT", "dbs/testdb/colls/testcoll/docs/doc-2"
    )
    assert json.loads(update_client.request.await_args.kwargs["data"]) == {
        "id": "doc-2",
        "name": "updated",
    }
    assert updated["document_id"] == "doc-2"

    delete_client = _mock_client(_response(204))
    with patch(
        "app.security.safe_http_client.get_safe_http_client",
        return_value=delete_client,
    ):
        deleted = await connector.op_execute(
            "delete", {"document_id": "doc-2"}, credentials
        )
    method, url = delete_client.request.await_args.args
    assert method == "DELETE"
    assert url.endswith("/dbs/testdb/colls/testcoll/docs/doc-2")
    delete_headers = delete_client.request.await_args.kwargs["headers"]
    _assert_cosmos_auth(
        delete_headers, "DELETE", "dbs/testdb/colls/testcoll/docs/doc-2"
    )
    assert delete_client.request.await_args.kwargs["data"] is None
    assert deleted["deleted"] is True
    assert deleted["data"] is None


@pytest.mark.asyncio
async def test_cosmos_query_signs_collection_link_and_returns_continuation():
    connector = build_batch31_connectors()[0][0]
    client = _mock_client(
        _json_response(
            {"Documents": [{"id": "a"}, {"id": "b"}], "_count": 2},
            headers={"x-ms-continuation": "next-token", "x-ms-request-charge": "3.5"},
        )
    )
    credentials = {"credentials": {AZURE_COSMOS_DB_KEY: _cosmos_creds()}}

    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        result = await connector.op_execute(
            "query",
            {
                "query": "SELECT * FROM c WHERE c.status = @status",
                "parameters": {"@status": "done"},
                "max_item_count": 25,
                "partition_key": "tenant-a",
            },
            credentials,
        )

    method, url = client.request.await_args.args
    assert method == "POST"
    assert url.endswith("/dbs/testdb/colls/testcoll/docs")
    headers = client.request.await_args.kwargs["headers"]
    _assert_cosmos_auth(headers, "POST", "dbs/testdb/colls/testcoll")
    assert headers["Content-Type"] == "application/query+json"
    assert headers["x-ms-documentdb-isquery"] == "true"
    assert headers["x-ms-documentdb-query-enablecrosspartition"] == "true"
    assert headers["x-ms-max-item-count"] == "25"
    assert headers["x-ms-documentdb-partitionkey"] == '["tenant-a"]'
    assert json.loads(client.request.await_args.kwargs["data"]) == {
        "query": "SELECT * FROM c WHERE c.status = @status",
        "parameters": [{"name": "@status", "value": "done"}],
    }
    assert result["documents"] == [{"id": "a"}, {"id": "b"}]
    assert result["count"] == 2
    assert result["continuation_token"] == "next-token"
    assert result["request_charge"] == 3.5


@pytest.mark.asyncio
async def test_cosmos_missing_credentials_and_bad_account_never_send():
    connector = build_batch31_connectors()[0][0]

    with patch("app.security.safe_http_client.get_safe_http_client") as factory:
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "read",
                {"document_id": "doc-1"},
                {"credentials": {AZURE_COSMOS_DB_KEY: {}}},
            )
    assert exc_info.value.code == ConnectorErrorCode.NOT_CONFIGURED.value
    factory.assert_not_called()

    with patch("app.security.safe_http_client.get_safe_http_client") as factory:
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "read",
                {"document_id": "doc-1"},
                {
                    "credentials": {
                        AZURE_COSMOS_DB_KEY: _cosmos_creds(
                            account="attacker.example.com"
                        )
                    }
                },
            )
    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    factory.assert_not_called()

    with patch("app.security.safe_http_client.get_safe_http_client") as factory:
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "read",
                {"document_id": "doc-1"},
                {
                    "credentials": {
                        AZURE_COSMOS_DB_KEY: _cosmos_creds(master_key="not-base64!")
                    }
                },
            )
    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    factory.assert_not_called()


@pytest.mark.asyncio
async def test_cosmos_http_errors_are_typed():
    connector = build_batch31_connectors()[0][0]
    credentials = {"credentials": {AZURE_COSMOS_DB_KEY: _cosmos_creds()}}

    client = _mock_client(
        _json_response(
            {"code": "Unauthorized", "message": "The input authorization token is invalid."},
            status_code=401,
        )
    )
    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute("read", {"document_id": "doc-1"}, credentials)
    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value
    assert exc_info.value.retryable is False

    client = _mock_client(
        _json_response({"code": "NotFound", "message": "missing"}, status_code=404)
    )
    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute("read", {"document_id": "doc-1"}, credentials)
    assert exc_info.value.code == ConnectorErrorCode.NOT_FOUND.value


# ---------------------------------------------------------------------------
# Blob Storage operations
# ---------------------------------------------------------------------------


def test_storage_canonicalized_resource_matches_documented_example():
    resource = azure_storage_canonicalized_resource(
        "myaccount",
        "https://myaccount.blob.core.windows.net/mycontainer"
        "?restype=container&comp=list&include=snapshots"
        "&include=metadata&include=uncommittedblobs",
    )
    assert resource == (
        "/myaccount/mycontainer\ncomp:list\n"
        "include:metadata,snapshots,uncommittedblobs\nrestype:container"
    )


@pytest.mark.asyncio
async def test_storage_create_container_signs_empty_body_on_fixed_host():
    connector = build_batch31_connectors()[1][0]
    client = _mock_client(_response(201, headers={"ETag": '"0x1"', "Last-Modified": "now"}))
    credentials = {
        "credentials": {
            AZURE_STORAGE_KEY: _storage_creds(
                endpoint_url="https://attacker.invalid/api"
            )
        }
    }

    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        result = await connector.op_execute(
            "create_container", {"container": _BLOB_CONTAINER}, credentials
        )

    method, url = client.request.await_args.args
    assert method == "PUT"
    assert url == (
        "https://flowsmithstore.blob.core.windows.net/test-container?restype=container"
    )
    assert "attacker" not in url
    headers = client.request.await_args.kwargs["headers"]
    _assert_storage_auth(headers, "PUT", url)
    assert headers["Content-Length"] == "0"
    assert client.request.await_args.kwargs["data"] == b""
    assert result["created"] is True
    assert result["exists"] is True
    assert result["etag"] == '"0x1"'


@pytest.mark.asyncio
async def test_storage_create_container_conflict_is_reported_not_faked():
    connector = build_batch31_connectors()[1][0]
    client = _mock_client(
        _response(
            409,
            b"<Error><Code>ContainerAlreadyExists</Code>"
            b"<Message>The specified container already exists.</Message></Error>",
            {"Content-Type": "application/xml"},
        )
    )

    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        result = await connector.op_execute(
            "create_container",
            {"container": _BLOB_CONTAINER},
            {"credentials": {AZURE_STORAGE_KEY: _storage_creds()}},
        )

    assert result["created"] is False
    assert result["exists"] is True
    assert result["status_code"] == 409


@pytest.mark.asyncio
async def test_storage_list_containers_parses_xml():
    connector = build_batch31_connectors()[1][0]
    xml = b"""<?xml version="1.0" encoding="utf-8"?>
<EnumerationResults ServiceEndpoint="https://flowsmithstore.blob.core.windows.net/">
  <Prefix>test</Prefix>
  <Containers>
    <Container>
      <Name>test-a</Name>
      <Properties>
        <Last-Modified>Mon, 30 Nov 2026 10:00:00 GMT</Last-Modified>
        <Etag>"0x1"</Etag>
        <LeaseStatus>unlocked</LeaseStatus>
        <LeaseState>available</LeaseState>
        <LeaseDuration>infinite</LeaseDuration>
      </Properties>
    </Container>
    <Container>
      <Name>test-b</Name>
      <Properties>
        <Last-Modified>Mon, 30 Nov 2026 11:00:00 GMT</Last-Modified>
        <Etag>"0x2"</Etag>
      </Properties>
    </Container>
  </Containers>
  <NextMarker />
</EnumerationResults>"""
    client = _mock_client(_response(200, xml, {"Content-Type": "application/xml"}))

    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        result = await connector.op_execute(
            "list_containers",
            {"prefix": "test", "max_results": 5},
            {"credentials": {AZURE_STORAGE_KEY: _storage_creds()}},
        )

    method, url = client.request.await_args.args
    assert method == "GET"
    parsed = urlparse(url)
    assert parsed.netloc == "flowsmithstore.blob.core.windows.net"
    assert parsed.path == "/"
    assert dict(parse_qsl(parsed.query)) == {
        "comp": "list",
        "prefix": "test",
        "maxresults": "5",
    }
    headers = client.request.await_args.kwargs["headers"]
    _assert_storage_auth(headers, "GET", url)
    assert [container["name"] for container in result["containers"]] == [
        "test-a",
        "test-b",
    ]
    assert result["containers"][0]["last_modified"] == "Mon, 30 Nov 2026 10:00:00 GMT"
    assert result["next_marker"] is None
    assert result["count"] == 2


@pytest.mark.asyncio
async def test_storage_upload_blob_signs_text_and_metadata():
    connector = build_batch31_connectors()[1][0]
    client = _mock_client(_response(201, headers={"ETag": '"0x3"'}))
    credentials = {"credentials": {AZURE_STORAGE_KEY: _storage_creds()}}

    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        result = await connector.op_execute(
            "upload_blob",
            {
                "container": _BLOB_CONTAINER,
                "blob": "folder/hello.txt",
                "content": "hello",
                "content_type": "text/plain",
                "metadata": {"owner": "alice"},
            },
            credentials,
        )

    method, url = client.request.await_args.args
    assert method == "PUT"
    assert url == (
        "https://flowsmithstore.blob.core.windows.net/"
        "test-container/folder/hello.txt"
    )
    headers = client.request.await_args.kwargs["headers"]
    _assert_storage_auth(headers, "PUT", url)
    assert headers["x-ms-blob-type"] == "BlockBlob"
    assert headers["x-ms-meta-owner"] == "alice"
    assert headers["Content-Type"] == "text/plain"
    assert headers["Content-Length"] == "5"
    assert client.request.await_args.kwargs["data"] == b"hello"
    assert result["status"] == "uploaded"
    assert result["size_bytes"] == 5
    assert result["content_encoding"] == "utf-8"


@pytest.mark.asyncio
async def test_storage_upload_blob_handles_base64_binary_content():
    connector = build_batch31_connectors()[1][0]
    client = _mock_client(_response(201))
    binary = b"\x00\x01\xffpayload"
    credentials = {"credentials": {AZURE_STORAGE_KEY: _storage_creds()}}

    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        result = await connector.op_execute(
            "upload_blob",
            {
                "container": _BLOB_CONTAINER,
                "blob": "bin/data.bin",
                "content_base64": base64.b64encode(binary).decode("ascii"),
            },
            credentials,
        )

    method, url = client.request.await_args.args
    headers = client.request.await_args.kwargs["headers"]
    _assert_storage_auth(headers, "PUT", url)
    assert client.request.await_args.kwargs["data"] == binary
    assert headers["Content-Length"] == str(len(binary))
    assert result["content_encoding"] == "base64"


@pytest.mark.asyncio
async def test_storage_download_blob_returns_text_or_base64():
    connector = build_batch31_connectors()[1][0]
    credentials = {"credentials": {AZURE_STORAGE_KEY: _storage_creds()}}

    client = _mock_client(
        _response(
            200,
            b"hello",
            {
                "Content-Type": "text/plain",
                "ETag": '"0x4"',
                "Last-Modified": "now",
                "x-ms-meta-owner": "alice",
            },
        )
    )
    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        text_result = await connector.op_execute(
            "download_blob",
            {"container": _BLOB_CONTAINER, "blob": "folder/hello.txt"},
            credentials,
        )
    method, url = client.request.await_args.args
    assert method == "GET"
    _assert_storage_auth(client.request.await_args.kwargs["headers"], "GET", url)
    assert text_result["content"] == "hello"
    assert text_result["content_encoding"] == "utf-8"
    assert text_result["metadata"] == {"owner": "alice"}
    assert text_result["size_bytes"] == 5

    binary = b"\x00\xff"
    client = _mock_client(_response(200, binary, {"Content-Type": "application/octet-stream"}))
    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        binary_result = await connector.op_execute(
            "download_blob",
            {"container": _BLOB_CONTAINER, "blob": "bin/data.bin"},
            credentials,
        )
    assert binary_result["content_encoding"] == "base64"
    assert binary_result["content"] == base64.b64encode(binary).decode("ascii")


@pytest.mark.asyncio
async def test_storage_delete_blob_uses_signed_delete():
    connector = build_batch31_connectors()[1][0]
    client = _mock_client(_response(202))
    credentials = {"credentials": {AZURE_STORAGE_KEY: _storage_creds()}}

    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        result = await connector.op_execute(
            "delete_blob",
            {"container": _BLOB_CONTAINER, "blob": "folder/hello.txt"},
            credentials,
        )

    method, url = client.request.await_args.args
    assert method == "DELETE"
    assert url.endswith("/test-container/folder/hello.txt")
    _assert_storage_auth(client.request.await_args.kwargs["headers"], "DELETE", url)
    assert result["deleted"] is True
    assert result["blob"] == "folder/hello.txt"


@pytest.mark.asyncio
async def test_storage_list_blobs_parses_metadata_and_marker():
    connector = build_batch31_connectors()[1][0]
    xml = b"""<?xml version="1.0" encoding="utf-8"?>
<EnumerationResults ServiceEndpoint="https://flowsmithstore.blob.core.windows.net/"
                     ContainerName="test-container">
  <Prefix>folder/</Prefix>
  <Blobs>
    <Blob>
      <Name>folder/a.txt</Name>
      <Properties>
        <Last-Modified>Mon, 30 Nov 2026 10:00:00 GMT</Last-Modified>
        <Etag>"0x5"</Etag>
        <Content-Length>5</Content-Length>
        <Content-Type>text/plain</Content-Type>
        <BlobType>BlockBlob</BlobType>
      </Properties>
      <Metadata><owner>alice</owner></Metadata>
    </Blob>
    <Blob>
      <Name>folder/b.bin</Name>
      <Properties>
        <Content-Length>2</Content-Length>
        <Content-Type>application/octet-stream</Content-Type>
        <BlobType>BlockBlob</BlobType>
      </Properties>
    </Blob>
  </Blobs>
  <NextMarker>next-page</NextMarker>
</EnumerationResults>"""
    client = _mock_client(_response(200, xml, {"Content-Type": "application/xml"}))

    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        result = await connector.op_execute(
            "list_blobs",
            {
                "container": _BLOB_CONTAINER,
                "prefix": "folder/",
                "max_results": 10,
                "include_metadata": True,
            },
            {"credentials": {AZURE_STORAGE_KEY: _storage_creds()}},
        )

    method, url = client.request.await_args.args
    assert method == "GET"
    parsed = urlparse(url)
    assert parsed.netloc == "flowsmithstore.blob.core.windows.net"
    assert parsed.path == "/test-container"
    assert dict(parse_qsl(parsed.query)) == {
        "restype": "container",
        "comp": "list",
        "prefix": "folder/",
        "maxresults": "10",
        "include": "metadata",
    }
    _assert_storage_auth(client.request.await_args.kwargs["headers"], "GET", url)
    assert [blob["name"] for blob in result["blobs"]] == [
        "folder/a.txt",
        "folder/b.bin",
    ]
    assert result["blobs"][0]["size_bytes"] == 5
    assert result["blobs"][0]["metadata"] == {"owner": "alice"}
    assert result["blobs"][1]["size_bytes"] == 2
    assert result["next_marker"] == "next-page"
    assert result["count"] == 2


@pytest.mark.asyncio
async def test_storage_sovereign_suffix_is_supported_but_arbitrary_hosts_are_not():
    connector = build_batch31_connectors()[1][0]
    client = _mock_client(_response(200, b"<EnumerationResults><Containers /></EnumerationResults>"))

    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        await connector.op_execute(
            "list_containers",
            {},
            {
                "credentials": {
                    AZURE_STORAGE_KEY: _storage_creds(
                        endpoint_suffix="blob.core.chinacloudapi.cn"
                    )
                }
            },
        )
    _method, url = client.request.await_args.args
    assert urlparse(url).netloc == "flowsmithstore.blob.core.chinacloudapi.cn"

    for bad in ("evil.example", "https://attacker.invalid", "core.windows.net.evil"):
        with patch("app.security.safe_http_client.get_safe_http_client") as factory:
            with pytest.raises(ConnectorError) as exc_info:
                await connector.op_execute(
                    "list_containers",
                    {},
                    {
                        "credentials": {
                            AZURE_STORAGE_KEY: _storage_creds(endpoint_suffix=bad)
                        }
                    },
                )
        assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
        factory.assert_not_called()


@pytest.mark.asyncio
async def test_storage_missing_credentials_and_bad_account_never_send():
    connector = build_batch31_connectors()[1][0]

    with patch("app.security.safe_http_client.get_safe_http_client") as factory:
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "list_containers",
                {},
                {"credentials": {AZURE_STORAGE_KEY: {}}},
            )
    assert exc_info.value.code == ConnectorErrorCode.NOT_CONFIGURED.value
    factory.assert_not_called()

    with patch("app.security.safe_http_client.get_safe_http_client") as factory:
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "list_containers",
                {},
                {
                    "credentials": {
                        AZURE_STORAGE_KEY: _storage_creds(account="bad.account")
                    }
                },
            )
    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    factory.assert_not_called()

    with patch("app.security.safe_http_client.get_safe_http_client") as factory:
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "list_containers",
                {},
                {
                    "credentials": {
                        AZURE_STORAGE_KEY: _storage_creds(access_key="not-base64!")
                    }
                },
            )
    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    factory.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "expected_code", "expected_retryable"),
    [
        (401, ConnectorErrorCode.AUTH_FAILED, False),
        (403, ConnectorErrorCode.FORBIDDEN, False),
        (404, ConnectorErrorCode.NOT_FOUND, False),
        (429, ConnectorErrorCode.RATE_LIMITED, True),
        (500, ConnectorErrorCode.UNAVAILABLE, True),
    ],
)
async def test_storage_http_errors_are_typed(status, expected_code, expected_retryable):
    connector = build_batch31_connectors()[1][0]
    client = _mock_client(
        _response(
            status,
            b"<Error><Code>ProviderFailure</Code><Message>failed</Message></Error>",
            {"Content-Type": "application/xml"},
        )
    )
    credentials = {"credentials": {AZURE_STORAGE_KEY: _storage_creds()}}

    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "download_blob",
                {"container": _BLOB_CONTAINER, "blob": "missing.txt"},
                credentials,
            )

    assert exc_info.value.code == expected_code.value
    assert exc_info.value.retryable is expected_retryable
    assert "ProviderFailure" in str(exc_info.value)


@pytest.mark.asyncio
async def test_invalid_operations_are_typed_and_never_send():
    cosmos = build_batch31_connectors()[0][0]
    storage = build_batch31_connectors()[1][0]

    with patch("app.security.safe_http_client.get_safe_http_client") as factory:
        with pytest.raises(ConnectorError) as exc_info:
            await cosmos.op_execute("patch", {}, {"credentials": {AZURE_COSMOS_DB_KEY: _cosmos_creds()}})
        assert exc_info.value.code == ConnectorErrorCode.INVALID_OPERATION.value
        factory.assert_not_called()

    with patch("app.security.safe_http_client.get_safe_http_client") as factory:
        with pytest.raises(ConnectorError) as exc_info:
            await storage.op_execute(
                "copy_blob",
                {"container": _BLOB_CONTAINER, "blob": "a.txt"},
                {"credentials": {AZURE_STORAGE_KEY: _storage_creds()}},
            )
        assert exc_info.value.code == ConnectorErrorCode.INVALID_OPERATION.value
        factory.assert_not_called()
