"""Google service-account JWT bearer token helper.

Supports pasting the full service-account JSON key into the encrypted
``service_account_json`` credential field (or supplying separate
``client_email`` / ``private_key`` fields). The key never leaves the
server; access tokens are minted at oauth2.googleapis.com and cached in
memory by the caller.
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Mapping
from urllib.parse import urlencode, urlparse

from app.connectors import ConnectorErrorCode, make_connector_error

DEFAULT_TOKEN_URI = "https://oauth2.googleapis.com/token"
DEFAULT_SCOPES = (
    "https://www.googleapis.com/auth/spreadsheets "
    "https://www.googleapis.com/auth/drive.file "
    "https://www.googleapis.com/auth/drive.metadata.readonly"
)
_ALLOWED_TOKEN_HOSTS = frozenset({"oauth2.googleapis.com", "accounts.google.com"})


def service_account_info(credentials: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Return normalized service-account fields, or None for OAuth creds."""
    creds = dict(credentials or {})
    raw = creds.get("service_account_json")
    info: dict[str, Any]
    if isinstance(raw, dict):
        info = dict(raw)
    elif isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except ValueError as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "service_account_json is not valid JSON.",
                retryable=False,
            ) from exc
        if not isinstance(parsed, dict):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "service_account_json must be a JSON object key file.",
                retryable=False,
            )
        info = parsed
    elif creds.get("client_email") and creds.get("private_key"):
        info = {
            "client_email": creds.get("client_email"),
            "private_key": creds.get("private_key"),
            "token_uri": creds.get("token_uri") or DEFAULT_TOKEN_URI,
        }
    else:
        return None
    email = str(info.get("client_email") or "").strip()
    private_key = str(info.get("private_key") or "").strip()
    if "\\n" in private_key and "\n" not in private_key:
        private_key = private_key.replace("\\n", "\n")
    if not email or not private_key:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "Service account credentials require client_email and private_key.",
            retryable=False,
        )
    token_uri = str(info.get("token_uri") or DEFAULT_TOKEN_URI).strip()
    parsed_uri = urlparse(token_uri)
    if (
        parsed_uri.scheme != "https"
        or (parsed_uri.hostname or "").lower() not in _ALLOWED_TOKEN_HOSTS
    ):
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "Service account token_uri must be a Google OAuth token endpoint (oauth2.googleapis.com).",
            retryable=False,
        )
    info["client_email"] = email
    info["private_key"] = private_key
    info["token_uri"] = token_uri
    return info


def service_account_cache_key(credentials: Mapping[str, Any] | None) -> str:
    info = service_account_info(credentials)
    if not info:
        return ""
    fingerprint = hashlib.sha256(info["private_key"].encode("utf-8")).hexdigest()[:16]
    return f"sa:{info['client_email']}:{fingerprint}"


def has_service_account(credentials: Mapping[str, Any] | None) -> bool:
    return service_account_info(credentials) is not None


async def mint_service_account_token(
    credentials: Mapping[str, Any],
    *,
    http_client: Any = None,
    scopes: str | None = None,
) -> tuple[str, float]:
    """Exchange a service-account JWT assertion for (access_token, expires_at_epoch)."""
    import jwt

    info = service_account_info(credentials)
    if not info:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "No Google service-account credentials were provided.",
            retryable=False,
        )
    now = int(time.time())
    scope_text = str(
        scopes
        or (credentials or {}).get("service_account_scopes")
        or DEFAULT_SCOPES
    ).strip()
    try:
        assertion = jwt.encode(
            {
                "iss": info["client_email"],
                "scope": scope_text,
                "aud": info["token_uri"],
                "iat": now,
                "exp": now + 3600,
            },
            info["private_key"],
            algorithm="RS256",
        )
    except Exception as exc:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            f"Google service account private_key is invalid: {exc}",
            retryable=False,
        ) from exc
    if isinstance(assertion, bytes):
        assertion = assertion.decode("utf-8")
    body = urlencode({
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
        "assertion": assertion,
    })
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    try:
        if http_client is not None:
            response = await http_client.request(
                "POST", info["token_uri"], data=body, headers=headers
            )
        else:
            from app.security.safe_http_client import get_safe_http_client

            async with get_safe_http_client() as client:
                response = await client.request(
                    "POST", info["token_uri"], data=body, headers=headers, timeout=30.0
                )
    except Exception as exc:
        raise make_connector_error(
            ConnectorErrorCode.UNAVAILABLE,
            f"Google token endpoint unreachable: {exc}",
            retryable=True,
        ) from exc
    if response.status_code >= 400:
        detail = ""
        try:
            data = response.json()
            if isinstance(data, dict):
                detail = str(data.get("error_description") or data.get("error") or "")
        except ValueError:
            pass
        raise make_connector_error(
            ConnectorErrorCode.AUTH_FAILED,
            f"Google service account token request failed ({response.status_code})"
            + (f": {detail[:200]}" if detail else "."),
            retryable=response.status_code >= 500,
        )
    try:
        data = response.json()
        token = str(data["access_token"])
        expires_in = float(data.get("expires_in", 3600))
    except (ValueError, KeyError, TypeError) as exc:
        raise make_connector_error(
            ConnectorErrorCode.AUTH_FAILED,
            "Google service account token response was malformed.",
            retryable=False,
        ) from exc
    return token, time.time() + max(60.0, expires_in)
