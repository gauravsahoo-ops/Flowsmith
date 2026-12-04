"""Native AWS connectors with a shared, tested Signature Version 4 signer.

Each connector in this module targets one AWS service and exposes explicit,
vendor-specific operations. Requests are real SigV4-signed HTTPS calls to the
service endpoint; there is no unsigned fallback and no arbitrary endpoint_url.

The signer is deliberately independent of boto3/botocore so deployments do not
need the AWS SDK. It implements the canonical request, credential scope, and
signing-key derivation documented by AWS, including temporary session tokens.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlparse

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

_AWS_ALGORITHM = "AWS4-HMAC-SHA256"
_AWS_REQUEST = "aws4_request"
_REGION_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


@dataclass(frozen=True)
class AwsOperation:
    """One AWS API action exposed by a native connector."""

    key: str
    display_name: str
    method: str
    path: str = "/"
    action: str = ""
    target: str = ""
    requires: tuple[str, ...] = ()
    retryable: bool = True
    idempotency: str = "idempotent"
    description: str = ""
    static_headers: tuple[tuple[str, str], ...] = ()
    body_defaults: dict[str, Any] = field(default_factory=dict)
    query_defaults: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AwsSpec:
    """Static service contract for one native AWS connector."""

    key: str
    display_name: str
    description: str
    category: str
    service: str
    base_url: str
    protocol: str  # "json" | "query"
    api_version: str
    operations: dict[str, AwsOperation]
    default_region: str = "us-east-1"
    signing_region: str = ""
    content_type: str = ""


class AwsParams(BaseModel):
    operation: str = Field(default="", description="Operation key; may also be passed separately.")
    params: dict[str, Any] = Field(default_factory=dict, description="Path/body template values.")
    body: Any = Field(default=None, description="Explicit JSON body or query-protocol field map.")
    timeout_seconds: float = Field(default=30.0, ge=1.0, le=300.0)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _canonical_uri(path: str) -> str:
    """Encode the absolute path once, preserving existing percent escapes."""
    return quote(path or "/", safe="/-_.~%")


def _canonical_query(query: str) -> str:
    pairs = parse_qsl(query or "", keep_blank_values=True)
    encoded = [
        (quote(str(name), safe="-_.~"), quote(str(value), safe="-_.~"))
        for name, value in pairs
    ]
    encoded.sort()
    return "&".join(f"{name}={value}" for name, value in encoded)


def _canonical_header_value(value: Any) -> str:
    return " ".join(str(value).strip().split())


def sign_aws_request(
    method: str,
    url: str,
    headers: dict[str, str],
    payload: bytes | str | None,
    *,
    service: str,
    region: str,
    access_key: str,
    secret_key: str,
    session_token: str | None = None,
    now: datetime | None = None,
) -> dict[str, str]:
    """Return headers containing a SigV4 Authorization header.

    ``x-amz-content-sha256`` is signed when the caller supplies it. The
    connector supplies it for every request; direct callers may omit it and the
    signer hashes the payload for the canonical request.
    """

    parsed = urlparse(url)
    host = parsed.netloc
    if not host:
        raise ValueError("SigV4 requires an absolute URL with a host.")

    moment = now or _utcnow()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    amz_date = moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    date_stamp = amz_date[:8]

    payload_bytes = payload.encode("utf-8") if isinstance(payload, str) else (payload or b"")
    payload_hash = hashlib.sha256(payload_bytes).hexdigest()

    excluded = {"authorization", "host", "user-agent", "content-length"}
    signed_headers_map: dict[str, str] = {
        str(name).lower(): _canonical_header_value(value)
        for name, value in headers.items()
        if str(name).lower() not in excluded
    }
    signed_headers_map["host"] = host
    signed_headers_map["x-amz-date"] = amz_date
    if session_token:
        signed_headers_map["x-amz-security-token"] = session_token.strip()

    signed_header_names = sorted(signed_headers_map)
    canonical_headers = "".join(
        f"{name}:{signed_headers_map[name]}\n" for name in signed_header_names
    )
    signed_headers = ";".join(signed_header_names)
    canonical_request = "\n".join(
        [
            method.upper(),
            _canonical_uri(parsed.path),
            _canonical_query(parsed.query),
            canonical_headers,
            signed_headers,
            payload_hash,
        ]
    )

    scope = f"{date_stamp}/{region}/{service}/{_AWS_REQUEST}"
    string_to_sign = "\n".join(
        [
            _AWS_ALGORITHM,
            amz_date,
            scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )

    def _hmac(key: bytes, message: str) -> bytes:
        return hmac.new(key, message.encode("utf-8"), hashlib.sha256).digest()

    signing_key = _hmac(
        _hmac(
            _hmac(
                _hmac(("AWS4" + secret_key).encode("utf-8"), date_stamp),
                region,
            ),
            service,
        ),
        _AWS_REQUEST,
    )
    signature = hmac.new(
        signing_key, string_to_sign.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    out = {
        str(name): str(value)
        for name, value in headers.items()
        if str(name).lower() not in {"authorization", "host"}
    }
    out["X-Amz-Date"] = amz_date
    if session_token:
        out["X-Amz-Security-Token"] = session_token.strip()
    out["Authorization"] = (
        f"{_AWS_ALGORITHM} Credential={access_key}/{scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    return out


class AwsRESTConnector(ConnectorSDK):
    """Native connector for one AWS service using explicit API operations."""

    implementation_kind = "native"

    def __init__(self, spec: AwsSpec) -> None:
        self.spec = spec
        super().__init__(spec.key, spec.display_name, spec.description)
        self.version = "1.0.0"
        self.category = spec.category

    @property
    def node_types(self) -> list[str]:
        return [self.spec.key]

    async def connect(self, config: dict[str, Any]) -> bool:
        required = ("access_key_id", "secret_access_key")
        configured = all(str(config.get(name) or "").strip() for name in required)
        self.status = "connected" if configured else "initialized"
        return self.status == "connected"

    async def disconnect(self) -> None:
        self.status = "disconnected"
        self._metadata.clear()

    def _format(
        self,
        template: str,
        params: dict[str, Any],
        creds: dict[str, Any],
        *,
        validate_host: bool = False,
    ) -> str:
        values = {**creds, **params}
        names = re.findall(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", template)
        missing = [name for name in names if values.get(name) in (None, "")]
        if missing:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{self.display_name} requires: {', '.join(sorted(set(missing)))}.",
                retryable=False,
            )
        if validate_host and "://" in template:
            host_template = template.split("://", 1)[1].split("/", 1)[0]
            for name in re.findall(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", host_template):
                value = str(values.get(name) or "").strip()
                if not _REGION_RE.fullmatch(value):
                    raise make_connector_error(
                        ConnectorErrorCode.BAD_REQUEST,
                        f"{self.display_name} has an invalid region value for '{name}'.",
                        retryable=False,
                    )
        try:
            return template.format(**values)
        except KeyError as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{self.display_name} missing field: {exc.args[0]}.",
                retryable=False,
            ) from exc

    def _format_value(
        self, value: Any, params: dict[str, Any], creds: dict[str, Any]
    ) -> Any:
        if isinstance(value, str):
            return self._format(value, params, creds)
        if isinstance(value, list):
            return [self._format_value(item, params, creds) for item in value]
        if isinstance(value, dict):
            return {
                key: self._format_value(item, params, creds)
                for key, item in value.items()
            }
        return value

    def _encoded_path(self, template: str, params: dict[str, Any], creds: dict[str, Any]) -> str:
        values = {**creds, **params}
        names = re.findall(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", template)
        missing = [name for name in names if values.get(name) in (None, "")]
        if missing:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{self.display_name} requires: {', '.join(sorted(set(missing)))}.",
                retryable=False,
            )
        rendered = template
        for name in names:
            rendered = rendered.replace(
                "{" + name + "}", quote(str(values[name]), safe="")
            )
        return rendered

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            params = AwsParams.model_validate(payload or {})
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
        access_key = str(creds.get("access_key_id") or "").strip()
        secret_key = str(creds.get("secret_access_key") or "").strip()
        if not access_key or not secret_key:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                f"{self.display_name} requires access_key_id and secret_access_key.",
                retryable=False,
            )
        session_token = str(creds.get("session_token") or "").strip()
        region = str(creds.get("region") or self.spec.default_region).strip()
        if not _REGION_RE.fullmatch(region):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{self.display_name} has an invalid AWS region.",
                retryable=False,
            )
        signing_region = self.spec.signing_region or region

        base = self._format(
            self.spec.base_url, params.params, {**creds, "region": region},
            validate_host=True,
        ).rstrip("/")
        path = self._encoded_path(op.path, params.params, creds)
        url = base + path

        headers: dict[str, str] = {
            "Accept": "application/json" if self.spec.protocol == "json" else "*/*",
        }
        if op.target:
            headers["X-Amz-Target"] = op.target
        for name, template in op.static_headers:
            headers[name] = self._format(template, params.params, creds)

        request_payload = b""
        if op.method in {"POST", "PUT", "PATCH"}:
            if self.spec.protocol == "query":
                form: dict[str, Any] = self._format_value(
                    dict(op.query_defaults), params.params, creds
                )
                if params.body is not None:
                    if not isinstance(params.body, dict):
                        raise make_connector_error(
                            ConnectorErrorCode.BAD_REQUEST,
                            f"{self.display_name} query-protocol body must be an object.",
                            retryable=False,
                        )
                    form.update(self._format_value(dict(params.body), params.params, creds))
                form["Action"] = op.action
                form["Version"] = self.spec.api_version
                request_payload = urlencode(form, doseq=True).encode("utf-8")
                headers["Content-Type"] = "application/x-www-form-urlencoded"
            else:
                body: Any = self._format_value(
                    dict(op.body_defaults), params.params, creds
                )
                if params.body is not None:
                    if isinstance(body, dict) and isinstance(params.body, dict):
                        body.update(
                            self._format_value(dict(params.body), params.params, creds)
                        )
                    elif not body:
                        body = self._format_value(params.body, params.params, creds)
                    else:
                        raise make_connector_error(
                            ConnectorErrorCode.BAD_REQUEST,
                            f"{self.display_name} body must be an object.",
                            retryable=False,
                        )
                request_payload = json.dumps(
                    body, separators=(",", ":"), ensure_ascii=False
                ).encode("utf-8")
                headers["Content-Type"] = (
                    self.spec.content_type or "application/x-amz-json-1.1"
                )

        headers["X-Amz-Content-Sha256"] = hashlib.sha256(request_payload).hexdigest()
        signed_headers = sign_aws_request(
            op.method,
            url,
            headers,
            request_payload,
            service=self.spec.service,
            region=signing_region,
            access_key=access_key,
            secret_key=secret_key,
            session_token=session_token or None,
        )

        try:
            from app.security.safe_http_client import get_safe_http_client

            client = get_safe_http_client()
            response = await client.request(
                op.method,
                url,
                headers=signed_headers,
                data=request_payload if op.method in {"POST", "PUT", "PATCH"} else None,
                timeout=params.timeout_seconds,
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

        if response.status_code >= 400:
            code = (
                ConnectorErrorCode.AUTH_FAILED if response.status_code in (401, 403)
                else ConnectorErrorCode.NOT_FOUND if response.status_code == 404
                else ConnectorErrorCode.RATE_LIMITED if response.status_code == 429
                else ConnectorErrorCode.UNAVAILABLE if response.status_code >= 500
                else ConnectorErrorCode.BAD_REQUEST
            )
            raise make_connector_error(
                code,
                f"{self.display_name} returned HTTP {response.status_code}: "
                f"{response.text[:300]}",
                retryable=response.status_code in (429, 500, 502, 503, 504),
            )

        content_type = ""
        try:
            content_type = str(response.headers.get("content-type") or "").lower()
        except (AttributeError, TypeError):
            pass
        text = response.text
        data: Any
        if "json" in content_type or text.lstrip().startswith(("{", "[")):
            try:
                data = response.json()
            except (ValueError, json.JSONDecodeError):
                data = {"text": text}
        else:
            data = {"text": text}

        return {
            "success": True,
            "connector": self.spec.key,
            "operation": op.key,
            "status_code": response.status_code,
            "data": data,
        }


def _definition(spec: AwsSpec) -> ConnectorDefinitionV1:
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
                    "body": {
                        "type": "object",
                        "title": "Request body",
                        "description": "JSON request body for this AWS API operation.",
                    },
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
    credential_properties = {
        "access_key_id": {"type": "string", "title": "Access Key ID"},
        "secret_access_key": {"type": "string", "title": "Secret Access Key"},
        "session_token": {"type": "string", "title": "Session Token (optional)"},
        "region": {"type": "string", "title": "AWS Region", "default": spec.default_region},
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
                description=f"AWS SigV4 credentials for {spec.display_name}.",
                secret_fields=["access_key_id", "secret_access_key", "session_token"],
                validation_schema={
                    "type": "object",
                    "properties": credential_properties,
                    "required": ["access_key_id", "secret_access_key"],
                },
                encryption_required=True,
            )
        },
        metadata={"implementation": "native", "batch": "catalog_conversion_26"},
    )


def build_aws_connectors(
    specs: dict[str, AwsSpec],
) -> list[tuple[AwsRESTConnector, ConnectorDefinitionV1]]:
    return [(AwsRESTConnector(spec), _definition(spec)) for spec in specs.values()]
