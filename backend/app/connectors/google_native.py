"""Native Google API connectors with OAuth2 refresh-token authentication.

The Google connectors in this module share one implementation contract:

- a single fixed token endpoint (``https://oauth2.googleapis.com/token``);
- an in-memory access-token cache keyed by stored credential identity;
- automatic refresh when the access token is missing or expired;
- one-shot refresh-and-retry when an API call returns HTTP 401;
- a fixed API host per connector plus an explicit operation map.

Credentials never carry a token URL or an endpoint URL. Service-account JWT
signing is intentionally out of scope; only OAuth2 refresh tokens are used.
Token and API calls both go through the shared SafeHTTPClient so SSRF,
timeout, and response-size policy apply uniformly.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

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


GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"

GOOGLE_CREDENTIAL_FIELDS = (
    "client_id",
    "client_secret",
    "refresh_token",
    "access_token",
    "expires_at",
)
GOOGLE_SECRET_FIELDS = ("client_secret", "refresh_token", "access_token")

_DEFAULT_TOKEN_TTL_SECONDS = 3600.0
_TOKEN_TIMEOUT_SECONDS = 30.0


def get_safe_http_client():
    """Resolve the shared SafeHTTPClient lazily.

    Importing at call time keeps both patch points working in tests:
    ``app.connectors.google_native.get_safe_http_client`` and
    ``app.security.safe_http_client.get_safe_http_client``.
    """

    from app.security.safe_http_client import get_safe_http_client as _factory

    return _factory()


@dataclass(frozen=True)
class GoogleOperation:
    """One explicit Google API operation: method plus fixed relative path."""

    key: str
    display_name: str
    method: str
    path: str
    requires: tuple[str, ...] = ()
    retryable: bool = True
    idempotency: str = "idempotent"
    description: str = ""
    # Path parameters that must be URL-encoded (for example GCS object names
    # may contain slashes that are part of the object key, not the URL path).
    encoded_path_params: tuple[str, ...] = ()


@dataclass(frozen=True)
class GoogleSpec:
    """A native Google connector: fixed host, OAuth2, explicit operations."""

    key: str
    display_name: str
    description: str
    category: str
    base_url: str
    operations: dict[str, GoogleOperation]
    credential_fields: tuple[str, ...] = GOOGLE_CREDENTIAL_FIELDS
    secret_fields: tuple[str, ...] = GOOGLE_SECRET_FIELDS
    # Credential fields that must be present beyond the OAuth2 token material
    # (for example the Google Ads developer token).
    required_credential_fields: tuple[str, ...] = ()
    # Headers whose template values must exist; formatting raises otherwise.
    extra_headers: tuple[tuple[str, str], ...] = ()
    # Headers added only when their templated value is present.
    optional_headers: tuple[tuple[str, str], ...] = ()


class GoogleParams(BaseModel):
    operation: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    body: dict[str, Any] | None = None
    timeout_seconds: float = Field(default=30.0, ge=1.0, le=300.0)


def _template_fields(template: str) -> set[str]:
    return set(re.findall(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", template))


class GoogleNativeConnector(ConnectorSDK):
    """Native connector with a fixed Google host and OAuth2 bearer lifecycle."""

    implementation_kind = "native"

    def __init__(self, spec: GoogleSpec) -> None:
        self.spec = spec
        super().__init__(spec.key, spec.display_name, spec.description)
        self.version = "1.0.0"
        self.category = spec.category
        # Credential-identity key -> (access_token, monotonic_expiry).
        self._token_cache: dict[str, tuple[str, float]] = {}
        # Credential-identity key -> newest rotated refresh token.
        self._refresh_tokens: dict[str, str] = {}

    @property
    def node_types(self) -> list[str]:
        return [self.spec.key]

    # ------------------------------------------------------------------
    # Credential / token lifecycle
    # ------------------------------------------------------------------

    def clear_token_cache(self) -> None:
        """Drop cached access and rotated refresh tokens for this instance."""
        self._token_cache.clear()
        self._refresh_tokens.clear()

    def _identity(self, creds: dict[str, Any]) -> str:
        """Cache key that identifies the stored credential, not just the app."""
        credential_id = str(creds.get("_credential_id") or "").strip()
        if credential_id:
            return f"{self.spec.key}:credential:{credential_id}"
        material = "\x1f".join(
            str(creds.get(name) or "")
            for name in ("client_id", "refresh_token", "access_token")
        )
        digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
        return f"{self.spec.key}:material:{digest}"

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

    def _refresh_token(self, creds: dict[str, Any]) -> str:
        key = self._identity(creds)
        return (
            self._refresh_tokens.get(key)
            or str(creds.get("refresh_token") or "").strip()
        )

    def _has_auth_material(self, creds: dict[str, Any]) -> bool:
        if str(creds.get("access_token") or "").strip():
            return True
        return bool(
            str(creds.get("client_id") or "").strip()
            and str(creds.get("client_secret") or "").strip()
            and self._refresh_token(creds)
        )

    def _can_refresh(self, creds: dict[str, Any]) -> bool:
        return bool(
            str(creds.get("client_id") or "").strip()
            and str(creds.get("client_secret") or "").strip()
            and self._refresh_token(creds)
        )

    def _client_credentials(self, creds: dict[str, Any]) -> tuple[str, str]:
        client_id = str(creds.get("client_id") or "").strip()
        client_secret = str(creds.get("client_secret") or "").strip()
        if not client_id or not client_secret:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                f"{self.display_name} requires client_id and client_secret.",
                retryable=False,
            )
        return client_id, client_secret

    async def _get_access_token(
        self, creds: dict[str, Any], *, force_refresh: bool = False
    ) -> str:
        key = self._identity(creds)
        if not force_refresh:
            cached = self._token_cache.get(key)
            if cached and cached[1] > time.monotonic():
                return cached[0]

            static_token = str(creds.get("access_token") or "").strip()
            if static_token and not self._is_expired(creds):
                return static_token

        client_id, client_secret = self._client_credentials(creds)
        refresh_token = self._refresh_token(creds)
        if not refresh_token:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                (
                    f"{self.display_name} requires refresh_token or an "
                    "unexpired access_token."
                ),
                retryable=False,
            )

        token, expires_at = await self._request_token(
            key,
            client_id=client_id,
            client_secret=client_secret,
            refresh_token=refresh_token,
        )
        self._token_cache[key] = (token, expires_at)
        return token

    async def _request_token(
        self,
        identity: str,
        *,
        client_id: str,
        client_secret: str,
        refresh_token: str,
    ) -> tuple[str, float]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        data = {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": client_id,
            "client_secret": client_secret,
        }
        try:
            client = get_safe_http_client()
            response = await client.request(
                "POST",
                GOOGLE_TOKEN_URL,
                headers=headers,
                data=data,
                timeout=_TOKEN_TIMEOUT_SECONDS,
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

        status = int(getattr(response, "status_code", 0) or 0)
        if status >= 400:
            if status == 429:
                code = ConnectorErrorCode.RATE_LIMITED
                retryable = True
            elif status >= 500:
                code = ConnectorErrorCode.UNAVAILABLE
                retryable = True
            else:
                code = ConnectorErrorCode.AUTH_FAILED
                retryable = False
            raise make_connector_error(
                code,
                (
                    f"{self.display_name} token request failed "
                    f"(HTTP {status}); reconnect the Google account."
                ),
                retryable=retryable,
                retry_after=self._retry_after(response),
            )

        try:
            payload = response.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                f"{self.display_name} token response was not valid JSON.",
                retryable=False,
            ) from exc
        if not isinstance(payload, dict):
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                f"{self.display_name} token response was malformed.",
                retryable=False,
            )

        token = str(payload.get("access_token") or "").strip()
        if not token:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                (
                    f"{self.display_name} token response did not include "
                    "an access_token."
                ),
                retryable=False,
            )

        rotated = str(payload.get("refresh_token") or "").strip()
        if rotated:
            self._refresh_tokens[identity] = rotated

        ttl = _DEFAULT_TOKEN_TTL_SECONDS
        try:
            if payload.get("expires_in") is not None:
                ttl = float(payload["expires_in"])
            elif payload.get("expires_at") is not None:
                ttl = float(payload["expires_at"]) - time.time()
        except (TypeError, ValueError, OverflowError):
            ttl = _DEFAULT_TOKEN_TTL_SECONDS
        if not math.isfinite(ttl) or ttl <= 0:
            ttl = _DEFAULT_TOKEN_TTL_SECONDS

        # Refresh one minute early, but keep very short-lived tokens usable
        # for at least a moment after they are cached.
        return token, time.monotonic() + max(ttl - 60.0, 1.0)

    # ------------------------------------------------------------------
    # Request plumbing
    # ------------------------------------------------------------------

    @staticmethod
    def _format(
        template: str,
        values: dict[str, Any],
        *,
        what: str,
        encoded: tuple[str, ...] = (),
    ) -> str:
        missing = [
            name
            for name in _template_fields(template)
            if values.get(name) in (None, "")
        ]
        if missing:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{what} requires: {', '.join(sorted(missing))}.",
                retryable=False,
            )
        safe_values = dict(values)
        for name in encoded:
            safe_values[name] = quote(str(values.get(name) or ""), safe="")
        try:
            return template.format(**safe_values)
        except (KeyError, IndexError, ValueError) as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{what} path could not be formatted.",
                retryable=False,
            ) from exc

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
        status = int(getattr(response, "status_code", 0) or 0)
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
        body: dict[str, Any] | None,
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
            key: str(value or "").strip() for key, value in (config or {}).items()
        }
        required = all(
            creds.get(name) for name in self.spec.required_credential_fields
        )
        self.status = (
            "connected"
            if required and self._has_auth_material(creds)
            else "initialized"
        )
        return self.status == "connected"

    async def disconnect(self) -> None:
        self.status = "disconnected"
        self._metadata.clear()
        self.clear_token_cache()

    async def test_connection(self, creds: dict[str, Any]) -> dict[str, Any]:
        """Live credential probe using this connector's fixed-host API."""
        creds = dict(creds or {})
        if self.spec.key == "google_analytics":
            try:
                token = await self._get_access_token(creds)
                client = get_safe_http_client()
                response = await client.request(
                    "GET",
                    "https://analyticsadmin.googleapis.com/v1beta/accountSummaries",
                    headers={
                        "Accept": "application/json",
                        "Authorization": f"Bearer {token}",
                    },
                    timeout=15.0,
                )
            except ConnectorError as exc:
                return {
                    "ok": False,
                    "message": f"{self.display_name} connection failed ({exc.code}).",
                }
            except Exception:
                return {
                    "ok": False,
                    "message": f"{self.display_name} connection failed.",
                }
            status = int(getattr(response, "status_code", 0) or 0)
            if status >= 400:
                return {
                    "ok": False,
                    "message": f"{self.display_name} connection failed (HTTP {status}).",
                }
            try:
                payload = response.json()
            except Exception:
                payload = {}
            summaries = (
                payload.get("accountSummaries")
                if isinstance(payload, dict)
                else None
            )
            property_count = 0
            if isinstance(summaries, list):
                for summary in summaries:
                    if isinstance(summary, dict):
                        props = summary.get("propertySummaries")
                        if isinstance(props, list):
                            property_count += len(props)
            label = (
                f"{property_count} "
                f"propert{'y' if property_count == 1 else 'ies'} accessible"
            )
            return {
                "ok": True,
                "message": f"Connected to {self.display_name} ({label}).",
            }
        probe_key = next(
            (
                key
                for key in ("list_accessible_customers",)
                if key in self.spec.operations
            ),
            None,
        )
        if probe_key is None:
            connected = await self.connect(creds)
            return {
                "ok": bool(connected),
                "message": (
                    f"{self.display_name} credentials are present."
                    if connected
                    else f"{self.display_name} credentials are incomplete."
                ),
            }
        try:
            result = await self.op_execute(
                probe_key,
                {"params": {}},
                {"credentials": {self.spec.key: creds}},
            )
        except ConnectorError as exc:
            return {
                "ok": False,
                "message": f"{self.display_name} connection failed ({exc.code}).",
            }
        except Exception:
            return {
                "ok": False,
                "message": f"{self.display_name} connection failed.",
            }
        data = result.get("data") if isinstance(result, dict) else None
        names = (
            (data.get("resourceNames") or data.get("resource_names") or [])
            if isinstance(data, dict)
            else []
        )
        suffix = (
            f" ({len(names)} accessible customer{'s' if len(names) != 1 else ''})"
            if isinstance(names, list) and names
            else ""
        )
        return {
            "ok": True,
            "message": f"Connected to {self.display_name}{suffix}.",
        }

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raw_payload = payload if isinstance(payload, dict) else {}
        raw_params = raw_payload.get("params")
        if "endpoint_url" in raw_payload or (
            isinstance(raw_params, dict) and "endpoint_url" in raw_params
        ):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                (
                    f"{self.display_name} uses a fixed Google API host; "
                    "endpoint_url is not supported."
                ),
                retryable=False,
            )

        try:
            params = GoogleParams.model_validate(payload or {})
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Invalid {self.display_name} payload: {exc}",
                retryable=False,
            ) from exc

        op_key = (operation or params.operation or "").lower()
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

        missing_credentials = [
            name
            for name in self.spec.required_credential_fields
            if not str(creds.get(name) or "").strip()
        ]
        if missing_credentials:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                (
                    f"{self.display_name} requires credential fields: "
                    f"{', '.join(missing_credentials)}."
                ),
                retryable=False,
            )

        values = {**creds, **params.params}
        missing_required = [
            name for name in op.requires if values.get(name) in (None, "")
        ]
        if missing_required:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                (
                    f"{self.display_name} operation '{op.key}' requires: "
                    f"{', '.join(sorted(missing_required))}."
                ),
                retryable=False,
            )

        path_fields = _template_fields(op.path)
        header_fields: set[str] = set()
        for _name, template in (*self.spec.extra_headers, *self.spec.optional_headers):
            header_fields.update(_template_fields(template))
        consumed = path_fields | header_fields

        base = self.spec.base_url.rstrip("/")
        path = self._format(
            op.path,
            values,
            what=f"{self.display_name} operation '{op.key}'",
            encoded=op.encoded_path_params,
        )
        url = f"{base}{path}"

        remaining = {
            name: value
            for name, value in params.params.items()
            if name not in consumed
        }
        query = remaining if op.method == "GET" else {}
        body: dict[str, Any] | None = None
        if op.method in {"POST", "PUT", "PATCH"}:
            body = dict(params.body) if params.body is not None else dict(remaining)

        token = await self._get_access_token(creds)
        key = self._identity(creds)
        attempts = 0
        while True:
            headers = {
                "Accept": "application/json",
                "Authorization": f"Bearer {token}",
            }
            for name, template in self.spec.extra_headers:
                headers[name] = self._format(
                    template,
                    values,
                    what=f"{self.display_name} header '{name}'",
                )
            for name, template in self.spec.optional_headers:
                fields = _template_fields(template)
                if not any(str(values.get(field) or "").strip() for field in fields):
                    continue
                headers[name] = self._format(
                    template,
                    values,
                    what=f"{self.display_name} header '{name}'",
                )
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
                self._token_cache.pop(key, None)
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


