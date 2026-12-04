"""Protocol-aware native connector helpers for catalog conversion batch 29.

The shared :mod:`app.connectors.vendor_rest` connector is deliberately limited
to static header/basic/bearer authentication and JSON or form bodies. This
module adds the protocol primitives needed by vendors whose APIs require
multipart uploads, session login, WebDAV/OCS methods, JSON-2 calls, or a
per-request HMAC signature.

Every connector here still uses a fixed or host-templated vendor base URL and
an explicit operation map. There is no caller-supplied endpoint URL.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlencode

import httpx
from pydantic import BaseModel, Field

from app.connectors import (
    ConnectorDefinitionV1,
    ConnectorError,
    ConnectorErrorCode,
    ConnectorLifecycle,
    ConnectorOperationV1,
    ConnectorSDK,
    CredentialTypeV1,
    make_connector_error,
)


_HOST_RE = re.compile(
    r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,251}[A-Za-z0-9])?"
    r"(?::[0-9]{1,5})?"
)
_MODEL_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")

_UNSET = object()


# ----------------------------------------------------------------------
# Operation / spec metadata
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class ProtocolOperation:
    """Explicit operation map entry for a protocol-aware connector."""

    key: str
    display_name: str
    method: str
    path: str = ""
    requires: tuple[str, ...] = ()
    retryable: bool = True
    idempotency: str = "idempotent"
    description: str = ""
    # "rest" for normal JSON calls, "webdav" / "ocs" for Nextcloud.
    transport: str = "rest"
    # "json", "form", "multipart", "xml", or "none".
    body_format: str = "json"


@dataclass(frozen=True)
class ProtocolSpec:
    """Vendor-level metadata shared by a connector and its definition."""

    key: str
    display_name: str
    description: str
    category: str
    base_url: str
    credential_fields: tuple[str, ...]
    operations: dict[str, ProtocolOperation]
    extra_required: tuple[str, ...] = ()
    input_properties: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


class ProtocolExecuteParams(BaseModel):
    """Common payload accepted by every batch 29 connector operation."""

    operation: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    query: dict[str, Any] = Field(default_factory=dict)
    body: dict[str, Any] | None = None
    timeout_seconds: float = Field(default=30.0, ge=1.0, le=300.0)
    # Mindee multipart upload input.
    file_base64: str = ""
    file_name: str = ""
    mime_type: str = "application/octet-stream"


# ----------------------------------------------------------------------
# Base connector
# ----------------------------------------------------------------------


class ProtocolConnector(ConnectorSDK):
    """Base class for connectors that need a non-VendorREST wire protocol."""

    implementation_kind = "native"

    def __init__(self, spec: ProtocolSpec) -> None:
        self.spec = spec
        super().__init__(spec.key, spec.display_name, spec.description)
        self.version = "1.0.0"
        self.category = spec.category

    @property
    def node_types(self) -> list[str]:
        return [self.spec.key]

    async def connect(self, config: dict[str, Any]) -> bool:
        required = tuple(self.spec.credential_fields)
        configured = bool(required) and all(
            str(config.get(name) or "").strip() for name in required
        )
        self.status = "connected" if configured else "initialized"
        return self.status == "connected"

    async def disconnect(self) -> None:
        self.status = "disconnected"
        self._metadata.clear()

    # -- payload / credentials -----------------------------------------

    def _parse_payload(self, payload: dict[str, Any]) -> ProtocolExecuteParams:
        raw = payload or {}
        for container in (
            raw,
            raw.get("params"),
            raw.get("query"),
            raw.get("body"),
        ):
            if isinstance(container, dict) and "endpoint_url" in container:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"{self.display_name} uses fixed vendor endpoints; "
                    "endpoint_url is not supported.",
                    retryable=False,
                )
        try:
            return ProtocolExecuteParams.model_validate(raw)
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Invalid {self.display_name} payload: {exc}",
                retryable=False,
            ) from exc

    def _select_operation(
        self, operation: str, parsed: ProtocolExecuteParams
    ) -> ProtocolOperation:
        op_key = (operation or parsed.operation or "").lower()
        op = self.spec.operations.get(op_key)
        if op is None:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{self.display_name} operation '{op_key}' is not supported.",
                retryable=False,
            )
        self._ensure_required(op, parsed)
        return op

    @staticmethod
    def _ensure_required(
        op: ProtocolOperation, parsed: ProtocolExecuteParams
    ) -> None:
        """Reject missing operation fields before any request is built.

        Required values may arrive in params, query, body, or the dedicated
        file fields (Mindee). Checking here also prevents an empty Nextcloud
        path from ever reaching the WebDAV root.
        """
        missing: list[str] = []
        for name in op.requires:
            candidates = (
                parsed.params.get(name),
                parsed.query.get(name),
                (parsed.body or {}).get(name),
                getattr(parsed, name, None),
            )
            if all(value in (None, "") for value in candidates):
                missing.append(name)
        if missing:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{op.display_name} requires: {', '.join(sorted(set(missing)))}.",
                retryable=False,
            )

    def _credentials(self, context: dict[str, Any] | None) -> dict[str, Any]:
        if not context:
            return {}
        credentials = context.get("credentials")
        if not isinstance(credentials, dict):
            return {}
        selected = credentials.get(self.spec.key)
        return selected if isinstance(selected, dict) else {}

    def _require_credential(
        self, credentials: dict[str, Any], name: str, *, strip: bool = True
    ) -> str:
        raw = credentials.get(name)
        value = str(raw if raw is not None else "")
        if strip:
            value = value.strip()
        if not value:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                f"{self.display_name} requires the '{name}' credential.",
                retryable=False,
            )
        return value

    # -- formatting / validation ---------------------------------------

    def _format(
        self,
        template: str,
        params: dict[str, Any],
        credentials: dict[str, Any],
        *,
        validate_host: bool = False,
        encode_path: bool = False,
    ) -> str:
        values = {**credentials, **params}
        placeholders = _PLACEHOLDER_RE.findall(template)
        missing = [
            name
            for name in self.spec.extra_required
            if values.get(name) in (None, "")
        ]
        missing += [
            name
            for name in placeholders
            if values.get(name) in (None, "")
        ]
        if missing:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{self.display_name} requires: {', '.join(sorted(set(missing)))}.",
                retryable=False,
            )

        if validate_host and "://" in template:
            host_template = template.split("://", 1)[1].split("/", 1)[0]
            for name in _PLACEHOLDER_RE.findall(host_template):
                self._validate_host(str(values.get(name) or "").strip())

        formatted_values = dict(values)
        if encode_path:
            for name in placeholders:
                raw_value = str(values[name])
                if any(
                    segment in {".", ".."}
                    for segment in raw_value.replace("\\", "/").split("/")
                ):
                    raise make_connector_error(
                        ConnectorErrorCode.BAD_REQUEST,
                        f"{self.display_name} has an unsafe path value for '{name}'.",
                        retryable=False,
                    )
                formatted_values[name] = quote(raw_value, safe="")
        try:
            result = template.format(**formatted_values)
        except (KeyError, IndexError, ValueError) as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{self.display_name} could not build the request path.",
                retryable=False,
            ) from exc

        # A host template is data, never a user-controlled base URL. Even
        # after formatting, reject schemes embedded in a host placeholder.
        if validate_host and "://" in result:
            host = result.split("://", 1)[1].split("/", 1)[0]
            self._validate_host(host)
        return result

    @staticmethod
    def _validate_host(host: str) -> None:
        if not _HOST_RE.fullmatch(host):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Invalid host value; use a DNS name or IP address without a scheme.",
                retryable=False,
            )

    @staticmethod
    def _basic_auth(username: str, password: str) -> str:
        token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
        return f"Basic {token}"

    @staticmethod
    def _decode_base64(value: str, field_name: str) -> bytes:
        text = "".join(str(value or "").split())
        if text.startswith("data:") and "," in text:
            text = text.split(",", 1)[1]
        if not text:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{field_name} is required.",
                retryable=False,
            )
        try:
            return base64.b64decode(text, validate=True)
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{field_name} must be valid base64.",
                retryable=False,
            ) from exc

    # -- HTTP ----------------------------------------------------------

    async def _request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        data: Any = None,
        files: Any = None,
        timeout: float = 30.0,
    ) -> httpx.Response:
        safe_headers = headers or {}
        for name, value in safe_headers.items():
            if (
                not name
                or "\r" in name
                or "\n" in name
                or "\r" in str(value)
                or "\n" in str(value)
            ):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"{self.display_name} produced an invalid HTTP header.",
                    retryable=False,
                )
        try:
            from app.security.safe_http_client import get_safe_http_client

            client = get_safe_http_client()
            return await client.request(
                method,
                url,
                headers=safe_headers,
                params=params,
                json=json_body,
                data=data,
                files=files,
                timeout=timeout,
            )
        except httpx.TimeoutException as exc:
            raise make_connector_error(
                ConnectorErrorCode.TIMEOUT,
                f"{self.display_name} request timed out.",
                retryable=True,
            ) from exc
        except ConnectorError:
            raise
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.PROVIDER_ERROR,
                f"{self.display_name} request failed: {exc}",
                retryable=True,
            ) from exc

    def _check_status(self, response: httpx.Response, operation: str) -> None:
        status = int(getattr(response, "status_code", 0) or 0)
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

        retry_after = None
        raw_retry = None
        try:
            raw_retry = response.headers.get("Retry-After")
        except (AttributeError, TypeError):
            raw_retry = None
        if raw_retry:
            try:
                parsed = float(raw_retry)
            except (TypeError, ValueError, OverflowError):
                parsed = None
            if parsed is not None and math.isfinite(parsed) and parsed >= 0:
                retry_after = parsed

        body = str(getattr(response, "text", "") or "")
        raise make_connector_error(
            code,
            f"{self.display_name} {operation} returned HTTP {status}: {body[:200]}",
            retryable=status in (429, 500, 502, 503, 504),
            retry_after=retry_after,
        )

    @staticmethod
    def _json_body(response: httpx.Response) -> Any:
        try:
            return response.json()
        except Exception:
            return None

    def _response_data(self, response: httpx.Response) -> Any:
        parsed = self._json_body(response)
        if parsed is not None:
            return parsed
        return {"text": str(getattr(response, "text", "") or "")}

    def _success(
        self,
        operation: ProtocolOperation,
        response: httpx.Response,
        *,
        data: Any = _UNSET,
    ) -> dict[str, Any]:
        return {
            "success": True,
            "connector": self.spec.key,
            "operation": operation.key,
            "status_code": int(getattr(response, "status_code", 0) or 0),
            "data": self._response_data(response) if data is _UNSET else data,
        }


# ----------------------------------------------------------------------
# Mindee: multipart document prediction
# ----------------------------------------------------------------------


class MindeeConnector(ProtocolConnector):
    """Mindee v1 product endpoints with multipart document uploads."""

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        parsed = self._parse_payload(payload)
        op = self._select_operation(operation, parsed)
        credentials = self._credentials(context)
        api_key = self._require_credential(credentials, "api_key")

        source = {**parsed.params, **(parsed.body or {})}
        raw_file = (
            parsed.file_base64
            or str(source.get("file_base64") or "")
            or str(source.get("document_base64") or "")
            or str(source.get("document") or "")
        )
        file_name = (
            parsed.file_name
            or str(source.get("file_name") or "")
            or str(source.get("filename") or "")
        ).strip()
        if not file_name:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{self.display_name} requires file_name for the multipart upload.",
                retryable=False,
            )
        content = self._decode_base64(raw_file, "file_base64")
        mime_type = (
            parsed.mime_type
            if parsed.mime_type and parsed.mime_type != "application/octet-stream"
            else str(source.get("mime_type") or "application/octet-stream")
        )

        base = self._format(
            self.spec.base_url, parsed.params, credentials, validate_host=True
        ).rstrip("/")
        path = self._format(op.path, parsed.params, credentials, encode_path=True)
        headers = {
            "Accept": "application/json",
            "Authorization": f"Token {api_key}",
        }
        response = await self._request(
            op.method,
            f"{base}{path}",
            headers=headers,
            files={"document": (file_name, content, mime_type)},
            timeout=parsed.timeout_seconds,
        )
        self._check_status(response, op.display_name)
        return self._success(op, response)


# ----------------------------------------------------------------------
# FileMaker Data API: session login + bearer token
# ----------------------------------------------------------------------


class FileMakerConnector(ProtocolConnector):
    """FileMaker Data API v1 session and record operations."""

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        parsed = self._parse_payload(payload)
        op = self._select_operation(operation, parsed)
        credentials = self._credentials(context)
        username = self._require_credential(credentials, "username")
        password = self._require_credential(credentials, "password", strip=False)

        database = str(
            parsed.params.get("database") or credentials.get("database") or ""
        ).strip()
        if not database:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{self.display_name} requires database.",
                retryable=False,
            )
        base = self._format(
            self.spec.base_url,
            {**parsed.params, "database": quote(database, safe="")},
            credentials,
            validate_host=True,
        ).rstrip("/")
        token = await self._login(base, username, password, parsed.timeout_seconds)
        try:
            path = self._format(
                op.path, parsed.params, credentials, encode_path=True
            )
            headers = {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token}",
            }
            body: dict[str, Any] | None = None
            if op.method in {"POST", "PATCH"}:
                if not isinstance(parsed.body, dict) or not isinstance(
                    parsed.body.get("fieldData"), dict
                ):
                    raise make_connector_error(
                        ConnectorErrorCode.BAD_REQUEST,
                        f"{self.display_name} {op.display_name} requires a body "
                        "with a fieldData object.",
                        retryable=False,
                    )
                body = dict(parsed.body)

            response = await self._request(
                op.method,
                f"{base}{path}",
                headers=headers,
                params=parsed.query or None,
                json_body=body,
                timeout=parsed.timeout_seconds,
            )
            self._check_status(response, op.display_name)
            return self._success(op, response)
        finally:
            await self._logout(base, token, parsed.timeout_seconds)

    async def _login(
        self, base: str, username: str, password: str, timeout: float
    ) -> str:
        response = await self._request(
            "POST",
            f"{base}/sessions",
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": self._basic_auth(username, password),
            },
            json_body={},
            timeout=timeout,
        )
        self._check_status(response, "session login")
        data = self._json_body(response)
        token = ""
        if isinstance(data, dict):
            inner = data.get("response")
            if isinstance(inner, dict):
                token = str(inner.get("token") or "").strip()
        if not token:
            try:
                token = str(response.headers.get("X-FM-Data-Access-Token") or "").strip()
            except (AttributeError, TypeError):
                token = ""
        if not token:
            raise make_connector_error(
                ConnectorErrorCode.PROVIDER_ERROR,
                f"{self.display_name} login response did not include a session token.",
                retryable=False,
            )
        return token

    async def _logout(self, base: str, token: str, timeout: float) -> None:
        """Release the FileMaker session; cleanup failures are non-fatal."""
        try:
            await self._request(
                "DELETE",
                f"{base}/sessions/{quote(token, safe='')}",
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {token}",
                },
                timeout=min(timeout, 10.0),
            )
        except ConnectorError:
            return


# ----------------------------------------------------------------------
# Nextcloud: WebDAV + OCS
# ----------------------------------------------------------------------


_PROPFIND_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns" '
    'xmlns:nc="http://nextcloud.org/ns">'
    "<d:prop>"
    "<d:getlastmodified/>"
    "<d:getcontentlength/>"
    "<d:getcontenttype/>"
    "<d:getetag/>"
    "<d:resourcetype/>"
    "<oc:fileid/>"
    "<oc:permissions/>"
    "<oc:size/>"
    "<nc:has-preview/>"
    "</d:prop>"
    "</d:propfind>"
)

_DAV_NS = "DAV:"
_OC_NS = "http://owncloud.org/ns"
_NC_NS = "http://nextcloud.org/ns"


class NextcloudConnector(ProtocolConnector):
    """Nextcloud WebDAV file/folder operations and OCS share/user calls."""

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        parsed = self._parse_payload(payload)
        op = self._select_operation(operation, parsed)
        credentials = self._credentials(context)
        username = self._require_credential(credentials, "username")
        password = self._require_credential(credentials, "password", strip=False)
        if username in {".", ".."} or "/" in username or "\\" in username:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{self.display_name} has an invalid username for the WebDAV path.",
                retryable=False,
            )

        host_base = self._format(
            "https://{host}", parsed.params, credentials, validate_host=True
        ).rstrip("/")
        dav_base = self._format(
            self.spec.base_url,
            {**parsed.params, "username": quote(username, safe="")},
            credentials,
            validate_host=True,
        ).rstrip("/")
        headers = {
            "Accept": "application/json",
            "Authorization": self._basic_auth(username, password),
        }

        if op.transport == "webdav":
            return await self._execute_webdav(
                op, parsed, credentials, dav_base, headers
            )
        if op.transport == "ocs":
            return await self._execute_ocs(
                op, parsed, credentials, host_base, headers
            )
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            f"{self.display_name} operation '{op.key}' has no supported transport.",
            retryable=False,
        )

    async def _execute_webdav(
        self,
        op: ProtocolOperation,
        parsed: ProtocolExecuteParams,
        credentials: dict[str, Any],
        dav_base: str,
        headers: dict[str, str],
    ) -> dict[str, Any]:
        path_value = str(parsed.params.get("path") or "")
        url = self._dav_url(dav_base, path_value)

        body: Any = None
        if op.key in {"list_folder", "get_file_info"}:
            headers["Content-Type"] = "application/xml; charset=utf-8"
            headers["Depth"] = "1" if op.key == "list_folder" else "0"
            body = _PROPFIND_XML.encode("utf-8")
        elif op.method in {"MOVE", "COPY"}:
            to_path = str(parsed.params.get("to_path") or "").strip()
            if not to_path:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"{self.display_name} {op.display_name} requires to_path.",
                    retryable=False,
                )
            headers["Destination"] = self._dav_url(dav_base, to_path)
            headers["Overwrite"] = "T"

        response = await self._request(
            op.method,
            url,
            headers=headers,
            data=body,
            timeout=parsed.timeout_seconds,
        )
        self._check_status(response, op.display_name)

        data: Any = _UNSET
        if op.key in {"list_folder", "get_file_info"}:
            entries = self._parse_propfind(response)
            if entries is not None:
                data = {"entries": entries}
        return self._success(op, response, data=data)

    async def _execute_ocs(
        self,
        op: ProtocolOperation,
        parsed: ProtocolExecuteParams,
        credentials: dict[str, Any],
        host_base: str,
        headers: dict[str, str],
    ) -> dict[str, Any]:
        path = self._format(op.path, parsed.params, credentials, encode_path=True)
        url = f"{host_base}/ocs/v2.php{path}"
        query = {"format": "json", **parsed.query}
        headers["OCS-APIRequest"] = "true"
        headers["Accept"] = "application/json"

        form: dict[str, Any] | None = None
        if op.method in {"POST", "PUT", "PATCH"}:
            form_source = parsed.body
            if not form_source:
                form_source = {
                    key: value
                    for key, value in parsed.params.items()
                    if key not in self.spec.extra_required and key != "host"
                }
            if not isinstance(form_source, dict) or not form_source:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"{self.display_name} {op.display_name} requires a form body.",
                    retryable=False,
                )
            form = dict(form_source)
            self._validate_ocs_form(op, form)
            headers["Content-Type"] = "application/x-www-form-urlencoded"

        response = await self._request(
            op.method,
            url,
            headers=headers,
            params=query,
            data=form,
            timeout=parsed.timeout_seconds,
        )
        self._check_status(response, op.display_name)
        return self._success(op, response)

    def _validate_ocs_form(
        self, op: ProtocolOperation, form: dict[str, Any]
    ) -> None:
        if op.key == "create_share":
            missing = [
                name for name in ("path", "shareType") if form.get(name) in (None, "")
            ]
            if missing:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"{self.display_name} create share requires: {', '.join(missing)}.",
                    retryable=False,
                )
            share_type = str(form.get("shareType"))
            if share_type in {"0", "1", "4", "7", "10"} and not form.get("shareWith"):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"{self.display_name} create share requires shareWith for "
                    f"shareType {share_type}.",
                    retryable=False,
                )
        elif op.key == "create_user":
            missing = [
                name for name in ("userid", "password") if form.get(name) in (None, "")
            ]
            if missing:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"{self.display_name} create user requires: {', '.join(missing)}.",
                    retryable=False,
                )

    @staticmethod
    def _dav_url(base: str, path: str) -> str:
        cleaned = str(path or "").strip().strip("/")
        if not cleaned:
            return base.rstrip("/") + "/"
        parts = cleaned.split("/")
        if any(part in {".", ".."} for part in parts):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Nextcloud path must not contain '.' or '..' segments.",
                retryable=False,
            )
        encoded = "/".join(quote(part, safe="") for part in parts)
        return f"{base.rstrip('/')}/{encoded}"

    @staticmethod
    def _parse_propfind(response: httpx.Response) -> list[dict[str, Any]] | None:
        text = str(getattr(response, "text", "") or "")
        if not text.strip():
            return None
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            return None

        entries: list[dict[str, Any]] = []
        for item in root.findall(f"{{{_DAV_NS}}}response"):
            href = item.findtext(f"{{{_DAV_NS}}}href") or ""
            prop: ET.Element | None = None
            for propstat in item.findall(f"{{{_DAV_NS}}}propstat"):
                candidate = propstat.find(f"{{{_DAV_NS}}}prop")
                if candidate is not None:
                    prop = candidate
                    break
            entry: dict[str, Any] = {"href": href}
            if prop is not None:
                for tag, key in (
                    ("getlastmodified", "last_modified"),
                    ("getcontentlength", "content_length"),
                    ("getcontenttype", "content_type"),
                    ("getetag", "etag"),
                ):
                    value = prop.findtext(f"{{{_DAV_NS}}}{tag}")
                    if value is not None:
                        entry[key] = value
                size = prop.findtext(f"{{{_OC_NS}}}size")
                if size is not None:
                    entry["size"] = size
                file_id = prop.findtext(f"{{{_OC_NS}}}fileid")
                if file_id is not None:
                    entry["file_id"] = file_id
                permissions = prop.findtext(f"{{{_OC_NS}}}permissions")
                if permissions is not None:
                    entry["permissions"] = permissions
                preview = prop.findtext(f"{{{_NC_NS}}}has-preview")
                if preview is not None:
                    entry["has_preview"] = preview.lower() == "true"
                resource_type = prop.find(f"{{{_DAV_NS}}}resourcetype")
                if resource_type is not None:
                    entry["is_collection"] = (
                        resource_type.find(f"{{{_DAV_NS}}}collection") is not None
                    )
            entries.append(entry)
        return entries


# ----------------------------------------------------------------------
# Odoo: JSON-2 API
# ----------------------------------------------------------------------


class OdooConnector(ProtocolConnector):
    """Odoo 19+ JSON-2 model methods with bearer API key auth."""

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        parsed = self._parse_payload(payload)
        op = self._select_operation(operation, parsed)
        credentials = self._credentials(context)
        api_key = self._require_credential(credentials, "api_key")

        model = str(parsed.params.get("model") or "").strip()
        if not model or not _MODEL_RE.fullmatch(model):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{self.display_name} requires a valid technical model name.",
                retryable=False,
            )

        database = str(
            parsed.params.get("database") or credentials.get("database") or ""
        ).strip()
        if not database:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{self.display_name} requires database.",
                retryable=False,
            )

        body = parsed.body
        if body is None:
            body = {
                key: value
                for key, value in parsed.params.items()
                if key not in {"model", "host", "database"}
            }
        if not isinstance(body, dict):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{self.display_name} requires a JSON object body.",
                retryable=False,
            )
        self._validate_body(op, body)

        base = self._format(
            self.spec.base_url, parsed.params, credentials, validate_host=True
        ).rstrip("/")
        path = self._format(op.path, parsed.params, credentials, encode_path=True)
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"bearer {api_key}",
            "X-Odoo-Database": database,
        }
        response = await self._request(
            op.method,
            f"{base}{path}",
            headers=headers,
            json_body=body,
            timeout=parsed.timeout_seconds,
        )
        self._check_status(response, op.display_name)
        return self._success(op, response)

    @staticmethod
    def _validate_body(op: ProtocolOperation, body: dict[str, Any]) -> None:
        if op.key == "create":
            if not isinstance(body.get("vals_list"), list) or not body["vals_list"]:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "Odoo create requires a non-empty vals_list array.",
                    retryable=False,
                )
        elif op.key == "read":
            if not isinstance(body.get("ids"), list) or not body["ids"]:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "Odoo read requires a non-empty ids array.",
                    retryable=False,
                )
        elif op.key == "update":
            if not isinstance(body.get("ids"), list) or not body["ids"]:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "Odoo update requires a non-empty ids array.",
                    retryable=False,
                )
            if not isinstance(body.get("vals"), dict) or not body["vals"]:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "Odoo update requires a non-empty vals object.",
                    retryable=False,
                )
        elif op.key == "delete":
            if not isinstance(body.get("ids"), list) or not body["ids"]:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "Odoo delete requires a non-empty ids array.",
                    retryable=False,
                )


# ----------------------------------------------------------------------
# Unleashed Software: HMAC-signed query string
# ----------------------------------------------------------------------


class UnleashedConnector(ProtocolConnector):
    """Unleashed API calls signed with HMAC-SHA256 over the query string."""

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        parsed = self._parse_payload(payload)
        op = self._select_operation(operation, parsed)
        credentials = self._credentials(context)
        api_id = self._require_credential(credentials, "api_id")
        api_key = self._require_credential(credentials, "api_key", strip=False)
        client_type = str(
            credentials.get("client_type") or "flowsmith/connector"
        ).strip() or "flowsmith/connector"

        query_pairs: list[tuple[str, Any]] = []
        for source in (parsed.query, parsed.params):
            for key, value in source.items():
                if value is None:
                    continue
                if isinstance(value, bool):
                    query_pairs.append((key, "true" if value else "false"))
                elif isinstance(value, (list, tuple)):
                    for item in value:
                        if isinstance(item, bool):
                            item = "true" if item else "false"
                        query_pairs.append((key, item))
                else:
                    query_pairs.append((key, value))
        query_string = urlencode(query_pairs, doseq=True)
        signature = self._signature(api_key, query_string)

        base = self._format(
            self.spec.base_url, parsed.params, credentials, validate_host=True
        ).rstrip("/")
        path = self._format(op.path, parsed.params, credentials, encode_path=True)
        url = f"{base}{path}"
        if query_string:
            url = f"{url}?{query_string}"

        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "api-auth-id": api_id,
            "api-auth-signature": signature,
            "client-type": client_type,
        }
        response = await self._request(
            op.method,
            url,
            headers=headers,
            timeout=parsed.timeout_seconds,
        )
        self._check_status(response, op.display_name)
        return self._success(op, response)

    @staticmethod
    def _signature(api_key: str, query_string: str) -> str:
        digest = hmac.new(
            api_key.encode("utf-8"),
            query_string.encode("utf-8"),
            hashlib.sha256,
        ).digest()
        return base64.b64encode(digest).decode("ascii")


# ----------------------------------------------------------------------
# Definition builder
# ----------------------------------------------------------------------


def build_definition(spec: ProtocolSpec) -> ConnectorDefinitionV1:
    """Build a beta ConnectorDefinitionV1 for a protocol-aware spec."""
    base_properties: dict[str, Any] = {
        "params": {"type": "object"},
        "query": {"type": "object"},
        "body": {"type": "object"},
        "timeout_seconds": {
            "type": "number",
            "default": 30,
            "minimum": 1,
            "maximum": 300,
        },
    }
    base_properties.update(spec.input_properties)

    operations = {
        key: ConnectorOperationV1(
            connector_key=spec.key,
            connector_version="1.0.0",
            operation_key=key,
            operation_version="1.0.0",
            display_name=op.display_name,
            description=op.description or f"{op.display_name} for {spec.display_name}.",
            input_schema={
                "type": "object",
                "properties": base_properties,
                "required": list(op.requires),
            },
            output_schema={"type": "object"},
            credential_require=spec.key,
            retryable=op.retryable,
            idempotency=op.idempotency,
            node_types=[spec.key],
        )
        for key, op in spec.operations.items()
    }

    credential_properties: dict[str, Any] = {
        name: {"type": "string", "title": name.replace("_", " ").title()}
        for name in (*spec.credential_fields, *spec.extra_required)
    }
    required_fields = [*spec.credential_fields, *spec.extra_required]
    return ConnectorDefinitionV1(
        connector_key=spec.key,
        display_name=spec.display_name,
        description=spec.description,
        category=spec.category,
        connector_version="1.0.0",
        lifecycle_status=ConnectorLifecycle.BETA.value,
        operations=operations,
        triggers={},
        credential_types={
            spec.key: CredentialTypeV1(
                type_key=spec.key,
                display_name=f"{spec.display_name} Credentials",
                description=f"Credentials for {spec.display_name}.",
                secret_fields=list(spec.credential_fields),
                validation_schema={
                    "type": "object",
                    "properties": credential_properties,
                    "required": required_fields,
                },
                encryption_required=True,
            )
        },
        metadata={
            "implementation": "native",
            "batch": "catalog_conversion_29",
            **spec.metadata,
        },
    )
