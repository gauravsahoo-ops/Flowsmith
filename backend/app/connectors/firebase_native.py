"""Native Google Firebase connectors using service-account credentials.

Cloud Firestore and Realtime Database both authenticate with a Google service
account: sign an RS256 JWT assertion with the account's private key, exchange
it at the OAuth2 token endpoint for a short-lived access token, and send that
token as a bearer credential. Access tokens are cached in memory per
credential identity and refreshed when they expire.

Both connectors use fixed API hosts. Operation paths are declared in the
connector's operation map and are always joined to that fixed host; no caller
supplied ``endpoint_url`` is accepted. All outbound calls go through
:func:`app.security.safe_http_client.get_safe_http_client`.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
import jwt as pyjwt
from pydantic import BaseModel, Field

from app.connectors import (
    ConnectorError,
    ConnectorErrorCode,
    ConnectorSDK,
    make_connector_error,
)
from app.security.safe_http_client import get_safe_http_client


FIRESTORE_API_BASE = "https://firestore.googleapis.com/v1"
FIRESTORE_SCOPE = "https://www.googleapis.com/auth/datastore"
REALTIME_DATABASE_SCOPE = "https://www.googleapis.com/auth/firebase.database"
DEFAULT_TOKEN_URI = "https://oauth2.googleapis.com/token"
JWT_BEARER_GRANT = "urn:ietf:params:oauth:grant-type:jwt-bearer"

# Charset safety for the project id, which becomes a DNS label for Realtime
# Database and a path segment for Firestore.
_PROJECT_ID_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")

_FIRESTORE_SEGMENT_SAFE = "-._~!$&'()*+,;=:@"
_FIRESTORE_VALUE_KEYS = frozenset({
    "arrayValue",
    "booleanValue",
    "bytesValue",
    "doubleValue",
    "geoPointValue",
    "integerValue",
    "mapValue",
    "nullValue",
    "referenceValue",
    "stringValue",
    "timestampValue",
})
_REALTIME_DATABASE_FORBIDDEN_KEY_CHARS = frozenset(".#$[]")


@dataclass(frozen=True)
class FirebaseOperation:
    """One explicit Firebase REST operation."""

    key: str
    display_name: str
    method: str
    requires: tuple[str, ...] = ("path",)
    retryable: bool = True
    idempotency: str = "idempotent"
    description: str = ""


@dataclass(frozen=True)
class FirebaseConnectorSpec:
    """Fixed host, auth scope, and operation map for one Firebase API."""

    key: str
    display_name: str
    description: str
    category: str
    scope: str
    base_url: str
    operations: dict[str, FirebaseOperation]
    credential_fields: tuple[str, ...] = (
        "project_id",
        "client_email",
        "private_key",
        "token_uri",
        "access_token",
        "expires_at",
    )
    secret_fields: tuple[str, ...] = ("private_key", "access_token")


_FIRESTORE_OPERATIONS: dict[str, FirebaseOperation] = {
    "get_document": FirebaseOperation(
        "get_document",
        "Get Document",
        "GET",
        description=(
            "Fetch one Firestore document. Pass params.path as the document "
            "path below projects/{project_id}/databases/(default)/documents/."
        ),
    ),
    "list_documents": FirebaseOperation(
        "list_documents",
        "List Documents",
        "GET",
        description=(
            "List documents in a collection path. Pass page_size, page_token, "
            "order_by, show_missing, or read_time as optional params."
        ),
    ),
    "create_document": FirebaseOperation(
        "create_document",
        "Create Document",
        "POST",
        retryable=False,
        idempotency="non_idempotent",
        description=(
            "Create a document in a collection. params.document_id chooses the "
            "document id; the request body holds the document fields."
        ),
    ),
    "patch_document": FirebaseOperation(
        "patch_document",
        "Patch Document",
        "PATCH",
        description=(
            "Update fields on a document. Pass params.update_mask to limit the "
            "fields replaced; otherwise every top-level body field is updated."
        ),
    ),
    "delete_document": FirebaseOperation(
        "delete_document",
        "Delete Document",
        "DELETE",
        description="Delete one Firestore document by document path.",
    ),
}

_REALTIME_DATABASE_OPERATIONS: dict[str, FirebaseOperation] = {
    "get": FirebaseOperation(
        "get",
        "Get",
        "GET",
        description=(
            "Read data at params.path. Pass shallow, order_by, limit_to_first, "
            "limit_to_last, start_at, end_at, or equal_to as optional params."
        ),
    ),
    "put": FirebaseOperation(
        "put",
        "Put",
        "PUT",
        description="Replace the value at params.path with the request body.",
    ),
    "patch": FirebaseOperation(
        "patch",
        "Patch",
        "PATCH",
        description="Merge the request body's keys into the value at params.path.",
    ),
    "push": FirebaseOperation(
        "push",
        "Push",
        "POST",
        retryable=False,
        idempotency="non_idempotent",
        description="Append the request body under a newly generated child key.",
    ),
    "delete": FirebaseOperation(
        "delete",
        "Delete",
        "DELETE",
        description="Delete the value at params.path.",
    ),
}


FIRESTORE_SPEC = FirebaseConnectorSpec(
    key="google_firebase_cloud_firestore",
    display_name="Google Cloud Firestore",
    description=(
        "Google Cloud Firestore document reads and writes through the Firestore "
        "REST API, authenticated with a Google service account."
    ),
    category="database",
    scope=FIRESTORE_SCOPE,
    base_url=FIRESTORE_API_BASE,
    operations=_FIRESTORE_OPERATIONS,
)

REALTIME_DATABASE_SPEC = FirebaseConnectorSpec(
    key="google_firebase_realtime_database",
    display_name="Google Cloud Realtime Database",
    description=(
        "Google Cloud Realtime Database reads and writes through the Firebase "
        "REST API, authenticated with a Google service account."
    ),
    category="database",
    scope=REALTIME_DATABASE_SCOPE,
    base_url="https://{project_id}-default-rtdb.firebaseio.com",
    operations=_REALTIME_DATABASE_OPERATIONS,
)

FIREBASE_SPECS: dict[str, FirebaseConnectorSpec] = {
    FIRESTORE_SPEC.key: FIRESTORE_SPEC,
    REALTIME_DATABASE_SPEC.key: REALTIME_DATABASE_SPEC,
}


class FirebaseParams(BaseModel):
    """Shared payload shape for Firebase operations."""

    operation: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    body: dict[str, Any] | None = None
    timeout_seconds: float = Field(default=30.0, ge=1.0, le=300.0)


def _as_text(value: Any) -> str:
    return str(value or "").strip()


def _as_field_paths(value: Any, *, field: str) -> list[str]:
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    if isinstance(value, (list, tuple, set)):
        paths: list[str] = []
        for item in value:
            text = str(item or "").strip()
            if text:
                paths.append(text)
        return paths
    raise make_connector_error(
        ConnectorErrorCode.BAD_REQUEST,
        f"Firebase field '{field}' must be a string or a list of strings.",
        retryable=False,
    )


def _normalize_firestore_path(raw: Any) -> str:
    value = "" if raw is None else str(raw).strip()
    if not value:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "Firebase Firestore requires a document or collection path.",
            retryable=False,
        )
    if (
        value.startswith("/")
        or "://" in value
        or "\\" in value
        or "?" in value
        or "#" in value
    ):
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "Firebase Firestore paths must be relative to the documents root.",
            retryable=False,
        )
    parts = value.split("/")
    for part in parts:
        if (
            not part
            or part in {".", ".."}
            or any(ord(char) < 32 for char in part)
        ):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Firebase Firestore paths must not contain empty, '.' or '..' segments.",
                retryable=False,
            )
    return "/".join(quote(part, safe=_FIRESTORE_SEGMENT_SAFE) for part in parts)


def _normalize_realtime_database_path(raw: Any) -> str:
    if raw is None:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "Firebase Realtime Database requires a path; use '/' for the root.",
            retryable=False,
        )
    value = str(raw).strip()
    if "://" in value or value.startswith("//"):
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "Firebase Realtime Database paths must be relative, not URLs.",
            retryable=False,
        )
    value = value.strip("/")
    if not value:
        return ""
    parts = value.split("/")
    encoded: list[str] = []
    for part in parts:
        if (
            not part
            or part in {".", ".."}
            or "\\" in part
            or "?" in part
            or "#" in part
            or any(char in _REALTIME_DATABASE_FORBIDDEN_KEY_CHARS for char in part)
            or any(ord(char) < 32 for char in part)
        ):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Firebase Realtime Database paths must not contain traversal, "
                "query, fragment, or forbidden key characters.",
                retryable=False,
            )
        encoded.append(quote(part, safe=""))
    return "/".join(encoded)


def _firestore_value(value: Any) -> dict[str, Any]:
    if value is None:
        return {"nullValue": None}
    if isinstance(value, bool):
        return {"booleanValue": value}
    if isinstance(value, int):
        return {"integerValue": str(value)}
    if isinstance(value, float):
        if not math.isfinite(value):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Firebase Firestore numeric fields must be finite.",
                retryable=False,
            )
        return {"doubleValue": value}
    if isinstance(value, str):
        return {"stringValue": value}
    if isinstance(value, (list, tuple)):
        return {"arrayValue": {"values": [_firestore_value(item) for item in value]}}
    if isinstance(value, dict):
        if len(value) == 1:
            only_key = next(iter(value))
            if only_key in _FIRESTORE_VALUE_KEYS:
                return dict(value)
        return {"mapValue": {"fields": _firestore_fields(value)}}
    raise make_connector_error(
        ConnectorErrorCode.BAD_REQUEST,
        f"Unsupported Firestore field value type: {type(value).__name__}.",
        retryable=False,
    )


def _firestore_fields(values: dict[str, Any]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for name, value in values.items():
        key = str(name)
        if not key or len(key) > 1500:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Firebase Firestore field names must be non-empty.",
                retryable=False,
            )
        fields[key] = _firestore_value(value)
    return fields


def _firestore_document(body: dict[str, Any]) -> dict[str, Any]:
    """Accept a typed Firestore Document or convert plain JSON fields.

    A body already shaped as ``{"fields": {...}}`` is treated as a Firestore
    Document and passed through. Any other object is converted to Firestore's
    typed value encoding so callers can send ordinary JSON values.
    """

    existing = body.get("fields")
    if isinstance(existing, dict):
        document = dict(body)
        document["fields"] = dict(existing)
        return document
    return {"fields": _firestore_fields(body)}


class FirebaseConnectorBase(ConnectorSDK):
    """Shared service-account lifecycle for Firebase REST connectors."""

    implementation_kind = "native"

    def __init__(self, spec: FirebaseConnectorSpec) -> None:
        self.spec = spec
        super().__init__(spec.key, spec.display_name, spec.description)
        self.version = "1.0.0"
        self.category = spec.category
        # Credential identity -> (access token, monotonic expiry).
        self._token_cache: dict[str, tuple[str, float]] = {}

    @property
    def node_types(self) -> list[str]:
        return [self.spec.key]

    def clear_token_cache(self) -> None:
        """Drop cached access tokens for this connector instance."""

        self._token_cache.clear()

    # ------------------------------------------------------------------
    # Credential and token lifecycle
    # ------------------------------------------------------------------

    def _project_id(self, creds: dict[str, Any]) -> str:
        project_id = _as_text(creds.get("project_id"))
        if not project_id:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                f"{self.display_name} requires credential field: project_id.",
                retryable=False,
            )
        if not _PROJECT_ID_RE.fullmatch(project_id):
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                f"{self.display_name} has an invalid project_id credential.",
                retryable=False,
            )
        return project_id

    def _has_service_account(self, creds: dict[str, Any]) -> bool:
        return bool(
            _as_text(creds.get("client_email"))
            and _as_text(creds.get("private_key"))
        )

    def _token_uri(self, creds: dict[str, Any]) -> str:
        token_uri = _as_text(creds.get("token_uri")) or DEFAULT_TOKEN_URI
        try:
            parsed = urlsplit(token_uri)
        except ValueError as exc:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                f"{self.display_name} token_uri must be a valid https URL.",
                retryable=False,
            ) from exc
        if (
            parsed.scheme != "https"
            or not parsed.netloc
            or parsed.username
            or parsed.password
        ):
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                f"{self.display_name} token_uri must be a valid https URL.",
                retryable=False,
            )
        return token_uri

    @staticmethod
    def _is_expired(creds: dict[str, Any]) -> bool:
        raw = creds.get("expires_at")
        if raw in (None, ""):
            return False
        try:
            expires_at = float(raw)
        except (TypeError, ValueError, OverflowError):
            return False
        if not math.isfinite(expires_at) or expires_at <= 0:
            return False
        if expires_at > 1e12:  # tolerate millisecond timestamps
            expires_at /= 1000.0
        return time.time() >= expires_at - 60.0

    def _identity(self, creds: dict[str, Any]) -> str:
        credential_id = _as_text(creds.get("_credential_id"))
        if credential_id:
            return f"{self.spec.key}:credential:{credential_id}:{self.spec.scope}"
        material = "\x1f".join(
            (
                _as_text(creds.get("project_id")),
                _as_text(creds.get("client_email")),
                _as_text(creds.get("private_key")),
                _as_text(creds.get("token_uri")),
                self.spec.scope,
            )
        )
        digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
        return f"{self.spec.key}:material:{digest}"

    def _can_refresh(self, creds: dict[str, Any]) -> bool:
        return self._has_service_account(creds)

    @staticmethod
    def _private_key(creds: dict[str, Any]) -> str:
        return _as_text(creds.get("private_key")).replace("\\n", "\n")

    def _sign_assertion(
        self, creds: dict[str, Any], token_uri: str
    ) -> str:
        client_email = _as_text(creds.get("client_email"))
        private_key = self._private_key(creds)
        if not client_email or not private_key:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                (
                    f"{self.display_name} requires client_email and private_key "
                    "or a valid access_token."
                ),
                retryable=False,
            )
        now = int(time.time())
        claims = {
            "iss": client_email,
            "scope": self.spec.scope,
            "aud": token_uri,
            "iat": now,
            "exp": now + 3600,
        }
        try:
            assertion = pyjwt.encode(claims, private_key, algorithm="RS256")
        except Exception as exc:  # signing failures must not fake success
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                (
                    f"{self.display_name} could not sign the service-account "
                    "JWT assertion; check private_key."
                ),
                retryable=False,
            ) from exc
        if isinstance(assertion, bytes):  # PyJWT 1.x compatibility
            assertion = assertion.decode("ascii")
        return str(assertion)

    async def _exchange_assertion(
        self, creds: dict[str, Any]
    ) -> tuple[str, float]:
        token_uri = self._token_uri(creds)
        assertion = self._sign_assertion(creds, token_uri)
        body = {
            "grant_type": JWT_BEARER_GRANT,
            "assertion": assertion,
        }
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        try:
            client = get_safe_http_client()
            response = await client.request(
                "POST", token_uri, headers=headers, data=body, timeout=30.0
            )
        except httpx.TimeoutException as exc:
            raise make_connector_error(
                ConnectorErrorCode.TIMEOUT,
                f"{self.display_name} token endpoint timed out.",
                retryable=True,
            ) from exc
        except ConnectorError:
            raise
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.UNAVAILABLE,
                f"{self.display_name} token endpoint unreachable: {exc}",
                retryable=True,
            ) from exc

        if response.status_code >= 400:
            if response.status_code == 429:
                code = ConnectorErrorCode.RATE_LIMITED
                retryable = True
            elif response.status_code >= 500:
                code = ConnectorErrorCode.UNAVAILABLE
                retryable = True
            else:
                code = ConnectorErrorCode.AUTH_FAILED
                retryable = False
            raise make_connector_error(
                code,
                (
                    f"{self.display_name} token request failed "
                    f"(HTTP {response.status_code}); check the service-account "
                    "credentials and token_uri."
                ),
                retryable=retryable,
            )

        try:
            data = response.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                f"{self.display_name} token response was not valid JSON.",
                retryable=False,
            ) from exc
        if not isinstance(data, dict):
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                f"{self.display_name} token response was malformed.",
                retryable=False,
            )
        token = _as_text(data.get("access_token"))
        if not token:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                (
                    f"{self.display_name} token response did not include an "
                    "access_token."
                ),
                retryable=False,
            )
        ttl = 3600.0
        try:
            raw_expires_in = data.get("expires_in")
            if raw_expires_in is not None:
                ttl = float(raw_expires_in)
        except (TypeError, ValueError, OverflowError):
            ttl = 3600.0
        if not math.isfinite(ttl) or ttl <= 0:
            ttl = 60.0
        return token, time.monotonic() + max(ttl - 60.0, 30.0)

    async def _get_access_token(
        self, creds: dict[str, Any], *, force_refresh: bool = False
    ) -> str:
        static_token = _as_text(creds.get("access_token"))
        if static_token and not force_refresh and not self._is_expired(creds):
            return static_token

        identity = self._identity(creds)
        if not force_refresh:
            cached = self._token_cache.get(identity)
            if cached and cached[1] > time.monotonic():
                return cached[0]

        if not self._has_service_account(creds):
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                (
                    f"{self.display_name} requires service-account client_email "
                    "and private_key, or a non-expired access_token."
                ),
                retryable=False,
            )
        token, expires_at = await self._exchange_assertion(creds)
        self._token_cache[identity] = (token, expires_at)
        return token

    # ------------------------------------------------------------------
    # Request plumbing
    # ------------------------------------------------------------------

    @staticmethod
    def _retry_after(response: Any) -> float | None:
        try:
            raw = response.headers.get("Retry-After")
        except (AttributeError, TypeError):
            raw = None
        if not raw:
            return None
        try:
            parsed = float(raw)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(parsed) or parsed < 0:
            return None
        return parsed

    def _raise_for_status(self, response: Any, operation: str) -> None:
        status = response.status_code
        if status < 400:
            return
        if status == 401:
            code = ConnectorErrorCode.AUTH_FAILED
            retryable = False
        elif status == 403:
            code = ConnectorErrorCode.FORBIDDEN
            retryable = False
        elif status == 404:
            code = ConnectorErrorCode.NOT_FOUND
            retryable = False
        elif status == 429:
            code = ConnectorErrorCode.RATE_LIMITED
            retryable = True
        elif status >= 500:
            code = ConnectorErrorCode.UNAVAILABLE
            retryable = True
        else:
            code = ConnectorErrorCode.BAD_REQUEST
            retryable = False
        detail = str(getattr(response, "text", "") or "")[:200]
        raise make_connector_error(
            code,
            f"{self.display_name} {operation} failed (HTTP {status}): {detail}",
            retryable=retryable,
            retry_after=self._retry_after(response),
        )

    async def _send(
        self,
        *,
        method: str,
        url: str,
        headers: dict[str, str],
        query: dict[str, Any] | None,
        body: Any,
        timeout: float,
    ) -> Any:
        try:
            client = get_safe_http_client()
            return await client.request(
                method,
                url,
                headers=headers,
                params=query or None,
                json=body,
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
                ConnectorErrorCode.UNAVAILABLE,
                f"{self.display_name} request failed: {exc}",
                retryable=True,
            ) from exc

    async def connect(self, config: dict[str, Any]) -> bool:
        creds = {
            str(key): value for key, value in (config or {}).items()
        }
        try:
            self._project_id(creds)
        except ConnectorError:
            self.status = "initialized"
            return False
        configured = bool(_as_text(creds.get("access_token"))) or (
            self._has_service_account(creds)
        )
        if configured and self._has_service_account(creds):
            try:
                self._token_uri(creds)
            except ConnectorError:
                configured = False
        self.status = "connected" if configured else "initialized"
        return configured

    async def disconnect(self) -> None:
        self.status = "disconnected"
        self._metadata.clear()
        self.clear_token_cache()

    # ------------------------------------------------------------------
    # Operation hooks implemented by each API connector
    # ------------------------------------------------------------------

    def _normalize_path(self, raw: Any) -> str:
        raise NotImplementedError

    def _build_url(self, project_id: str, path: str) -> str:
        raise NotImplementedError

    def _build_query(
        self,
        op: FirebaseOperation,
        params: dict[str, Any],
        body: Any,
    ) -> dict[str, Any]:
        return {}

    def _build_body(
        self,
        op: FirebaseOperation,
        body: dict[str, Any] | None,
        params: dict[str, Any],
    ) -> Any:
        if op.method in {"POST", "PUT", "PATCH"}:
            if body is None:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"{self.display_name} {op.key} requires a request body.",
                    retryable=False,
                )
            return body
        return None

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            params = FirebaseParams.model_validate(payload or {})
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Invalid {self.display_name} payload: {exc}",
                retryable=False,
            ) from exc

        op_key = (operation or params.operation or "").strip().lower()
        op = self.spec.operations.get(op_key)
        if op is None:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{self.display_name} operation '{op_key}' is not supported.",
                retryable=False,
            )

        creds: dict[str, Any] = {}
        if context and context.get("credentials"):
            creds = context["credentials"].get(self.spec.key) or {}
        if not isinstance(creds, dict):
            creds = {}

        project_id = self._project_id(creds)
        path = self._normalize_path(params.params.get("path"))
        body = self._build_body(op, params.body, params.params)
        url = self._build_url(project_id, path)
        query = self._build_query(op, params.params, body)

        token = await self._get_access_token(creds)
        identity = self._identity(creds)
        attempts = 0
        while True:
            headers = {
                "Accept": "application/json",
                "Authorization": f"Bearer {token}",
            }
            if body is not None:
                headers["Content-Type"] = "application/json"
            response = await self._send(
                method=op.method,
                url=url,
                headers=headers,
                query=query,
                body=body,
                timeout=params.timeout_seconds,
            )
            if (
                response.status_code == 401
                and attempts == 0
                and self._can_refresh(creds)
            ):
                attempts += 1
                self._token_cache.pop(identity, None)
                token = await self._get_access_token(creds, force_refresh=True)
                continue
            break

        self._raise_for_status(response, op.key)
        try:
            data = response.json()
        except (ValueError, json.JSONDecodeError):
            data = {"text": getattr(response, "text", "")}
        return {
            "success": True,
            "connector": self.spec.key,
            "operation": op.key,
            "status_code": response.status_code,
            "data": data,
        }


class FirestoreConnector(FirebaseConnectorBase):
    """Cloud Firestore REST connector."""

    def __init__(self) -> None:
        super().__init__(FIRESTORE_SPEC)

    def _normalize_path(self, raw: Any) -> str:
        return _normalize_firestore_path(raw)

    def _build_url(self, project_id: str, path: str) -> str:
        return (
            f"{FIRESTORE_API_BASE}/projects/{project_id}"
            f"/databases/(default)/documents/{path}"
        )

    def _build_query(
        self,
        op: FirebaseOperation,
        params: dict[str, Any],
        body: Any,
    ) -> dict[str, Any]:
        query: dict[str, Any] = {}

        def copy(source_names: tuple[str, ...], target: str) -> None:
            for source in source_names:
                value = params.get(source)
                if value not in (None, ""):
                    query[target] = value
                    return

        if op.key == "list_documents":
            copy(("page_size", "pageSize"), "pageSize")
            copy(("page_token", "pageToken"), "pageToken")
            copy(("order_by", "orderBy"), "orderBy")
            copy(("show_missing", "showMissing"), "showMissing")
            copy(("read_time", "readTime"), "readTime")
            copy(("transaction",), "transaction")
        elif op.key in {"get_document", "create_document"}:
            copy(("read_time", "readTime"), "readTime")
            copy(("transaction",), "transaction")

        if op.key == "create_document":
            copy(("document_id", "documentId"), "documentId")

        mask = params.get("mask")
        if op.key in {"get_document", "create_document"} and mask not in (
            None,
            "",
        ):
            field_paths = _as_field_paths(mask, field="mask")
            if field_paths:
                query["mask.fieldPaths"] = field_paths

        if op.key == "patch_document":
            mask = params.get("update_mask")
            if mask in (None, ""):
                mask = params.get("updateMask")
            if mask in (None, "") and isinstance(body, dict):
                fields = body.get("fields")
                if isinstance(fields, dict):
                    mask = list(fields.keys())
            if mask not in (None, ""):
                field_paths = _as_field_paths(mask, field="update_mask")
                if field_paths:
                    query["updateMask.fieldPaths"] = field_paths
        return query

    def _build_body(
        self,
        op: FirebaseOperation,
        body: dict[str, Any] | None,
        params: dict[str, Any],
    ) -> Any:
        if op.method not in {"POST", "PATCH"}:
            return None
        if body is None:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{self.display_name} {op.key} requires a request body.",
                retryable=False,
            )
        return _firestore_document(body)


class RealtimeDatabaseConnector(FirebaseConnectorBase):
    """Firebase Realtime Database REST connector."""

    def __init__(self) -> None:
        super().__init__(REALTIME_DATABASE_SPEC)

    def _normalize_path(self, raw: Any) -> str:
        return _normalize_realtime_database_path(raw)

    def _build_url(self, project_id: str, path: str) -> str:
        base = f"https://{project_id}-default-rtdb.firebaseio.com"
        return f"{base}/{path}.json" if path else f"{base}/.json"

    def _build_query(
        self,
        op: FirebaseOperation,
        params: dict[str, Any],
        body: Any,
    ) -> dict[str, Any]:
        if op.key != "get":
            if op.key in {"put", "patch", "push"}:
                print_value = params.get("print")
                if print_value not in (None, ""):
                    return {"print": print_value}
            return {}

        query: dict[str, Any] = {}
        aliases = (
            (("shallow",), "shallow"),
            (("print",), "print"),
            (("order_by", "orderBy"), "orderBy"),
            (("limit_to_first", "limitToFirst"), "limitToFirst"),
            (("limit_to_last", "limitToLast"), "limitToLast"),
            (("start_at", "startAt"), "startAt"),
            (("end_at", "endAt"), "endAt"),
            (("equal_to", "equalTo"), "equalTo"),
            (("timeout",), "timeout"),
        )
        for source_names, target in aliases:
            for source in source_names:
                value = params.get(source)
                if value not in (None, ""):
                    query[target] = value
                    break
        return query


__all__ = [
    "DEFAULT_TOKEN_URI",
    "FIREBASE_SPECS",
    "FIRESTORE_API_BASE",
    "FIRESTORE_SCOPE",
    "FIRESTORE_SPEC",
    "FirebaseConnectorBase",
    "FirebaseConnectorSpec",
    "FirebaseOperation",
    "FirebaseParams",
    "FirestoreConnector",
    "JWT_BEARER_GRANT",
    "REALTIME_DATABASE_SCOPE",
    "REALTIME_DATABASE_SPEC",
    "RealtimeDatabaseConnector",
]