def build_google_definition(spec: GoogleSpec) -> ConnectorDefinitionV1:
    """Build the registry definition for one native Google connector."""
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
                "properties": {
                    "params": {"type": "object"},
                    "body": {"type": "object"},
                },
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

    credential_properties: dict[str, Any] = {}
    for field in spec.credential_fields:
        prop: dict[str, Any] = {
            "type": "number" if field == "expires_at" else "string",
            "title": field.replace("_", " ").title(),
        }
        if field == "access_token":
            prop["description"] = "Cached access token; refreshed automatically."
        elif field == "expires_at":
            prop["description"] = "Access-token expiry as epoch seconds."
        elif field == "refresh_token":
            prop["description"] = "Long-lived token used to obtain access tokens."
        elif field == "developer_token":
            prop["description"] = (
                "Legacy Google Ads developer token (optional; sunset on "
                "2026-09-09 and ignored when supplied)."
            )
        elif field == "login_customer_id":
            prop["description"] = "Optional manager account customer ID."
        credential_properties[field] = prop

    required: list[str] = [
        field
        for field in ("client_id", "client_secret", "refresh_token")
        if field in spec.credential_fields
    ]
    for field in spec.required_credential_fields:
        if field not in required:
            required.append(field)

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
                description=(
                    f"Google OAuth2 refresh-token credentials for "
                    f"{spec.display_name}."
                ),
                secret_fields=list(spec.secret_fields),
                validation_schema={
                    "type": "object",
                    "properties": credential_properties,
                    "required": required,
                },
                encryption_required=True,
            )
        },
        metadata={
            "implementation": "native",
            "batch": "catalog_conversion_32",
            "auth": "oauth2_refresh_token",
            "token_url": GOOGLE_TOKEN_URL,
            "api_base": spec.base_url,
        },
    )


def build_google_connectors(
    specs: dict[str, GoogleSpec],
) -> list[tuple[GoogleNativeConnector, ConnectorDefinitionV1]]:
    """Build connector/definition pairs for a batch of Google specs."""
    return [
        (GoogleNativeConnector(spec), build_google_definition(spec))
        for spec in specs.values()
    ]


__all__ = [
    "GOOGLE_CREDENTIAL_FIELDS",
    "GOOGLE_SECRET_FIELDS",
    "GOOGLE_TOKEN_URL",
    "GoogleNativeConnector",
    "GoogleOperation",
    "GoogleSpec",
    "build_google_connectors",
    "build_google_definition",
    "get_safe_http_client",
]
