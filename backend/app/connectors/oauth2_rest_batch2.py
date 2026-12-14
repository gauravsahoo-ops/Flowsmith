"""Extended OAuth2 REST connector family for catalog conversion batch 34.

This module builds on :mod:`app.connectors.oauth2_rest` without changing it. It
adds the lifecycle variants the batch-27 family does not cover:

* tenant-host token endpoints (HaloPSA, Venafi TPP);
* the OAuth2 password grant (Venafi TPP);
* Meta's long-lived access-token exchange (Facebook Graph API);
* optional token query parameters (HaloPSA's ``tenant``) and optional token
  body parameters (HighLevel's ``redirect_uri``).

The fixed-host contract is unchanged: callers cannot supply ``endpoint_url``
or an arbitrary token URL, and every operation path is declared below. Tenant
hosts are credential values validated as DNS names (with an optional port), not
free-form URLs.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.connectors import (
    ConnectorDefinitionV1,
    ConnectorError,
    ConnectorErrorCode,
    ConnectorLifecycle,
    ConnectorOperationV1,
    CredentialTypeV1,
    make_connector_error,
)
from app.connectors import oauth2_rest
from app.connectors.oauth2_rest import (
    OAuth2RESTConnector,
    OAuth2Spec,
    OAuth2Operation,
)


_HOST_RE = re.compile(
    r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,251}[A-Za-z0-9])?"
    r"(?::[0-9]{1,5})?"
)
_TEMPLATE_FIELD_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


@dataclass(frozen=True)
class OAuth2Batch2Spec(OAuth2Spec):
    """OAuth2 spec with token query parameters and optional body parameters."""

    # Query parameters added to the token request, e.g. HaloPSA's ``tenant``.
    # Empty formatted values are omitted so self-hosted tenants just leave the
    # credential blank.
    token_query_params: tuple[tuple[str, str], ...] = ()


class OAuth2RESTBatch2Connector(OAuth2RESTConnector):
    """OAuth2 connector with tenant hosts, password grant, and Meta exchange."""

    spec: OAuth2Batch2Spec  # pyrefly: ignore[bad-override-mutable-attribute]

    # ------------------------------------------------------------------
    # Credential / token lifecycle
    # ------------------------------------------------------------------

    def _identity(self, creds: dict[str, Any]) -> str:
        credential_id = str(creds.get("_credential_id") or "").strip()
        if credential_id:
            return f"{self.spec.key}:credential:{credential_id}"
        material = "\x1f".join(
            str(creds.get(name) or "")
            for name in (
                "host",
                "app_id",
                "client_id",
                "username",
                "refresh_token",
                "access_token",
            )
        )
        digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
        return f"{self.spec.key}:material:{digest}"

    def _client_pair(self, creds: dict[str, Any]) -> tuple[str, str]:
        if self.spec.grant_type == "fb_exchange_token":
            id_field, secret_field = "app_id", "app_secret"
        else:
            id_field, secret_field = "client_id", "client_secret"
        client_id = str(creds.get(id_field) or "").strip()
        client_secret = str(creds.get(secret_field) or "").strip()
        if not client_id or not client_secret:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                (
                    f"{self.display_name} requires {id_field} and "
                    f"{secret_field}."
                ),
                retryable=False,
            )
        return client_id, client_secret

    def _has_auth_material(self, creds: dict[str, Any]) -> bool:
        if str(creds.get("access_token") or "").strip():
            return True
        grant = self.spec.grant_type
        if grant == "client_credentials":
            return bool(
                str(creds.get("client_id") or "").strip()
                and str(creds.get("client_secret") or "").strip()
            )
        if grant == "refresh_token":
            return bool(
                str(creds.get("client_id") or "").strip()
                and str(creds.get("client_secret") or "").strip()
                and str(creds.get("refresh_token") or "").strip()
            )
        if grant == "password":
            return bool(
                str(creds.get("client_id") or "").strip()
                and str(creds.get("username") or "").strip()
                and str(creds.get("password") or "").strip()
            )
        if grant == "fb_exchange_token":
            return bool(
                str(creds.get("app_id") or "").strip()
                and str(creds.get("app_secret") or "").strip()
                and str(creds.get("access_token") or "").strip()
            )
        return False

    def _can_refresh(self, creds: dict[str, Any]) -> bool:
        grant = self.spec.grant_type
        key = self._identity(creds)
        if grant == "client_credentials":
            return bool(
                str(creds.get("client_id") or "").strip()
                and str(creds.get("client_secret") or "").strip()
            )
        if grant == "refresh_token":
            return bool(
                str(creds.get("client_id") or "").strip()
                and str(creds.get("client_secret") or "").strip()
                and (
                    self._refresh_tokens.get(key)
                    or str(creds.get("refresh_token") or "").strip()
                )
            )
        if grant == "password":
            return bool(
                str(creds.get("client_id") or "").strip()
                and str(creds.get("username") or "").strip()
                and str(creds.get("password") or "").strip()
            )
        if grant == "fb_exchange_token":
            return bool(
                str(creds.get("app_id") or "").strip()
                and str(creds.get("app_secret") or "").strip()
                and str(creds.get("access_token") or "").strip()
            )
        return False

    async def _get_access_token(
        self, creds: dict[str, Any], *, force_refresh: bool = False
    ) -> str:
        self._validate_tenant_host(creds)

        grant = self.spec.grant_type
        static_token = str(creds.get("access_token") or "").strip()
        static_flag = creds.get("static_token") in (True, 1, "1", "true", "True", "yes")
        # Meta's flow normally starts from a short-lived token and exchanges it
        # for a long-lived token. A Page access token is already long-lived and
        # must be used directly; callers opt in with static_token=true.
        if (
            static_token
            and not force_refresh
            and not self._is_expired(creds)
            and (grant != "fb_exchange_token" or static_flag)
        ):
            return static_token

        key = self._identity(creds)
        if not force_refresh:
            cached = self._token_cache.get(key)
            if cached and cached[1] > time.monotonic():
                return cached[0]

        if grant == "client_credentials":
            client_id, client_secret = self._client_pair(creds)
            token, expires_at = await self._request_token(
                creds,
                key,
                grant_type="client_credentials",
                client_id=client_id,
                client_secret=client_secret,
            )
        elif grant == "refresh_token":
            client_id, client_secret = self._client_pair(creds)
            refresh_token = (
                self._refresh_tokens.get(key)
                or str(creds.get("refresh_token") or "").strip()
            )
            if not refresh_token:
                raise make_connector_error(
                    ConnectorErrorCode.AUTH_FAILED,
                    (
                        f"{self.display_name} requires refresh_token or a "
                        "static access_token."
                    ),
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
        elif grant == "password":
            client_id = str(creds.get("client_id") or "").strip()
            username = str(creds.get("username") or "").strip()
            password = str(creds.get("password") or "").strip()
            if not client_id or not username or not password:
                raise make_connector_error(
                    ConnectorErrorCode.AUTH_FAILED,
                    (
                        f"{self.display_name} requires client_id, username, "
                        "and password."
                    ),
                    retryable=False,
                )
            token, expires_at = await self._request_token(
                creds,
                key,
                grant_type="password",
                client_id=client_id,
                client_secret="",
                username=username,
                password=password,
            )
        elif grant == "fb_exchange_token":
            client_id, client_secret = self._client_pair(creds)
            if not static_token:
                raise make_connector_error(
                    ConnectorErrorCode.AUTH_FAILED,
                    (
                        f"{self.display_name} requires a short-lived "
                        "access_token to exchange."
                    ),
                    retryable=False,
                )
            token, expires_at = await self._request_token(
                creds,
                key,
                grant_type="fb_exchange_token",
                client_id=client_id,
                client_secret=client_secret,
                subject_token=static_token,
            )
        else:  # pragma: no cover - defensive for future specs
            raise make_connector_error(
                ConnectorErrorCode.NOT_CONFIGURED,
                f"{self.display_name} has an unsupported OAuth2 grant type.",
                retryable=False,
            )

        self._token_cache[key] = (token, expires_at)
        return token

    def _format_optional(
        self, template: str, values: dict[str, Any], *, what: str
    ) -> str:
        """Format a token parameter, omitting it when a referenced value is blank."""
        fields = _TEMPLATE_FIELD_RE.findall(template)
        if any(values.get(name) in (None, "") for name in fields):
            return ""
        return self._format(template, values, what=what)

    async def _request_token(
        self,
        creds: dict[str, Any],
        identity: str,
        *,
        grant_type: str,
        client_id: str,
        client_secret: str,
        refresh_token: str = "",
        subject_token: str = "",
        username: str = "",
        password: str = "",
    ) -> tuple[str, float]:
        values = {**creds}
        token_url = self._format(
            self.spec.token_url,
            values,
            what=f"{self.display_name} token URL",
        )
        if not token_url.lower().startswith("https://"):
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                f"{self.display_name} token URL must be https.",
                retryable=False,
            )

        query: dict[str, Any] = {}
        for name, template in self.spec.token_query_params:
            value = self._format_optional(
                template,
                values,
                what=f"{self.display_name} token query '{name}'",
            )
            if value:
                query[name] = value

        headers: dict[str, str] = {"Accept": "application/json"}
        request_kwargs: dict[str, Any] = {"params": query or None}

        if grant_type == "fb_exchange_token":
            method = "GET"
            query.update(
                {
                    "grant_type": "fb_exchange_token",
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "fb_exchange_token": subject_token,
                }
            )
            request_kwargs["params"] = query
        else:
            method = "POST"
            body: dict[str, Any] = {"grant_type": grant_type}
            if refresh_token:
                body["refresh_token"] = refresh_token
            if grant_type == "password":
                body["client_id"] = client_id
                body["username"] = username
                body["password"] = password
            elif self.spec.token_auth != "basic":
                body["client_id"] = client_id
                body["client_secret"] = client_secret

            for name, template in self.spec.extra_token_params:
                value = self._format_optional(
                    template,
                    values,
                    what=f"{self.display_name} token parameter '{name}'",
                )
                if value:
                    body[name] = value

            if self.spec.token_auth == "basic":
                headers["Authorization"] = "Basic " + base64.b64encode(
                    f"{client_id}:{client_secret}".encode("utf-8")
                ).decode("ascii")
            for name, template in self.spec.token_headers:
                headers[name] = self._format(
                    template,
                    values,
                    what=f"{self.display_name} token header '{name}'",
                )

            if self.spec.token_body_format == "json":
                headers["Content-Type"] = "application/json"
                request_kwargs["json"] = body
            else:
                headers["Content-Type"] = "application/x-www-form-urlencoded"
                request_kwargs["data"] = body

        try:
            client = oauth2_rest.get_safe_http_client()
            response = await client.request(
                method,
                token_url,
                headers=headers,
                timeout=30.0,
                **request_kwargs,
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
                (
                    f"{self.display_name} token response did not include an "
                    "access_token."
                ),
                retryable=False,
            )

        rotated = str(data.get("refresh_token") or "").strip()
        if rotated and grant_type in {"refresh_token", "password"}:
            self._refresh_tokens[identity] = rotated

        ttl = 3600.0
        try:
            raw_expires_in = data.get("expires_in")
            if raw_expires_in is not None:
                ttl = float(raw_expires_in)
            elif data.get("expires") is not None:
                expires = float(data["expires"])
                if expires > 1e12:  # tolerate millisecond timestamps
                    expires /= 1000.0
                ttl = expires - time.time()
            elif data.get("expires_at") is not None:
                ttl = float(data["expires_at"]) - time.time()
        except (TypeError, ValueError, OverflowError):
            ttl = 3600.0
        if not math.isfinite(ttl) or ttl <= 0:
            ttl = 60.0
        return token, time.monotonic() + max(ttl - 60.0, 30.0)

    # ------------------------------------------------------------------
    # Tenant-host validation and request plumbing
    # ------------------------------------------------------------------

    def _validate_tenant_host(self, values: dict[str, Any]) -> None:
        """Reject hosts that contain a scheme, path, or userinfo."""
        if "{host}" not in f"{self.spec.base_url} {self.spec.token_url}":
            return
        host = str(values.get("host") or "").strip()
        if not host:
            return
        if not _HOST_RE.fullmatch(host):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                (
                    f"{self.display_name} has an invalid host value; use a "
                    "DNS name with an optional port."
                ),
                retryable=False,
            )

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        creds: dict[str, Any] = {}
        if context and context.get("credentials"):
            candidate = context["credentials"].get(self.spec.key) or {}
            if isinstance(candidate, dict):
                creds = candidate
        params = payload.get("params") if isinstance(payload, dict) else None
        values = {**creds, **(params if isinstance(params, dict) else {})}
        self._validate_tenant_host(values)
        # Path parameters may be supplied as first-class fields by the UI (for
        # example Meta page_id/form_id). Promote them into the params object the
        # base connector expects, without overwriting an explicit params value.
        if isinstance(payload, dict):
            op = self.spec.operations.get((operation or "").lower())
            if op is not None and op.requires:
                merged = dict(payload.get("params") or {})
                for name in op.requires:
                    if name in payload and name not in merged:
                        merged[name] = payload[name]
                if merged:
                    payload = {**payload, "params": merged}
        return await super().op_execute(operation, payload, context)


def build_batch2_definition(
    spec: OAuth2Batch2Spec,
    *,
    batch: str = "catalog_conversion_34",
) -> ConnectorDefinitionV1:
    """Build the registry definition for one extended OAuth2 vendor."""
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
                    **{
                        name: {
                            "type": "string",
                            "title": name.replace("_", " ").title(),
                            "description": f"Provider path parameter '{name}'.",
                        }
                        for name in op.requires
                    },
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
            "batch": batch,
            "oauth2_grant": spec.grant_type,
            "token_url": spec.token_url,
        },
    )


def build_oauth2_batch2_connectors(
    specs: dict[str, OAuth2Batch2Spec],
    *,
    batch: str = "catalog_conversion_34",
) -> list[tuple[OAuth2RESTBatch2Connector, ConnectorDefinitionV1]]:
    """Build connector/definition pairs for a batch of extended specs."""
    return [
        (
            OAuth2RESTBatch2Connector(spec),
            build_batch2_definition(spec, batch=batch),
        )
        for spec in specs.values()
    ]


__all__ = [
    "OAuth2Batch2Spec",
    "OAuth2Operation",
    "OAuth2RESTBatch2Connector",
    "build_batch2_definition",
    "build_oauth2_batch2_connectors",
]
