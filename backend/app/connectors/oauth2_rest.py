"""Native OAuth2 REST connector family.

These connectors own a fixed vendor host, an explicit operation map, and the
complete OAuth2 bearer-token lifecycle: refresh-token or client-credentials
grant, in-memory access-token cache keyed by credential identity, and a
one-shot 401 refresh-and-retry. Token and API calls both go through the shared
:func:`app.security.safe_http_client.get_safe_http_client` client so SSRF,
timeout, and response-size policy apply uniformly.

Nothing here accepts an arbitrary ``endpoint_url``. Paths come from the
connector's explicit operation map and are joined to the spec's fixed base URL.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import time
from dataclasses import dataclass
from typing import Any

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
from app.security.safe_http_client import get_safe_http_client


@dataclass(frozen=True)
class OAuth2Operation:
    """One explicit vendor operation: HTTP method plus fixed relative path."""

    key: str
    display_name: str
    method: str
    path: str
    requires: tuple[str, ...] = ()
    retryable: bool = True
    idempotency: str = "idempotent"
    description: str = ""
    # Fixed query parameters the vendor requires for this operation, e.g.
    # Spotify's ``type=track`` on /search. Values may reference payload fields.
    static_query: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class OAuth2Spec:
    """A native OAuth2 vendor connector specification."""

    key: str
    display_name: str
    description: str
    category: str
    base_url: str
    token_url: str
    grant_type: str  # "refresh_token" | "client_credentials"
    credential_fields: tuple[str, ...]
    secret_fields: tuple[str, ...]
    operations: dict[str, OAuth2Operation]
    required_credential_fields: tuple[str, ...] = ()
    # Client authentication at the token endpoint: "body" or "basic".
    token_auth: str = "body"
    # Token request body encoding: "form" or "json".
    token_body_format: str = "form"
    # Static/formatted parameters added to every token request.
    extra_token_params: tuple[tuple[str, str], ...] = ()
    # Extra headers on the token request (Reddit requires User-Agent).
    token_headers: tuple[tuple[str, str], ...] = ()
    # Extra headers on API requests.
    extra_headers: tuple[tuple[str, str], ...] = ()


class OAuth2RESTParams(BaseModel):
    operation: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    body: dict[str, Any] | None = None
    timeout_seconds: float = Field(default=30.0, ge=1.0, le=300.0)


def _basic_auth_header(client_id: str, client_secret: str) -> str:
    return "Basic " + base64.b64encode(
        f"{client_id}:{client_secret}".encode("utf-8")
    ).decode("ascii")


class OAuth2RESTConnector(ConnectorSDK):
    """Native connector with a fixed host and OAuth2 bearer lifecycle."""

    implementation_kind = "native"

    def __init__(self, spec: OAuth2Spec) -> None:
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

    def _has_auth_material(self, creds: dict[str, Any]) -> bool:
        if str(creds.get("access_token") or "").strip():
            return True
        if not (
            str(creds.get("client_id") or "").strip()
            and str(creds.get("client_secret") or "").strip()
        ):
            return False
        if self.spec.grant_type == "refresh_token":
            return bool(str(creds.get("refresh_token") or "").strip())
        return self.spec.grant_type == "client_credentials"

    def _can_refresh(self, creds: dict[str, Any]) -> bool:
        if not (
            str(creds.get("client_id") or "").strip()
            and str(creds.get("client_secret") or "").strip()
        ):
            return False
        if self.spec.grant_type == "client_credentials":
            return True
        if self.spec.grant_type != "refresh_token":
            return False
        key = self._identity(creds)
        return bool(
            self._refresh_tokens.get(key)
            or str(creds.get("refresh_token") or "").strip()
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
        static_token = str(creds.get("access_token") or "").strip()
        if static_token and not force_refresh and not self._is_expired(creds):
            return static_token

        key = self._identity(creds)
        if not force_refresh:
            cached = self._token_cache.get(key)
            if cached and cached[1] > time.monotonic():
                return cached[0]

        if self.spec.grant_type == "client_credentials":
            client_id, client_secret = self._client_credentials(creds)
            token, expires_at = await self._request_token(
                creds,
                key,
                grant_type="client_credentials",
                client_id=client_id,
                client_secret=client_secret,
            )
        elif self.spec.grant_type == "refresh_token":
            client_id, client_secret = self._client_credentials(creds)
            refresh_token = (
                self._refresh_tokens.get(key)
                or str(creds.get("refresh_token") or "").strip()
            )
            if not refresh_token:
                raise make_connector_error(
                    ConnectorErrorCode.AUTH_FAILED,
                    f"{self.display_name} requires refresh_token or a static access_token.",
                    retryable=False,
                )
            token, expires_at = await self._request_token(
                creds,
                key,
                grant_type="refresh_token",
                client_id=client_id,
                client_secret=client_secret,
                refresh_token=refresh_token,
            )
        else:  # pragma: no cover - defensive for future specs
            raise make_connector_error(
                ConnectorErrorCode.NOT_CONFIGURED,
                f"{self.display_name} has an unsupported OAuth2 grant type.",
                retryable=False,
            )
        self._token_cache[key] = (token, expires_at)
        return token

    async def _request_token(
        self,
        creds: dict[str, Any],
        identity: str,
        *,
        grant_type: str,
        client_id: str,
        client_secret: str,
        refresh_token: str = "",
    ) -> tuple[str, float]:
        token_url = str(creds.get("token_url") or self.spec.token_url).strip()
        if not token_url.lower().startswith("https://"):
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                f"{self.display_name} token_url must be an https URL.",
                retryable=False,
            )

        body: dict[str, Any] = {"grant_type": grant_type}
        if refresh_token:
            body["refresh_token"] = refresh_token
        if self.spec.token_auth != "basic":
            body["client_id"] = client_id
            body["client_secret"] = client_secret

        values = {**creds}
        for name, template in self.spec.extra_token_params:
            body[name] = template.format(**values)

        headers = {
            "Accept": "application/json",
            "Content-Type": (
                "application/json"
                if self.spec.token_body_format == "json"
                else "application/x-www-form-urlencoded"
            ),
        }
        if self.spec.token_auth == "basic":
            headers["Authorization"] = _basic_auth_header(client_id, client_secret)
        for name, template in self.spec.token_headers:
            headers[name] = template.format(**values)

        try:
            client = get_safe_http_client()
            if self.spec.token_body_format == "json":
                response = await client.request(
                    "POST", token_url, headers=headers, json=body, timeout=30.0
                )
            else:
                response = await client.request(
                    "POST", token_url, headers=headers, data=body, timeout=30.0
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
                    f"(HTTP {response.status_code}); reconnect the account."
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
        token = str(data.get("access_token") or "").strip()
        if not token:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                f"{self.display_name} token response did not include an access_token.",
                retryable=False,
            )

        rotated = str(data.get("refresh_token") or "").strip()
        if rotated and grant_type == "refresh_token":
            self._refresh_tokens[identity] = rotated

        ttl = 3600.0
        try:
            raw_expires_in = data.get("expires_in")
            if raw_expires_in is not None:
                ttl = float(raw_expires_in)
            elif data.get("expires_at") is not None:
                ttl = float(data["expires_at"]) - time.time()
        except (TypeError, ValueError, OverflowError):
            ttl = 3600.0
        if not math.isfinite(ttl) or ttl <= 0:
            ttl = 60.0
        return token, time.monotonic() + max(ttl - 60.0, 30.0)

    # ------------------------------------------------------------------
    # Request plumbing
    # ------------------------------------------------------------------

    @staticmethod
    def _format(
        template: str, values: dict[str, Any], *, what: str
    ) -> str:
        missing = [
            name
            for name in template.split("{")[1:]
            if values.get(name.split("}", 1)[0]) in (None, "")
        ]
        if missing:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{what} requires: {', '.join(sorted(set(missing)))}.",
                retryable=False,
            )
        try:
            return template.format(**values)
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

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            params = OAuth2RESTParams.model_validate(payload or {})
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

        values = {**creds, **params.params}
        missing_required = [
            name
            for name in self.spec.required_credential_fields
            if values.get(name) in (None, "")
        ]
        if missing_required:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                (
                    f"{self.display_name} requires credential fields: "
                    f"{', '.join(missing_required)}."
                ),
                retryable=False,
            )

        base = self._format(
            self.spec.base_url, values, what=f"{self.display_name} base URL"
        ).rstrip("/")
        path = self._format(
            op.path, values, what=f"{self.display_name} operation '{op.key}'"
        )
        url = f"{base}{path}"

        query: dict[str, Any] = {}
        for name, template in op.static_query:
            query[name] = self._format(
                template, values, what=f"{self.display_name} query parameter '{name}'"
            )
        if op.method == "GET" and params.params:
            query.update(params.params)

        body: dict[str, Any] | None = None
        if op.method in {"POST", "PUT", "PATCH"}:
            body = dict(params.body or params.params)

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


def build_oauth2_definition(spec: OAuth2Spec) -> ConnectorDefinitionV1:
    """Build the registry definition for one native OAuth2 vendor."""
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
    credential_properties: dict[str, Any] = {
        field: {"type": "string", "title": field.replace("_", " ").title()}
        for field in spec.credential_fields
    }
    credential_properties["token_url"] = {
        "type": "string",
        "title": "Token URL",
        "description": (
            "Optional override for tenant-specific token endpoints. "
            f"Defaults to {spec.token_url}."
        ),
    }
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
                    f"OAuth2 credentials for {spec.display_name} "
                    f"({spec.grant_type.replace('_', ' ')} grant)."
                ),
                secret_fields=list(spec.secret_fields),
                validation_schema={
                    "type": "object",
                    "properties": credential_properties,
                    "required": list(spec.required_credential_fields),
                },
                encryption_required=True,
            )
        },
        metadata={
            "implementation": "native",
            "batch": "catalog_conversion_27",
            "oauth2_grant": spec.grant_type,
            "token_url": spec.token_url,
        },
    )


def build_oauth2_connectors(
    specs: dict[str, OAuth2Spec],
) -> list[tuple[OAuth2RESTConnector, ConnectorDefinitionV1]]:
    """Build connector/definition pairs for a batch of OAuth2 specs."""
    return [
        (OAuth2RESTConnector(spec), build_oauth2_definition(spec))
        for spec in specs.values()
    ]
