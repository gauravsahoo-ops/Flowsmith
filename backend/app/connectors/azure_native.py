"""Native Azure Cosmos DB and Azure Blob Storage connectors.

Both connectors perform genuine, signed HTTPS calls to fixed Azure account
endpoints. There is no ``endpoint_url`` input and no unsigned fallback: the
account name (and, for Blob Storage, a closed set of sovereign-cloud DNS
suffixes) selects the host, and every request is signed with HMAC-SHA256.

* Azure Cosmos DB uses the documented shared-key (master key) scheme:
  a URL-encoded ``Authorization: type=master&ver=1.0&sig=...`` over
  ``verb/resource_type/resource_link/date`` with an empty trailing line.
  The account endpoint is ``https://{account}.documents.azure.com``.
* Azure Blob Storage uses the documented Shared Key scheme over the
  canonicalized ``x-ms-*`` headers and canonicalized resource (path plus
  sorted, lower-cased query parameters). The endpoint is
  ``https://{account}.blob.{endpoint_suffix}`` where the suffix must be one
  of Azure's public/sovereign cloud DNS suffixes.

Supported Blob operations are container create/list and block-blob
upload/download/delete/list. A single-shot ``Put Blob`` is used for uploads,
so text and base64-decoded binary bodies are both handled honestly; chunked
``Put Block``/``Put Block List`` staging, append/page blobs, copy, ACL/lease
management, and the Queue/Table/File/Data Lake protocols are intentionally
not implemented and are listed with reasons in the ``*_UNSUPPORTED_*`` dicts.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
from email.utils import formatdate
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlparse

import httpx
from defusedxml import ElementTree as ET

from app.connectors import (
    ConnectorDefinitionV1,
    ConnectorError,
    ConnectorErrorCode,
    ConnectorHealthCheck,
    ConnectorLifecycle,
    ConnectorOperationV1,
    ConnectorSDK,
    ConnectorStatus,
    CredentialTypeV1,
    make_connector_error,
)

AZURE_COSMOS_DB_KEY = "azure_cosmos_db"
AZURE_STORAGE_KEY = "azure_storage"

CONNECTOR_VERSION = "1.0.0"
COSMOS_API_VERSION = "2018-12-31"
STORAGE_API_VERSION = "2021-12-02"

# Azure resource-name rules are also an SSRF guard: the account name is the
# only caller-controlled part of the host, so it cannot contain dots, slashes,
# or any other host/path syntax.
_COSMOS_ACCOUNT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,42}[a-z0-9]$")
_STORAGE_ACCOUNT_RE = re.compile(r"^[a-z0-9]{3,24}$")
_STORAGE_CONTAINER_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")
_STORAGE_SUFFIXES = frozenset({
    "core.windows.net",
    "core.chinacloudapi.cn",
    "core.usgovcloudapi.net",
    "core.cloudapi.de",
})
_DEFAULT_STORAGE_SUFFIX = "core.windows.net"

_COSMOS_OPERATIONS = ("create", "read", "update", "delete", "query")
_STORAGE_OPERATIONS = (
    "create_container",
    "list_containers",
    "upload_blob",
    "download_blob",
    "delete_blob",
    "list_blobs",
)

# Capabilities deliberately not exposed by the document-oriented Cosmos
# contract. Keeping the reasons alongside the implementation avoids implying
# support for resource types that need different routing or admin consent.
AZURE_COSMOS_DB_UNSUPPORTED_OPERATIONS: dict[str, str] = {
    "stored_procedure": (
        "Stored procedures are script resources under dbs/{db}/colls/{coll}/sprocs "
        "and execute with partition-key routing and a different resource type. "
        "This connector models document CRUD/query only."
    ),
    "trigger": (
        "Triggers are script resources under dbs/{db}/colls/{coll}/triggers; they "
        "are registered and executed with a different resource type than documents."
    ),
    "user_defined_function": (
        "User-defined functions are script resources under "
        "dbs/{db}/colls/{coll}/udfs. They are not document operations."
    ),
    "attachment": (
        "Attachments use the attachments resource type and the legacy attachment "
        "media contract, which is not part of the document CRUD/query scope."
    ),
    "database_administration": (
        "Creating/deleting databases and containers is not exposed. The credential "
        "names an existing database and container, and document operations never "
        "create or drop account-level resources."
    ),
    "offer_throughput": (
        "Throughput/offer management uses the offers resource type and account "
        "administrative permissions rather than the data-plane document contract."
    ),
    "partition_key_range": (
        "Partition key range enumeration uses the pkranges resource type and is "
        "only meaningful for cross-partition query planning internals."
    ),
    "batch": (
        "Transactional batch requests require a partition key and a multi-operation "
        "body schema that is not modelled by the single-document operations."
    ),
}

AZURE_STORAGE_UNSUPPORTED_OPERATIONS: dict[str, str] = {
    "stage_block": (
        "Chunked uploads require Put Block followed by Put Block List with a "
        "server-side block list and per-block IDs. This connector implements the "
        "single-shot Put Blob path instead."
    ),
    "commit_block_list": (
        "Committing a block list depends on previously staged block IDs, which "
        "would make the connector stateful. Use upload_blob for single-shot uploads."
    ),
    "append_block": (
        "Append blobs have different creation and append semantics (and an "
        "append-position precondition) than block blobs."
    ),
    "put_page": (
        "Page blobs are a different blob type with 512-byte-aligned page writes and "
        "range semantics; they are not block blobs."
    ),
    "copy_blob_from_url": (
        "Server-side copy requires a source URL plus optional source authorization "
        "and asynchronous copy-status polling, none of which is exposed here."
    ),
    "set_blob_properties": (
        "Property/metadata replacement on an existing blob is not part of the "
        "six-operation upload/download/delete/list contract."
    ),
    "create_snapshot": (
        "Snapshot creation returns a snapshot timestamp that must be threaded "
        "through later reads/deletes; that lifecycle is not modelled."
    ),
    "lease_management": (
        "Lease acquisition/renewal/breaking is a stateful protocol with lease IDs "
        "and duration rules that this connector does not track."
    ),
    "set_container_acl": (
        "Stored access policies and container ACLs require a policy model and "
        "permission review beyond Shared Key request signing."
    ),
}

AZURE_STORAGE_UNSUPPORTED_PROTOCOLS: dict[str, str] = {
    "queue": (
        "Azure Queue Storage uses the queue.core host, XML message envelopes, and "
        "queue-specific Shared Key canonicalization. It is not Blob Storage and is "
        "not implemented in this batch."
    ),
    "table": (
        "Azure Table Storage uses the table.core host, OData payloads, ETag "
        "concurrency, and table-specific signing. It is not Blob Storage and is "
        "not implemented in this batch."
    ),
    "file": (
        "Azure Files uses the file.core host and SMB/REST file-share semantics "
        "(directories, ranges, handles), not the blob contract."
    ),
    "data_lake_gen2": (
        "ADLS Gen2 (dfs.core host) layers directory and filesystem operations over "
        "Blob Storage with a different REST surface; it is not the Blob API."
    ),
}


# ---------------------------------------------------------------------------
# Small validation / formatting helpers
# ---------------------------------------------------------------------------


def _pick(payload: dict[str, Any], *names: str, default: Any = None) -> Any:
    for name in names:
        if name in payload:
            value = payload[name]
            if value is None:
                continue
            if isinstance(value, str) and not value.strip():
                continue
            return value
    return default


def _operation_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    """Accept both flat native payloads and the vendor-REST ``params`` shape."""
    raw = payload if isinstance(payload, dict) else {}
    nested = raw.get("params")
    if isinstance(nested, dict):
        merged = dict(nested)
        merged.update({name: value for name, value in raw.items() if name != "params"})
        return merged
    return dict(raw)


def _require_text(
    payload: dict[str, Any],
    names: tuple[str, ...],
    label: str,
    product: str,
) -> str:
    value = str(_pick(payload, *names, default="") or "").strip()
    if not value:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            f"{product} operation requires '{label}'.",
            retryable=False,
        )
    return value


def _timeout_seconds(payload: dict[str, Any]) -> float:
    raw = payload.get("timeout_seconds", 30.0)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return 30.0
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "timeout_seconds must be a number between 1 and 300.",
            retryable=False,
        ) from exc
    if not 1.0 <= value <= 300.0:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "timeout_seconds must be between 1 and 300.",
            retryable=False,
        )
    return value


def _http_date() -> str:
    """RFC 1123 GMT date; Azure requires the English fixed-length form."""
    return formatdate(timeval=None, localtime=False, usegmt=True)


def _decode_shared_key(value: str, product: str, field: str) -> bytes:
    try:
        return base64.b64decode(str(value).encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError, ValueError) as exc:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            f"{product} credential '{field}' must be valid base64.",
            retryable=False,
        ) from exc


def _header(headers: dict[str, str], name: str) -> str:
    wanted = name.lower()
    for header_name, value in headers.items():
        if str(header_name).lower() == wanted:
            return str(value)
    return ""


def _json_body(response: httpx.Response) -> Any:
    content = getattr(response, "content", b"") or b""
    if not content:
        return None
    try:
        return response.json()
    except (ValueError, TypeError):
        return {"text": str(getattr(response, "text", ""))[:1000]}


def _request_charge(response: httpx.Response) -> float | None:
    raw = response.headers.get("x-ms-request-charge")
    if raw is None or not str(raw).strip():
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _as_int_or_none(value: Any) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _local_name(tag: Any) -> str:
    return str(tag).rsplit("}", 1)[-1]


def _direct_child(element: Any, name: str) -> Any:
    for child in list(element):
        if _local_name(child.tag) == name:
            return child
    return None


def _child_text(element: Any, name: str, default: str = "") -> str:
    if element is None:
        return default
    child = _direct_child(element, name)
    if child is None:
        return default
    return (child.text or default)


def _iter_named(root: Any, name: str) -> list[Any]:
    return [element for element in root.iter() if _local_name(element.tag) == name]


def get_safe_http_client() -> Any:
    """Resolve the SSRF-guarded client through the security module.

    The indirection keeps the patch point stable for tests that replace the
    security-module factory while still exposing a module-level name for
    callers that prefer to patch this module directly.
    """
    from app.security.safe_http_client import get_safe_http_client as factory

    return factory()


async def _send_request(
    display_name: str,
    method: str,
    url: str,
    headers: dict[str, str],
    body: bytes | None,
    timeout: float,
) -> httpx.Response:
    """Issue one request through the SSRF-guarded SafeHTTPClient."""
    try:
        client = get_safe_http_client()
        return await client.request(
            method,
            url,
            headers=headers,
            data=body,
            timeout=timeout,
        )
    except ConnectorError:
        raise
    except httpx.TimeoutException as exc:
        raise make_connector_error(
            ConnectorErrorCode.TIMEOUT,
            f"{display_name} {method} request timed out.",
            retryable=True,
        ) from exc
    except httpx.HTTPError as exc:
        raise make_connector_error(
            ConnectorErrorCode.PROVIDER_ERROR,
            f"{display_name} {method} request failed ({type(exc).__name__}).",
            retryable=True,
        ) from exc
    except Exception as exc:
        raise make_connector_error(
            ConnectorErrorCode.PROVIDER_ERROR,
            f"{display_name} {method} request failed ({type(exc).__name__}).",
            retryable=True,
        ) from exc


# ---------------------------------------------------------------------------
# Cosmos DB credentials, identifiers, and signing
# ---------------------------------------------------------------------------


def _validate_cosmos_id(value: str, label: str) -> str:
    if len(value) > 255:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            f"Azure Cosmos DB {label} must be 255 characters or fewer.",
            retryable=False,
        )
    if any(character in value for character in ("/", "\\", "?", "#")):
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            f"Azure Cosmos DB {label} cannot contain '/', '\\', '?', or '#'.",
            retryable=False,
        )
    return value


def normalise_cosmos_db_credentials(raw: dict[str, Any] | None) -> dict[str, str]:
    """Validate and normalize the fixed-account Cosmos DB credential."""
    source = raw if isinstance(raw, dict) else {}
    account = str(
        _pick(source, "account", "account_name", "accountName", "cosmos_account", default="")
        or ""
    ).strip().lower()
    master_key = str(_pick(source, "master_key", "masterKey", "key", default="") or "").strip()
    database = str(
        _pick(source, "database", "database_id", "databaseId", "db", default="") or ""
    ).strip()
    container = str(
        _pick(
            source,
            "container",
            "container_id",
            "containerId",
            "collection",
            "collection_id",
            "collectionId",
            default="",
        )
        or ""
    ).strip()

    missing = [
        name
        for name, value in (
            ("account", account),
            ("master_key", master_key),
            ("database", database),
            ("container", container),
        )
        if not value
    ]
    if missing:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "Azure Cosmos DB credential is incomplete: missing "
            + ", ".join(missing)
            + ". Configure the account, master_key, database, and container.",
            retryable=False,
        )

    if not _COSMOS_ACCOUNT_RE.fullmatch(account):
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "Azure Cosmos DB 'account' must be the account name only (3-44 "
            "lowercase letters, digits, or hyphens); it must not contain a "
            "protocol, dots, slashes, or a custom endpoint.",
            retryable=False,
        )
    _decode_shared_key(master_key, "Azure Cosmos DB", "master_key")
    _validate_cosmos_id(database, "database")
    _validate_cosmos_id(container, "container")

    return {
        "account": account,
        "master_key": master_key,
        "database": database,
        "container": container,
    }


def cosmos_string_to_sign(
    method: str,
    resource_type: str,
    resource_link: str,
    date: str,
) -> str:
    """Return the documented Cosmos DB master-key string-to-sign."""
    return (
        f"{method.lower()}\n"
        f"{resource_type.lower()}\n"
        f"{resource_link}\n"
        f"{date.lower()}\n"
        "\n"
    )


def cosmos_shared_key_signature(
    method: str,
    resource_type: str,
    resource_link: str,
    date: str,
    master_key: str,
) -> str:
    key = _decode_shared_key(master_key, "Azure Cosmos DB", "master_key")
    digest = hmac.new(
        key,
        cosmos_string_to_sign(method, resource_type, resource_link, date).encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return base64.b64encode(digest).decode("ascii")


def cosmos_authorization(
    method: str,
    resource_type: str,
    resource_link: str,
    date: str,
    master_key: str,
) -> str:
    signature = cosmos_shared_key_signature(
        method, resource_type, resource_link, date, master_key
    )
    # The Cosmos REST API expects the authorization string URL-encoded. The
    # Azure SDK uses urllib.quote with exactly these safe characters.
    return quote(
        f"type=master&ver=1.0&sig={signature}",
        safe="-_.!~*'()",
    )


def _cosmos_partition_key_header(payload: dict[str, Any]) -> str | None:
    raw = _pick(payload, "partition_key", "partitionKey", default=None)
    if raw is None:
        return None
    values = raw if isinstance(raw, (list, tuple)) else [raw]
    return json.dumps(list(values), separators=(",", ":"), ensure_ascii=False)


def _cosmos_error_detail(response: httpx.Response) -> str:
    try:
        data = response.json()
    except (ValueError, TypeError):
        return (getattr(response, "text", "") or "").strip()[:300] or "no error body"
    if isinstance(data, dict):
        code = str(data.get("code") or "").strip()
        message = str(data.get("message") or "").strip()
        if code or message:
            return f"{code}: {message}".strip(": ") or "no error body"
    try:
        return json.dumps(data)[:300]
    except (TypeError, ValueError):
        return "unparseable error body"


class CosmosDbConnector(ConnectorSDK):
    """Azure Cosmos DB SQL API connector with real shared-key request signing."""

    connector_id = AZURE_COSMOS_DB_KEY
    display_name = "Azure Cosmos DB"
    description = (
        "Create, read, update, delete, and query JSON documents in an Azure "
        "Cosmos DB SQL API collection using the account master key."
    )
    category = "database"
    version = CONNECTOR_VERSION

    def __init__(self) -> None:
        super().__init__(self.connector_id, self.display_name, self.description)
        self.credentials: dict[str, Any] = {}

    @property
    def node_types(self) -> list[str]:
        return [AZURE_COSMOS_DB_KEY]

    async def connect(self, config: dict[str, Any]) -> bool:
        self.credentials = dict(config or {})
        try:
            normalise_cosmos_db_credentials(self.credentials)
        except ConnectorError:
            self.status = ConnectorStatus.ERROR
            return False
        self.status = ConnectorStatus.CONNECTED
        return True

    async def disconnect(self) -> None:
        self.credentials = {}
        self.status = ConnectorStatus.DISCONNECTED
        self._metadata.clear()

    def _resolve_credentials(self, context: dict[str, Any] | None) -> dict[str, str]:
        scoped = (((context or {}).get("credentials") or {}).get(AZURE_COSMOS_DB_KEY))
        raw = scoped if isinstance(scoped, dict) and scoped else self.credentials
        return normalise_cosmos_db_credentials(raw or {})

    @staticmethod
    def _base_url(creds: dict[str, str]) -> str:
        return f"https://{creds['account']}.documents.azure.com"

    @staticmethod
    def _collection_link(creds: dict[str, str]) -> str:
        """Resource-link form used by the signature (names not URL-encoded)."""
        return f"dbs/{creds['database']}/colls/{creds['container']}"

    @staticmethod
    def _collection_path(creds: dict[str, str]) -> str:
        """URL path form with each resource name percent-encoded."""
        database = quote(creds["database"], safe="")
        container = quote(creds["container"], safe="")
        return f"/dbs/{database}/colls/{container}"

    @staticmethod
    def _headers(
        method: str,
        resource_type: str,
        resource_link: str,
        master_key: str,
        *,
        content_type: str = "",
        extra: dict[str, str] | None = None,
    ) -> dict[str, str]:
        date = _http_date()
        headers: dict[str, str] = {
            "x-ms-date": date,
            "x-ms-version": COSMOS_API_VERSION,
            "Accept": "application/json",
            "Authorization": cosmos_authorization(
                method, resource_type, resource_link, date, master_key
            ),
        }
        if content_type:
            headers["Content-Type"] = content_type
        if extra:
            headers.update(extra)
        return headers

    def _raise_for_status(self, response: httpx.Response, operation: str) -> None:
        status = response.status_code
        if status < 400:
            return
        if status == 401:
            code = ConnectorErrorCode.AUTH_FAILED
        elif status == 403:
            code = ConnectorErrorCode.FORBIDDEN
        elif status == 404:
            code = ConnectorErrorCode.NOT_FOUND
        elif status == 429:
            code = ConnectorErrorCode.RATE_LIMITED
        elif status >= 500:
            code = ConnectorErrorCode.UNAVAILABLE
        else:
            code = ConnectorErrorCode.BAD_REQUEST
        raise make_connector_error(
            code,
            f"Azure Cosmos DB {operation} failed with HTTP {status}: "
            f"{_cosmos_error_detail(response)}",
            retryable=status in (408, 429, 500, 502, 503, 504),
        )

    def _result(
        self,
        operation: str,
        response: httpx.Response,
        *,
        data: Any = None,
        **extra: Any,
    ) -> dict[str, Any]:
        result: dict[str, Any] = {
            "success": True,
            "connector": AZURE_COSMOS_DB_KEY,
            "operation": operation,
            "status_code": response.status_code,
            "request_charge": _request_charge(response),
            "data": data,
        }
        result.update(extra)
        return result

    async def _create(
        self, creds: dict[str, str], payload: dict[str, Any], timeout: float
    ) -> dict[str, Any]:
        document = _pick(payload, "document", "body", default=None)
        if not isinstance(document, dict):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Azure Cosmos DB create requires 'document' as a JSON object.",
                retryable=False,
            )
        link = self._collection_link(creds)
        url = f"{self._base_url(creds)}{self._collection_path(creds)}/docs"
        body = json.dumps(document, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        extra: dict[str, str] = {}
        partition_key = _cosmos_partition_key_header(payload)
        if partition_key is not None:
            extra["x-ms-documentdb-partitionkey"] = partition_key
        headers = self._headers(
            "POST", "docs", link, creds["master_key"],
            content_type="application/json", extra=extra,
        )
        response = await _send_request(
            self.display_name, "POST", url, headers, body, timeout
        )
        self._raise_for_status(response, "create")
        return self._result("create", response, data=_json_body(response))

    async def _read(
        self, creds: dict[str, str], payload: dict[str, Any], timeout: float
    ) -> dict[str, Any]:
        document_id = _require_text(
            payload, ("document_id", "doc_id", "id"), "document_id", self.display_name
        )
        _validate_cosmos_id(document_id, "document_id")
        link = f"{self._collection_link(creds)}/docs/{document_id}"
        url = (
            f"{self._base_url(creds)}{self._collection_path(creds)}/docs/"
            f"{quote(document_id, safe='')}"
        )
        extra: dict[str, str] = {}
        partition_key = _cosmos_partition_key_header(payload)
        if partition_key is not None:
            extra["x-ms-documentdb-partitionkey"] = partition_key
        headers = self._headers("GET", "docs", link, creds["master_key"], extra=extra)
        response = await _send_request(
            self.display_name, "GET", url, headers, None, timeout
        )
        self._raise_for_status(response, "read")
        return self._result("read", response, data=_json_body(response))

    async def _update(
        self, creds: dict[str, str], payload: dict[str, Any], timeout: float
    ) -> dict[str, Any]:
        document_id = _require_text(
            payload, ("document_id", "doc_id", "id"), "document_id", self.display_name
        )
        _validate_cosmos_id(document_id, "document_id")
        document = _pick(payload, "document", "body", default=None)
        if not isinstance(document, dict):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Azure Cosmos DB update requires 'document' as a JSON object.",
                retryable=False,
            )
        if "id" in document and str(document["id"]) != document_id:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Azure Cosmos DB update document 'id' must match 'document_id'.",
                retryable=False,
            )
        document = dict(document)
        document.setdefault("id", document_id)
        body = json.dumps(document, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        link = f"{self._collection_link(creds)}/docs/{document_id}"
        url = (
            f"{self._base_url(creds)}{self._collection_path(creds)}/docs/"
            f"{quote(document_id, safe='')}"
        )
        extra: dict[str, str] = {}
        partition_key = _cosmos_partition_key_header(payload)
        if partition_key is not None:
            extra["x-ms-documentdb-partitionkey"] = partition_key
        headers = self._headers(
            "PUT", "docs", link, creds["master_key"],
            content_type="application/json", extra=extra,
        )
        response = await _send_request(
            self.display_name, "PUT", url, headers, body, timeout
        )
        self._raise_for_status(response, "update")
        return self._result(
            "update", response, data=_json_body(response), document_id=document_id
        )

    async def _delete(
        self, creds: dict[str, str], payload: dict[str, Any], timeout: float
    ) -> dict[str, Any]:
        document_id = _require_text(
            payload, ("document_id", "doc_id", "id"), "document_id", self.display_name
        )
        _validate_cosmos_id(document_id, "document_id")
        link = f"{self._collection_link(creds)}/docs/{document_id}"
        url = (
            f"{self._base_url(creds)}{self._collection_path(creds)}/docs/"
            f"{quote(document_id, safe='')}"
        )
        extra: dict[str, str] = {}
        partition_key = _cosmos_partition_key_header(payload)
        if partition_key is not None:
            extra["x-ms-documentdb-partitionkey"] = partition_key
        headers = self._headers("DELETE", "docs", link, creds["master_key"], extra=extra)
        response = await _send_request(
            self.display_name, "DELETE", url, headers, None, timeout
        )
        self._raise_for_status(response, "delete")
        return self._result(
            "delete", response, data=None, deleted=True, document_id=document_id
        )

    async def _query(
        self, creds: dict[str, str], payload: dict[str, Any], timeout: float
    ) -> dict[str, Any]:
        query_text = str(_pick(payload, "query", default="") or "").strip()
        body_payload = payload.get("body")
        if not query_text and isinstance(body_payload, dict):
            query_text = str(body_payload.get("query") or "").strip()
        if not query_text:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Azure Cosmos DB query requires a non-empty 'query' SQL string.",
                retryable=False,
            )

        raw_parameters = _pick(payload, "parameters", default=None)
        if raw_parameters is None and isinstance(body_payload, dict):
            raw_parameters = body_payload.get("parameters")
        if raw_parameters is None:
            parameters: list[dict[str, Any]] = []
        elif isinstance(raw_parameters, dict):
            parameters = [
                {"name": name, "value": value} for name, value in raw_parameters.items()
            ]
        elif isinstance(raw_parameters, list):
            parameters = []
            for item in raw_parameters:
                if not isinstance(item, dict) or "name" not in item:
                    raise make_connector_error(
                        ConnectorErrorCode.BAD_REQUEST,
                        "Azure Cosmos DB query 'parameters' must be a list of "
                        "{name, value} objects or a name->value object.",
                        retryable=False,
                    )
                parameters.append(dict(item))
        else:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Azure Cosmos DB query 'parameters' must be a list or object.",
                retryable=False,
            )

        body = json.dumps(
            {"query": query_text, "parameters": parameters},
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        link = self._collection_link(creds)
        url = f"{self._base_url(creds)}{self._collection_path(creds)}/docs"
        extra = {
            "x-ms-documentdb-isquery": "true",
            "x-ms-documentdb-query-enablecrosspartition": "true",
        }
        partition_key = _cosmos_partition_key_header(payload)
        if partition_key is not None:
            extra["x-ms-documentdb-partitionkey"] = partition_key
        max_item_count = _pick(payload, "max_item_count", "maxItemCount", default=None)
        if max_item_count is not None:
            try:
                max_items = int(str(max_item_count).strip())
            except (TypeError, ValueError) as exc:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "Azure Cosmos DB query 'max_item_count' must be an integer "
                    "between 1 and 1000.",
                    retryable=False,
                ) from exc
            if not 1 <= max_items <= 1000:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "Azure Cosmos DB query 'max_item_count' must be between 1 and 1000.",
                    retryable=False,
                )
            extra["x-ms-max-item-count"] = str(max_items)
        continuation_token = str(
            _pick(payload, "continuation_token", "continuationToken", default="") or ""
        ).strip()
        if continuation_token:
            extra["x-ms-continuation"] = continuation_token

        headers = self._headers(
            "POST", "docs", link, creds["master_key"],
            content_type="application/query+json", extra=extra,
        )
        response = await _send_request(
            self.display_name, "POST", url, headers, body, timeout
        )
        self._raise_for_status(response, "query")

        parsed = _json_body(response)
        documents: list[Any] = []
        if isinstance(parsed, dict) and isinstance(parsed.get("Documents"), list):
            documents = parsed["Documents"]
        next_token = response.headers.get("x-ms-continuation") or None
        return {
            "success": True,
            "connector": AZURE_COSMOS_DB_KEY,
            "operation": "query",
            "status_code": response.status_code,
            "request_charge": _request_charge(response),
            "documents": documents,
            "count": len(documents),
            "continuation_token": next_token,
            "data": parsed,
        }

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        params = _operation_payload(payload)
        op = str(operation or params.get("operation") or "").strip().lower()
        if op not in _COSMOS_OPERATIONS:
            raise make_connector_error(
                ConnectorErrorCode.INVALID_OPERATION,
                f"Unsupported Azure Cosmos DB operation '{operation}'.",
                retryable=False,
            )
        creds = self._resolve_credentials(context)
        timeout = _timeout_seconds(params)
        if op == "create":
            return await self._create(creds, params, timeout)
        if op == "read":
            return await self._read(creds, params, timeout)
        if op == "update":
            return await self._update(creds, params, timeout)
        if op == "delete":
            return await self._delete(creds, params, timeout)
        return await self._query(creds, params, timeout)

    async def op_health_check(self) -> ConnectorHealthCheck:
        try:
            creds = normalise_cosmos_db_credentials(self.credentials or {})
        except ConnectorError as exc:
            return ConnectorHealthCheck(healthy=False, message=str(exc))

        link = f"dbs/{quote(creds['database'], safe='')}"
        url = f"{self._base_url(creds)}/{link}"
        headers = self._headers("GET", "dbs", link, creds["master_key"])
        try:
            response = await _send_request(
                self.display_name, "GET", url, headers, None, 15.0
            )
        except ConnectorError as exc:
            return ConnectorHealthCheck(healthy=False, message=str(exc))
        if response.status_code >= 400:
            return ConnectorHealthCheck(
                healthy=False,
                message=(
                    f"Azure Cosmos DB database read returned HTTP "
                    f"{response.status_code}."
                ),
            )
        return ConnectorHealthCheck(
            healthy=True,
            message="Azure Cosmos DB signed database read succeeded.",
        )


# ---------------------------------------------------------------------------
# Blob Storage credentials, signing, and XML parsing
# ---------------------------------------------------------------------------


def _validate_container_name(value: str) -> str:
    if not _STORAGE_CONTAINER_RE.fullmatch(value) or "--" in value:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "Azure Storage container names must be 3-63 lowercase letters, digits, "
            "or single hyphens, and must start and end with a letter or digit.",
            retryable=False,
        )
    return value


def _validate_blob_name(value: str) -> str:
    if not value.strip():
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "Azure Storage operation requires a non-empty 'blob' name.",
            retryable=False,
        )
    if len(value) > 1024:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "Azure Storage blob names must be 1024 characters or fewer.",
            retryable=False,
        )
    if value.startswith("/"):
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "Azure Storage blob names must be relative to the container.",
            retryable=False,
        )
    if any(ord(character) < 32 for character in value):
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "Azure Storage blob names cannot contain control characters.",
            retryable=False,
        )
    return value


def normalise_storage_credentials(raw: dict[str, Any] | None) -> dict[str, str]:
    """Validate the Blob credential and resolve the closed endpoint suffix."""
    source = raw if isinstance(raw, dict) else {}
    account = str(
        _pick(source, "account", "account_name", "accountName", "storage_account", default="")
        or ""
    ).strip().lower()
    access_key = str(
        _pick(source, "access_key", "accessKey", "account_key", "accountKey", default="")
        or ""
    ).strip()
    suffix = str(
        _pick(
            source,
            "endpoint_suffix",
            "endpointSuffix",
            "suffix",
            default=_DEFAULT_STORAGE_SUFFIX,
        )
        or _DEFAULT_STORAGE_SUFFIX
    ).strip().lower().strip(".")
    if suffix.startswith("blob."):
        suffix = suffix[len("blob."):]

    missing = [
        name
        for name, value in (("account", account), ("access_key", access_key))
        if not value
    ]
    if missing:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "Azure Storage credential is incomplete: missing "
            + ", ".join(missing)
            + ". Configure the account and access_key.",
            retryable=False,
        )

    if not _STORAGE_ACCOUNT_RE.fullmatch(account):
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "Azure Storage 'account' must be 3-24 lowercase letters or digits; it "
            "must not contain a protocol, dots, slashes, or a custom endpoint.",
            retryable=False,
        )
    if suffix not in _STORAGE_SUFFIXES:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "Azure Storage 'endpoint_suffix' must be one of: "
            + ", ".join(sorted(_STORAGE_SUFFIXES))
            + ". Arbitrary hosts and endpoint URLs are not accepted.",
            retryable=False,
        )
    _decode_shared_key(access_key, "Azure Storage", "access_key")

    return {
        "account": account,
        "access_key": access_key,
        "endpoint_suffix": suffix,
    }


def azure_storage_canonicalized_headers(headers: dict[str, str]) -> str:
    pairs: list[tuple[str, str]] = []
    for name, value in headers.items():
        lowered = str(name).lower()
        if lowered.startswith("x-ms-"):
            normalized = " ".join(str(value).strip().split())
            pairs.append((lowered, normalized))
    pairs.sort(key=lambda item: item[0])
    return "".join(f"{name}:{value}\n" for name, value in pairs)


def azure_storage_canonicalized_resource(account: str, url: str) -> str:
    parsed = urlparse(url)
    resource = f"/{account}{parsed.path or '/'}"
    grouped: dict[str, list[str]] = {}
    for name, value in parse_qsl(parsed.query, keep_blank_values=True):
        grouped.setdefault(name.lower(), []).append(value)
    for name in sorted(grouped):
        # The documented form sorts multiple values lexicographically.
        resource += f"\n{name}:{','.join(sorted(grouped[name]))}"
    return resource


def azure_storage_string_to_sign(
    method: str,
    url: str,
    headers: dict[str, str],
    account: str,
) -> str:
    content_length = _header(headers, "Content-Length").strip()
    # Version 2015-02-21+ requires an empty value when the body is empty.
    if content_length == "0":
        content_length = ""
    fields = [
        method.upper(),
        _header(headers, "Content-Encoding"),
        _header(headers, "Content-Language"),
        content_length,
        _header(headers, "Content-MD5"),
        _header(headers, "Content-Type"),
        _header(headers, "Date"),
        _header(headers, "If-Modified-Since"),
        _header(headers, "If-Match"),
        _header(headers, "If-None-Match"),
        _header(headers, "If-Unmodified-Since"),
        _header(headers, "Range"),
    ]
    return (
        "\n".join(fields)
        + "\n"
        + azure_storage_canonicalized_headers(headers)
        + azure_storage_canonicalized_resource(account, url)
    )


def azure_storage_shared_key_signature(
    account: str,
    access_key: str,
    method: str,
    url: str,
    headers: dict[str, str],
) -> str:
    key = _decode_shared_key(access_key, "Azure Storage", "access_key")
    string_to_sign = azure_storage_string_to_sign(method, url, headers, account)
    digest = hmac.new(
        key, string_to_sign.encode("utf-8"), hashlib.sha256
    ).digest()
    return base64.b64encode(digest).decode("ascii")


def azure_storage_authorization(
    account: str,
    access_key: str,
    method: str,
    url: str,
    headers: dict[str, str],
) -> str:
    signature = azure_storage_shared_key_signature(
        account, access_key, method, url, headers
    )
    return f"SharedKey {account}:{signature}"


def _storage_error_detail(response: httpx.Response) -> str:
    try:
        root = ET.fromstring(response.text)
    except (ET.ParseError, TypeError, ValueError):
        return (getattr(response, "text", "") or "").strip()[:300] or "no error body"
    code = _child_text(root, "Code")
    message = _child_text(root, "Message")
    detail = f"{code}: {message}".strip(": ")
    return detail or ((getattr(response, "text", "") or "").strip()[:300] or "no error body")


def _storage_error_code(response: httpx.Response) -> str:
    try:
        root = ET.fromstring(response.text)
    except (ET.ParseError, TypeError, ValueError):
        return ""
    return _child_text(root, "Code")


def _parse_container_list(xml_text: str) -> tuple[list[dict[str, Any]], str | None]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise make_connector_error(
            ConnectorErrorCode.PROVIDER_ERROR,
            f"Azure Storage list_containers returned unparseable XML: {exc}",
            retryable=True,
        ) from exc

    containers: list[dict[str, Any]] = []
    for element in _iter_named(root, "Container"):
        properties = _direct_child(element, "Properties")
        containers.append(
            {
                "name": _child_text(element, "Name"),
                "last_modified": _child_text(properties, "Last-Modified"),
                "etag": _child_text(properties, "Etag"),
                "lease_status": _child_text(properties, "LeaseStatus"),
                "lease_state": _child_text(properties, "LeaseState"),
                "lease_duration": _child_text(properties, "LeaseDuration"),
            }
        )
    return containers, (_child_text(root, "NextMarker") or None)


def _parse_blob_list(xml_text: str) -> tuple[list[dict[str, Any]], str | None]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise make_connector_error(
            ConnectorErrorCode.PROVIDER_ERROR,
            f"Azure Storage list_blobs returned unparseable XML: {exc}",
            retryable=True,
        ) from exc

    blobs: list[dict[str, Any]] = []
    for element in _iter_named(root, "Blob"):
        properties = _direct_child(element, "Properties")
        metadata_element = _direct_child(element, "Metadata")
        metadata = (
            {
                _local_name(child.tag): (child.text or "")
                for child in list(metadata_element)
            }
            if metadata_element is not None
            else {}
        )
        blobs.append(
            {
                "name": _child_text(element, "Name"),
                "size_bytes": _as_int_or_none(_child_text(properties, "Content-Length")),
                "content_type": _child_text(properties, "Content-Type"),
                "etag": _child_text(properties, "Etag"),
                "last_modified": _child_text(properties, "Last-Modified"),
                "blob_type": _child_text(properties, "BlobType"),
                "metadata": metadata,
            }
        )
    return blobs, (_child_text(root, "NextMarker") or None)


def _blob_body(payload: dict[str, Any]) -> tuple[bytes, str, str]:
    """Return ``(body, content_type, encoding)`` for an upload."""
    raw_base64 = payload.get("content_base64")
    if raw_base64 is None:
        raw_base64 = payload.get("contentBase64")
    if raw_base64 is not None:
        if not isinstance(raw_base64, str):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Azure Storage upload_blob 'content_base64' must be a string.",
                retryable=False,
            )
        try:
            body = base64.b64decode(raw_base64.encode("ascii"), validate=True)
        except (binascii.Error, UnicodeEncodeError, ValueError) as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Azure Storage upload_blob 'content_base64' must be valid base64.",
                retryable=False,
            ) from exc
        content_type = str(
            _pick(payload, "content_type", "contentType", default="") or ""
        ).strip() or "application/octet-stream"
        return body, content_type, "base64"

    content = payload.get("content")
    if content is None:
        content = payload.get("body")
    if content is None:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "Azure Storage upload_blob requires 'content' (UTF-8 text) or "
            "'content_base64' (binary).",
            retryable=False,
        )

    default_type = "application/octet-stream"
    if isinstance(content, (dict, list)):
        body = json.dumps(content, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        default_type = "application/json"
        encoding = "utf-8"
    elif isinstance(content, bytes):
        body = content
        encoding = "base64"
    elif isinstance(content, str):
        body = content.encode("utf-8")
        encoding = "utf-8"
    else:
        body = str(content).encode("utf-8")
        encoding = "utf-8"

    content_type = str(
        _pick(payload, "content_type", "contentType", default="") or ""
    ).strip() or default_type
    return body, content_type, encoding


def _metadata_headers(payload: dict[str, Any]) -> dict[str, str]:
    raw = _pick(payload, "metadata", default=None)
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "Azure Storage 'metadata' must be an object of name/value pairs.",
            retryable=False,
        )
    headers: dict[str, str] = {}
    for name, value in raw.items():
        header_suffix = str(name)
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", header_suffix):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Azure Storage metadata names must be valid identifiers "
                "(letters, digits, underscore; not starting with a digit).",
                retryable=False,
            )
        text = str(value)
        if "\r" in text or "\n" in text:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Azure Storage metadata values cannot contain newlines.",
                retryable=False,
            )
        headers[f"x-ms-meta-{header_suffix}"] = text
    return headers


class AzureStorageConnector(ConnectorSDK):
    """Azure Blob Storage connector with real Shared Key request signing."""

    connector_id = AZURE_STORAGE_KEY
    display_name = "Azure Storage"
    description = (
        "Create and list containers, and upload, download, delete, and list "
        "block blobs in Azure Blob Storage using Shared Key authentication."
    )
    category = "storage"
    version = CONNECTOR_VERSION

    def __init__(self) -> None:
        super().__init__(self.connector_id, self.display_name, self.description)
        self.credentials: dict[str, Any] = {}

    @property
    def node_types(self) -> list[str]:
        return [AZURE_STORAGE_KEY]

    async def connect(self, config: dict[str, Any]) -> bool:
        self.credentials = dict(config or {})
        try:
            normalise_storage_credentials(self.credentials)
        except ConnectorError:
            self.status = ConnectorStatus.ERROR
            return False
        self.status = ConnectorStatus.CONNECTED
        return True

    async def disconnect(self) -> None:
        self.credentials = {}
        self.status = ConnectorStatus.DISCONNECTED
        self._metadata.clear()

    def _resolve_credentials(self, context: dict[str, Any] | None) -> dict[str, str]:
        scoped = (((context or {}).get("credentials") or {}).get(AZURE_STORAGE_KEY))
        raw = scoped if isinstance(scoped, dict) and scoped else self.credentials
        return normalise_storage_credentials(raw or {})

    @staticmethod
    def _base_url(creds: dict[str, str]) -> str:
        return f"https://{creds['account']}.blob.{creds['endpoint_suffix']}"

    @staticmethod
    def _signed_headers(
        creds: dict[str, str],
        method: str,
        url: str,
        *,
        body_length: int | None = None,
        content_type: str = "",
        extra: dict[str, str] | None = None,
    ) -> dict[str, str]:
        headers: dict[str, str] = {
            "x-ms-date": _http_date(),
            "x-ms-version": STORAGE_API_VERSION,
            "Accept": "application/xml",
        }
        if extra:
            headers.update(extra)
        if content_type:
            headers["Content-Type"] = content_type
        if body_length is not None:
            headers["Content-Length"] = str(body_length)
        headers["Authorization"] = azure_storage_authorization(
            creds["account"], creds["access_key"], method, url, headers
        )
        return headers

    def _raise_for_status(self, response: httpx.Response, operation: str) -> None:
        status = response.status_code
        if status < 400:
            return
        if status == 401:
            code = ConnectorErrorCode.AUTH_FAILED
        elif status == 403:
            code = ConnectorErrorCode.FORBIDDEN
        elif status == 404:
            code = ConnectorErrorCode.NOT_FOUND
        elif status == 429:
            code = ConnectorErrorCode.RATE_LIMITED
        elif status >= 500:
            code = ConnectorErrorCode.UNAVAILABLE
        else:
            code = ConnectorErrorCode.BAD_REQUEST
        raise make_connector_error(
            code,
            f"Azure Storage {operation} failed with HTTP {status}: "
            f"{_storage_error_detail(response)}",
            retryable=status in (408, 429, 500, 502, 503, 504),
        )

    async def _create_container(
        self, creds: dict[str, str], payload: dict[str, Any], timeout: float
    ) -> dict[str, Any]:
        container = _validate_container_name(
            _require_text(
                payload, ("container", "container_name"), "container", self.display_name
            )
        )
        query = urlencode({"restype": "container"})
        url = f"{self._base_url(creds)}/{quote(container, safe='')}?{query}"
        extra: dict[str, str] = {}
        public_access = str(
            _pick(payload, "public_access", "publicAccess", default="") or ""
        ).strip().lower()
        if public_access:
            if public_access not in ("container", "blob"):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "Azure Storage 'public_access' must be 'container' or 'blob'.",
                    retryable=False,
                )
            extra["x-ms-blob-public-access"] = public_access
        headers = self._signed_headers(
            creds, "PUT", url, body_length=0, extra=extra
        )
        response = await _send_request(
            self.display_name, "PUT", url, headers, b"", timeout
        )
        if (
            response.status_code == 409
            and _storage_error_code(response) == "ContainerAlreadyExists"
        ):
            return {
                "success": True,
                "connector": AZURE_STORAGE_KEY,
                "operation": "create_container",
                "status_code": response.status_code,
                "container": container,
                "created": False,
                "exists": True,
                "detail": _storage_error_detail(response),
            }
        self._raise_for_status(response, "create_container")
        return {
            "success": True,
            "connector": AZURE_STORAGE_KEY,
            "operation": "create_container",
            "status_code": response.status_code,
            "container": container,
            "created": True,
            "exists": True,
            "etag": response.headers.get("ETag"),
            "last_modified": response.headers.get("Last-Modified"),
        }

    async def _list_containers(
        self, creds: dict[str, str], payload: dict[str, Any], timeout: float
    ) -> dict[str, Any]:
        query: dict[str, Any] = {"comp": "list"}
        prefix = str(_pick(payload, "prefix", default="") or "").strip()
        if prefix:
            query["prefix"] = prefix
        max_results = _pick(payload, "max_results", "maxResults", default=None)
        if max_results is not None:
            try:
                limit = int(str(max_results).strip())
            except (TypeError, ValueError) as exc:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "Azure Storage 'max_results' must be an integer between 1 and 5000.",
                    retryable=False,
                ) from exc
            if not 1 <= limit <= 5000:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "Azure Storage 'max_results' must be between 1 and 5000.",
                    retryable=False,
                )
            query["maxresults"] = str(limit)
        marker = str(_pick(payload, "marker", default="") or "").strip()
        if marker:
            query["marker"] = marker

        url = f"{self._base_url(creds)}/?{urlencode(query, doseq=True)}"
        headers = self._signed_headers(creds, "GET", url)
        response = await _send_request(
            self.display_name, "GET", url, headers, None, timeout
        )
        self._raise_for_status(response, "list_containers")
        containers, next_marker = _parse_container_list(response.text)
        return {
            "success": True,
            "connector": AZURE_STORAGE_KEY,
            "operation": "list_containers",
            "status_code": response.status_code,
            "containers": containers,
            "count": len(containers),
            "next_marker": next_marker,
            "prefix": prefix or None,
        }

    async def _upload_blob(
        self, creds: dict[str, str], payload: dict[str, Any], timeout: float
    ) -> dict[str, Any]:
        container = _validate_container_name(
            _require_text(
                payload, ("container", "container_name"), "container", self.display_name
            )
        )
        blob = _validate_blob_name(
            _require_text(payload, ("blob", "blob_name", "key"), "blob", self.display_name)
        )
        body, content_type, encoding = _blob_body(payload)
        url = (
            f"{self._base_url(creds)}/{quote(container, safe='')}/"
            f"{quote(blob, safe='/-_.~')}"
        )
        extra = {"x-ms-blob-type": "BlockBlob"}
        extra.update(_metadata_headers(payload))
        headers = self._signed_headers(
            creds,
            "PUT",
            url,
            body_length=len(body),
            content_type=content_type,
            extra=extra,
        )
        response = await _send_request(
            self.display_name, "PUT", url, headers, body, timeout
        )
        self._raise_for_status(response, "upload_blob")
        return {
            "success": True,
            "connector": AZURE_STORAGE_KEY,
            "operation": "upload_blob",
            "status_code": response.status_code,
            "status": "uploaded",
            "container": container,
            "blob": blob,
            "size_bytes": len(body),
            "content_type": content_type,
            "content_encoding": encoding,
            "etag": response.headers.get("ETag"),
            "last_modified": response.headers.get("Last-Modified"),
        }

    async def _download_blob(
        self, creds: dict[str, str], payload: dict[str, Any], timeout: float
    ) -> dict[str, Any]:
        container = _validate_container_name(
            _require_text(
                payload, ("container", "container_name"), "container", self.display_name
            )
        )
        blob = _validate_blob_name(
            _require_text(payload, ("blob", "blob_name", "key"), "blob", self.display_name)
        )
        url = (
            f"{self._base_url(creds)}/{quote(container, safe='')}/"
            f"{quote(blob, safe='/-_.~')}"
        )
        headers = self._signed_headers(creds, "GET", url)
        response = await _send_request(
            self.display_name, "GET", url, headers, None, timeout
        )
        self._raise_for_status(response, "download_blob")

        body = response.content or b""
        try:
            content = body.decode("utf-8")
            encoding = "utf-8"
        except UnicodeDecodeError:
            content = base64.b64encode(body).decode("ascii")
            encoding = "base64"
        metadata = {
            name.lower().removeprefix("x-ms-meta-"): value
            for name, value in response.headers.items()
            if name.lower().startswith("x-ms-meta-")
        }
        return {
            "success": True,
            "connector": AZURE_STORAGE_KEY,
            "operation": "download_blob",
            "status_code": response.status_code,
            "status": "downloaded",
            "container": container,
            "blob": blob,
            "size_bytes": len(body),
            "content_type": response.headers.get("Content-Type"),
            "content_encoding": encoding,
            "content": content,
            "etag": response.headers.get("ETag"),
            "last_modified": response.headers.get("Last-Modified"),
            "metadata": metadata,
        }

    async def _delete_blob(
        self, creds: dict[str, str], payload: dict[str, Any], timeout: float
    ) -> dict[str, Any]:
        container = _validate_container_name(
            _require_text(
                payload, ("container", "container_name"), "container", self.display_name
            )
        )
        blob = _validate_blob_name(
            _require_text(payload, ("blob", "blob_name", "key"), "blob", self.display_name)
        )
        url = (
            f"{self._base_url(creds)}/{quote(container, safe='')}/"
            f"{quote(blob, safe='/-_.~')}"
        )
        headers = self._signed_headers(creds, "DELETE", url)
        response = await _send_request(
            self.display_name, "DELETE", url, headers, None, timeout
        )
        self._raise_for_status(response, "delete_blob")
        return {
            "success": True,
            "connector": AZURE_STORAGE_KEY,
            "operation": "delete_blob",
            "status_code": response.status_code,
            "status": "deleted",
            "deleted": True,
            "container": container,
            "blob": blob,
        }

    async def _list_blobs(
        self, creds: dict[str, str], payload: dict[str, Any], timeout: float
    ) -> dict[str, Any]:
        container = _validate_container_name(
            _require_text(
                payload, ("container", "container_name"), "container", self.display_name
            )
        )
        query: dict[str, Any] = {
            "restype": "container",
            "comp": "list",
        }
        prefix = str(_pick(payload, "prefix", default="") or "")
        if prefix:
            query["prefix"] = prefix
        max_results = _pick(payload, "max_results", "maxResults", default=None)
        if max_results is not None:
            try:
                limit = int(str(max_results).strip())
            except (TypeError, ValueError) as exc:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "Azure Storage 'max_results' must be an integer between 1 and 5000.",
                    retryable=False,
                ) from exc
            if not 1 <= limit <= 5000:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "Azure Storage 'max_results' must be between 1 and 5000.",
                    retryable=False,
                )
            query["maxresults"] = str(limit)
        marker = str(_pick(payload, "marker", default="") or "").strip()
        if marker:
            query["marker"] = marker
        include_metadata = bool(_pick(payload, "include_metadata", "includeMetadata", default=False))
        if include_metadata:
            query["include"] = "metadata"

        url = (
            f"{self._base_url(creds)}/{quote(container, safe='')}"
            f"?{urlencode(query, doseq=True)}"
        )
        headers = self._signed_headers(creds, "GET", url)
        response = await _send_request(
            self.display_name, "GET", url, headers, None, timeout
        )
        self._raise_for_status(response, "list_blobs")
        blobs, next_marker = _parse_blob_list(response.text)
        return {
            "success": True,
            "connector": AZURE_STORAGE_KEY,
            "operation": "list_blobs",
            "status_code": response.status_code,
            "container": container,
            "blobs": blobs,
            "count": len(blobs),
            "next_marker": next_marker,
            "prefix": prefix or None,
        }

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        params = _operation_payload(payload)
        op = str(operation or params.get("operation") or "").strip().lower()
        if op not in _STORAGE_OPERATIONS:
            raise make_connector_error(
                ConnectorErrorCode.INVALID_OPERATION,
                f"Unsupported Azure Storage operation '{operation}'.",
                retryable=False,
            )
        creds = self._resolve_credentials(context)
        timeout = _timeout_seconds(params)
        if op == "create_container":
            return await self._create_container(creds, params, timeout)
        if op == "list_containers":
            return await self._list_containers(creds, params, timeout)
        if op == "upload_blob":
            return await self._upload_blob(creds, params, timeout)
        if op == "download_blob":
            return await self._download_blob(creds, params, timeout)
        if op == "delete_blob":
            return await self._delete_blob(creds, params, timeout)
        return await self._list_blobs(creds, params, timeout)

    async def op_health_check(self) -> ConnectorHealthCheck:
        try:
            creds = normalise_storage_credentials(self.credentials or {})
        except ConnectorError as exc:
            return ConnectorHealthCheck(healthy=False, message=str(exc))

        url = f"{self._base_url(creds)}/?{urlencode({'comp': 'list', 'maxresults': '1'})}"
        headers = self._signed_headers(creds, "GET", url)
        try:
            response = await _send_request(
                self.display_name, "GET", url, headers, None, 15.0
            )
        except ConnectorError as exc:
            return ConnectorHealthCheck(healthy=False, message=str(exc))
        if response.status_code >= 400:
            return ConnectorHealthCheck(
                healthy=False,
                message=(
                    f"Azure Storage list containers returned HTTP "
                    f"{response.status_code}."
                ),
            )
        return ConnectorHealthCheck(
            healthy=True,
            message="Azure Storage signed container list succeeded.",
        )


# ---------------------------------------------------------------------------
# Connector definitions
# ---------------------------------------------------------------------------


def _timeout_property() -> dict[str, Any]:
    return {
        "type": "number",
        "title": "Timeout (seconds)",
        "minimum": 1,
        "maximum": 300,
        "default": 30,
    }


def _operation(
    connector_key: str,
    key: str,
    display_name: str,
    description: str,
    properties: dict[str, Any],
    required: list[str],
    output_schema: dict[str, Any],
    *,
    retryable: bool,
    idempotency: str,
) -> ConnectorOperationV1:
    return ConnectorOperationV1(
        connector_key=connector_key,
        connector_version=CONNECTOR_VERSION,
        operation_key=key,
        operation_version=CONNECTOR_VERSION,
        display_name=display_name,
        description=description,
        input_schema={
            "type": "object",
            "properties": {**properties, "timeout_seconds": _timeout_property()},
            "required": required,
        },
        output_schema=output_schema,
        credential_require=connector_key,
        retryable=retryable,
        idempotency=idempotency,
        node_types=[connector_key],
    )


_DOCUMENT_OUTPUT = {
    "type": "object",
    "properties": {
        "success": {"type": "boolean"},
        "document": {"type": "object"},
    },
}


def _cosmos_db_operations() -> dict[str, ConnectorOperationV1]:
    connector_key = AZURE_COSMOS_DB_KEY
    document_property = {
        "type": "object",
        "title": "Document",
        "description": "JSON document body. The id property is required by Cosmos DB.",
    }
    partition_key_property = {
        "title": "Partition Key",
        "description": (
            "Optional partition key value (or list of values for a hierarchical "
            "partition key). Sent as x-ms-documentdb-partitionkey."
        ),
    }
    document_id_property = {
        "type": "string",
        "title": "Document ID",
        "description": "The document's id property, URL-encoded in the resource link.",
    }
    return {
        "create": _operation(
            connector_key,
            "create",
            "Create Document",
            "Create a JSON document in the configured Cosmos DB container.",
            {
                "document": document_property,
                "partition_key": partition_key_property,
            },
            ["document"],
            _DOCUMENT_OUTPUT,
            retryable=False,
            idempotency="non_idempotent",
        ),
        "read": _operation(
            connector_key,
            "read",
            "Read Document",
            "Read one document by id from the configured container.",
            {
                "document_id": document_id_property,
                "partition_key": partition_key_property,
            },
            ["document_id"],
            _DOCUMENT_OUTPUT,
            retryable=True,
            idempotency="idempotent",
        ),
        "update": _operation(
            connector_key,
            "update",
            "Update Document",
            "Replace a document by id; the id is supplied in the URL and body.",
            {
                "document_id": document_id_property,
                "document": document_property,
                "partition_key": partition_key_property,
            },
            ["document_id", "document"],
            _DOCUMENT_OUTPUT,
            retryable=True,
            idempotency="idempotent",
        ),
        "delete": _operation(
            connector_key,
            "delete",
            "Delete Document",
            "Delete one document by id from the configured container.",
            {
                "document_id": document_id_property,
                "partition_key": partition_key_property,
            },
            ["document_id"],
            {
                "type": "object",
                "properties": {
                    "success": {"type": "boolean"},
                    "deleted": {"type": "boolean"},
                    "document_id": {"type": "string"},
                },
            },
            retryable=True,
            idempotency="conditionally_idempotent",
        ),
        "query": _operation(
            connector_key,
            "query",
            "Query Documents",
            "Run a Cosmos DB SQL query against the configured container.",
            {
                "query": {
                    "type": "string",
                    "title": "SQL Query",
                    "description": "Cosmos DB SQL, for example SELECT * FROM c.",
                },
                "parameters": {
                    "type": "array",
                    "title": "Query Parameters",
                    "items": {"type": "object"},
                    "description": (
                        "List of {name, value} objects, or an object of "
                        "name-to-value bindings."
                    ),
                },
                "max_item_count": {
                    "type": "integer",
                    "title": "Max Item Count",
                    "default": 100,
                    "minimum": 1,
                    "maximum": 1000,
                },
                "continuation_token": {
                    "type": "string",
                    "title": "Continuation Token",
                },
                "partition_key": partition_key_property,
            },
            ["query"],
            {
                "type": "object",
                "properties": {
                    "success": {"type": "boolean"},
                    "documents": {"type": "array", "items": {"type": "object"}},
                    "count": {"type": "integer"},
                    "continuation_token": {"type": ["string", "null"]},
                },
            },
            retryable=True,
            idempotency="idempotent",
        ),
    }


def build_cosmos_db_definition() -> ConnectorDefinitionV1:
    return ConnectorDefinitionV1(
        connector_key=AZURE_COSMOS_DB_KEY,
        display_name="Azure Cosmos DB",
        description=(
            "Native Azure Cosmos DB SQL API document operations (create, read, "
            "update, delete, query) signed with the account master key against "
            "https://{account}.documents.azure.com."
        ),
        category="database",
        connector_version=CONNECTOR_VERSION,
        lifecycle_status=ConnectorLifecycle.BETA.value,
        operations=_cosmos_db_operations(),
        triggers={},
        credential_types={
            AZURE_COSMOS_DB_KEY: CredentialTypeV1(
                type_key=AZURE_COSMOS_DB_KEY,
                display_name="Azure Cosmos DB Shared Key Credentials",
                description=(
                    "Cosmos DB account name, master key, and the default database "
                    "and container. The account name selects the fixed "
                    "documents.azure.com endpoint; no endpoint_url is accepted."
                ),
                secret_fields=["master_key"],
                validation_schema={
                    "type": "object",
                    "properties": {
                        "account": {
                            "type": "string",
                            "title": "Account Name",
                            "description": (
                                "Account name only, as in "
                                "https://<account>.documents.azure.com."
                            ),
                        },
                        "master_key": {
                            "type": "string",
                            "title": "Master Key",
                            "format": "password",
                            "description": "Primary or secondary master key (base64).",
                        },
                        "database": {
                            "type": "string",
                            "title": "Database ID",
                        },
                        "container": {
                            "type": "string",
                            "title": "Container ID",
                            "description": "Collection (container) that holds the documents.",
                        },
                    },
                    "required": ["account", "master_key", "database", "container"],
                },
                encryption_required=True,
            )
        },
        metadata={
            "implementation": "native",
            "batch": "catalog_conversion_31",
            "protocol": "cosmos-db-rest",
            "signing": "master-key HMAC-SHA256",
            "endpoint": "https://{account}.documents.azure.com",
            "unsupported_operations": sorted(AZURE_COSMOS_DB_UNSUPPORTED_OPERATIONS),
        },
        icon="database",
    )


def _storage_operations() -> dict[str, ConnectorOperationV1]:
    connector_key = AZURE_STORAGE_KEY
    container_property = {
        "type": "string",
        "title": "Container",
        "description": "Azure Blob Storage container name.",
    }
    blob_property = {
        "type": "string",
        "title": "Blob Name",
        "description": "Blob name or virtual path inside the container.",
    }
    max_results_property = {
        "type": "integer",
        "title": "Max Results",
        "default": 100,
        "minimum": 1,
        "maximum": 5000,
    }
    marker_property = {"type": "string", "title": "Continuation Marker"}
    prefix_property = {"type": "string", "title": "Prefix"}
    return {
        "create_container": _operation(
            connector_key,
            "create_container",
            "Create Container",
            "Create a container in the configured storage account.",
            {
                "container": container_property,
                "public_access": {
                    "type": "string",
                    "title": "Public Access",
                    "enum": ["container", "blob"],
                    "description": "Omit for private access.",
                },
            },
            ["container"],
            {
                "type": "object",
                "properties": {
                    "success": {"type": "boolean"},
                    "container": {"type": "string"},
                    "created": {"type": "boolean"},
                    "exists": {"type": "boolean"},
                },
            },
            retryable=True,
            idempotency="conditionally_idempotent",
        ),
        "list_containers": _operation(
            connector_key,
            "list_containers",
            "List Containers",
            "List containers in the storage account with marker pagination.",
            {
                "prefix": prefix_property,
                "max_results": max_results_property,
                "marker": marker_property,
            },
            [],
            {
                "type": "object",
                "properties": {
                    "success": {"type": "boolean"},
                    "containers": {"type": "array", "items": {"type": "object"}},
                    "count": {"type": "integer"},
                    "next_marker": {"type": ["string", "null"]},
                },
            },
            retryable=True,
            idempotency="idempotent",
        ),
        "upload_blob": _operation(
            connector_key,
            "upload_blob",
            "Upload Blob",
            "Upload a single-shot block blob from UTF-8 text or base64 binary content.",
            {
                "container": container_property,
                "blob": blob_property,
                "content": {
                    "type": "string",
                    "title": "Text Content",
                    "description": "UTF-8 text payload.",
                },
                "content_base64": {
                    "type": "string",
                    "title": "Base64 Content",
                    "description": "Base64-encoded binary payload.",
                },
                "content_type": {
                    "type": "string",
                    "title": "Content Type",
                    "default": "application/octet-stream",
                },
                "metadata": {
                    "type": "object",
                    "title": "Metadata",
                    "description": "Custom x-ms-meta-* name/value pairs.",
                },
            },
            ["container", "blob"],
            {
                "type": "object",
                "properties": {
                    "success": {"type": "boolean"},
                    "status": {"type": "string"},
                    "container": {"type": "string"},
                    "blob": {"type": "string"},
                    "size_bytes": {"type": "integer"},
                    "etag": {"type": ["string", "null"]},
                },
            },
            retryable=True,
            idempotency="idempotent",
        ),
        "download_blob": _operation(
            connector_key,
            "download_blob",
            "Download Blob",
            "Download a blob; binary content is returned as base64.",
            {
                "container": container_property,
                "blob": blob_property,
            },
            ["container", "blob"],
            {
                "type": "object",
                "properties": {
                    "success": {"type": "boolean"},
                    "status": {"type": "string"},
                    "content": {"type": "string"},
                    "content_encoding": {"type": "string"},
                    "size_bytes": {"type": "integer"},
                    "metadata": {"type": "object"},
                },
            },
            retryable=True,
            idempotency="idempotent",
        ),
        "delete_blob": _operation(
            connector_key,
            "delete_blob",
            "Delete Blob",
            "Delete one blob from a container.",
            {
                "container": container_property,
                "blob": blob_property,
            },
            ["container", "blob"],
            {
                "type": "object",
                "properties": {
                    "success": {"type": "boolean"},
                    "deleted": {"type": "boolean"},
                    "container": {"type": "string"},
                    "blob": {"type": "string"},
                },
            },
            retryable=True,
            idempotency="conditionally_idempotent",
        ),
        "list_blobs": _operation(
            connector_key,
            "list_blobs",
            "List Blobs",
            "List blobs in a container with prefix and marker pagination.",
            {
                "container": container_property,
                "prefix": prefix_property,
                "max_results": max_results_property,
                "marker": marker_property,
                "include_metadata": {
                    "type": "boolean",
                    "title": "Include Metadata",
                    "default": False,
                },
            },
            ["container"],
            {
                "type": "object",
                "properties": {
                    "success": {"type": "boolean"},
                    "blobs": {"type": "array", "items": {"type": "object"}},
                    "count": {"type": "integer"},
                    "next_marker": {"type": ["string", "null"]},
                },
            },
            retryable=True,
            idempotency="idempotent",
        ),
    }


def build_azure_storage_definition() -> ConnectorDefinitionV1:
    return ConnectorDefinitionV1(
        connector_key=AZURE_STORAGE_KEY,
        display_name="Azure Storage",
        description=(
            "Native Azure Blob Storage container and block-blob operations signed "
            "with Shared Key HMAC-SHA256 against "
            "https://{account}.blob.{endpoint_suffix}."
        ),
        category="storage",
        connector_version=CONNECTOR_VERSION,
        lifecycle_status=ConnectorLifecycle.BETA.value,
        operations=_storage_operations(),
        triggers={},
        credential_types={
            AZURE_STORAGE_KEY: CredentialTypeV1(
                type_key=AZURE_STORAGE_KEY,
                display_name="Azure Storage Shared Key Credentials",
                description=(
                    "Storage account name, account access key, and an optional "
                    "closed-set Azure cloud endpoint suffix. Arbitrary endpoint "
                    "URLs are not accepted."
                ),
                secret_fields=["access_key"],
                validation_schema={
                    "type": "object",
                    "properties": {
                        "account": {
                            "type": "string",
                            "title": "Storage Account Name",
                            "description": (
                                "Account name only, as in "
                                "https://<account>.blob.core.windows.net."
                            ),
                        },
                        "access_key": {
                            "type": "string",
                            "title": "Access Key",
                            "format": "password",
                            "description": "Storage account shared access key (base64).",
                        },
                        "endpoint_suffix": {
                            "type": "string",
                            "title": "Endpoint Suffix",
                            "default": _DEFAULT_STORAGE_SUFFIX,
                            "enum": sorted(_STORAGE_SUFFIXES),
                            "description": (
                                "Azure cloud DNS suffix; only the documented public "
                                "and sovereign-cloud suffixes are allowed."
                            ),
                        },
                    },
                    "required": ["account", "access_key"],
                },
                encryption_required=True,
            )
        },
        metadata={
            "implementation": "native",
            "batch": "catalog_conversion_31",
            "protocol": "azure-blob-rest",
            "signing": "SharedKey HMAC-SHA256",
            "endpoint": "https://{account}.blob.{endpoint_suffix}",
            "allowed_endpoint_suffixes": sorted(_STORAGE_SUFFIXES),
            "unsupported_operations": sorted(AZURE_STORAGE_UNSUPPORTED_OPERATIONS),
            "unsupported_protocols": sorted(AZURE_STORAGE_UNSUPPORTED_PROTOCOLS),
        },
        icon="storage",
    )


__all__ = [
    "AZURE_COSMOS_DB_KEY",
    "AZURE_STORAGE_KEY",
    "AZURE_COSMOS_DB_UNSUPPORTED_OPERATIONS",
    "AZURE_STORAGE_UNSUPPORTED_OPERATIONS",
    "AZURE_STORAGE_UNSUPPORTED_PROTOCOLS",
    "COSMOS_API_VERSION",
    "STORAGE_API_VERSION",
    "CosmosDbConnector",
    "AzureStorageConnector",
    "build_cosmos_db_definition",
    "build_azure_storage_definition",
    "normalise_cosmos_db_credentials",
    "normalise_storage_credentials",
    "cosmos_string_to_sign",
    "cosmos_shared_key_signature",
    "cosmos_authorization",
    "azure_storage_canonicalized_headers",
    "azure_storage_canonicalized_resource",
    "azure_storage_string_to_sign",
    "azure_storage_shared_key_signature",
    "azure_storage_authorization",
]
