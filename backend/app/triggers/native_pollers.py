"""Native provider pollers for the polling-trigger daemon (Phase 42, W20).

This module is the provider-specific half of
``app.services.polling_triggers``.  The daemon owns scheduling, row claiming,
and workflow starts; a :class:`NativePoller` owns everything that is different
between providers:

* credential resolution (OAuth refresh or plain IMAP credentials),
* request construction from a JSON cursor,
* response parsing into workflow items plus the next cursor,
* stable dedupe keys,
* provider error mapping with retry/backoff metadata.

The contract is deliberately small::

    request = poller.build_request(credentials, cursor)
    result = poller.parse_response(payload, cursor)

``build_request`` is pure and synchronous.  Call
:meth:`NativePoller.resolve_credentials` first when the provider needs an
access token; the returned dictionary always contains a usable
``access_token``.  :meth:`NativePoller.fetch` performs the whole round trip
and is what the daemon should call.

No provider is claimed as supported unless it has a real request/cursor
implementation here.  The ``UNSUPPORTED_NATIVE_POLLERS`` mapping records why
the remaining first-wave trigger keys are deliberately absent.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import imaplib
import json
import logging
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email import message_from_bytes
from email import policy as email_policy
from email.utils import parsedate_to_datetime
from typing import Any, Mapping, cast
from urllib.parse import quote, urlencode, urlparse

import httpx
from defusedxml.ElementTree import fromstring as _safe_xml_fromstring

from app.connectors import ConnectorError, ConnectorErrorCode

logger = logging.getLogger("triggers.native_pollers")

GMAIL_API_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
GMAIL_PROFILE_URL = f"{GMAIL_API_BASE}/profile"
GMAIL_MESSAGES_URL = f"{GMAIL_API_BASE}/messages"
GMAIL_HISTORY_URL = f"{GMAIL_API_BASE}/history"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_CALENDAR_API_BASE = "https://www.googleapis.com/calendar/v3"
GRAPH_API_BASE = "https://graph.microsoft.com/v1.0"
GRAPH_TOKEN_URL_TEMPLATE = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"

MAX_HTTP_BYTES = 2 * 1024 * 1024
DEFAULT_TIMEOUT = 30.0
DEFAULT_INTERVAL = 60
MAX_BACKOFF_SECONDS = 3600

_GOOGLE_SCOPES_HINT = "gmail.readonly or calendar.readonly"


class PollingError(ConnectorError):
    """Typed provider error with cursor-reset and backoff metadata.

    ``ConnectorError`` already carries a normalized code, a ``retryable`` flag
    and ``retry_after``.  Native pollers add ``status_code`` and
    ``reset_cursor`` because a stale Google ``syncToken`` / Graph ``deltaLink``
    must be discarded rather than retried with the same cursor.
    """

    def __init__(
        self,
        code: ConnectorErrorCode,
        message: str,
        *,
        retryable: bool = False,
        retry_after: float | None = None,
        reset_cursor: bool = False,
        status_code: int | None = None,
        provider: str = "",
    ) -> None:
        super().__init__(
            message=message,
            code=code.value,
            retryable=retryable,
            retry_after=retry_after,
        )
        self.reset_cursor = reset_cursor
        self.status_code = status_code
        self.provider = provider


@dataclass
class PollRequest:
    """A provider request built from credentials and the current cursor.

    ``transport`` is ``"http"`` for REST providers and ``"imap"`` for the
    mailbox poller.  ``body_format`` selects how ``body`` is encoded when a
    future provider needs a non-GET request; the first wave only uses GET.
    """

    method: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    params: dict[str, Any] = field(default_factory=dict)
    body: Any = None
    body_format: str | None = None
    transport: str = "http"
    timeout: float = DEFAULT_TIMEOUT
    #: Non-secret cursor values discovered while building the request (for
    #: example the ``timeMin`` chosen for a first Calendar full sync).  They
    #: are merged into the cursor passed to ``parse_response`` so pagination
    #: stays on the same window.
    cursor_hint: dict[str, Any] = field(default_factory=dict)


@dataclass
class PollResult:
    """Parsed provider response: workflow items plus the next cursor."""

    items: list[dict[str, Any]] = field(default_factory=list)
    next_cursor: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


def _sha256(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def _key(prefix: str, value: Any) -> str:
    return f"{prefix}:{_sha256(value)}" if not isinstance(value, str) else f"{prefix}:{value}"


def _normalize_cursor(cursor: Mapping[str, Any] | str | None) -> dict[str, Any]:
    if cursor is None:
        return {}
    if isinstance(cursor, Mapping):
        return dict(cursor)
    if isinstance(cursor, str):
        value = cursor.strip()
        if not value:
            return {}
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError as exc:
            raise PollingError(
                ConnectorErrorCode.BAD_REQUEST,
                "Cursor must be a JSON object or an object value.",
                retryable=False,
            ) from exc
        if isinstance(decoded, dict):
            return decoded
    raise PollingError(
        ConnectorErrorCode.BAD_REQUEST,
        "Cursor must be a JSON object.",
        retryable=False,
    )


def encode_cursor(cursor: Mapping[str, Any] | None) -> str:
    """Serialize a cursor for storage in an existing text/json column."""
    return json.dumps(dict(cursor or {}), sort_keys=True, separators=(",", ":"))


def decode_cursor(value: str | Mapping[str, Any] | None) -> dict[str, Any]:
    """Inverse of :func:`encode_cursor`; tolerates an already-decoded dict."""
    return _normalize_cursor(value)


# ----------------------------------------------------------------------
# Error mapping / backoff metadata
# ----------------------------------------------------------------------


_RATE_LIMIT_HINTS = (
    "ratelimit",
    "rate limit",
    "userratelimit",
    "quotaexceeded",
    "quota exceeded",
    "resource_exhausted",
    "toomanyrequests",
    "too many requests",
    "throttl",
    "limitexceeded",
)


def _headers_dict(headers: Any) -> dict[str, str]:
    if headers is None:
        return {}
    try:
        items = headers.items()
    except AttributeError:
        return {}
    return {str(key).lower(): str(value) for key, value in items}


def _retry_after_seconds(headers: Mapping[str, str]) -> float | None:
    """Parse ``Retry-After`` or Microsoft's millisecond header."""
    raw = headers.get("retry-after")
    if raw:
        try:
            return max(float(raw), 0.0)
        except (TypeError, ValueError):
            try:
                when = parsedate_to_datetime(raw)
                if when.tzinfo is None:
                    when = when.replace(tzinfo=UTC)
                return max((when - datetime.now(UTC)).total_seconds(), 0.0)
            except (TypeError, ValueError, OverflowError):
                pass
    ms = headers.get("x-ms-retry-after-ms")
    if ms:
        try:
            return max(float(ms) / 1000.0, 0.0)
        except (TypeError, ValueError):
            pass
    return None


def rate_limit_metadata(headers: Any) -> dict[str, Any]:
    """Return non-secret rate-limit headers for the poll result metadata."""
    values = _headers_dict(headers)
    out: dict[str, Any] = {}
    retry_after = _retry_after_seconds(values)
    if retry_after is not None:
        out["retry_after"] = retry_after
    for source, target in (
        ("x-ratelimit-remaining", "remaining"),
        ("x-ratelimit-limit", "limit"),
        ("x-ratelimit-reset", "reset"),
        ("x-ms-ratelimit-remaining", "remaining"),
    ):
        if source in values:
            out[target] = values[source]
    return out


def next_poll_delay(
    interval_seconds: int | float,
    error: BaseException | None = None,
    *,
    attempt: int = 0,
    max_delay: int = MAX_BACKOFF_SECONDS,
) -> int:
    """Compute the next poll delay, honoring provider rate-limit headers.

    A retryable failure backs off exponentially from the configured interval;
    ``Retry-After`` always wins.  Non-retryable failures keep the normal
    interval (the polling row records ``last_error`` for the operator).
    """
    interval = max(30, int(interval_seconds or DEFAULT_INTERVAL))
    if isinstance(error, ConnectorError):
        if error.retry_after is not None:
            return int(min(max(interval, error.retry_after), max_delay))
        if not error.retryable:
            return interval
    if error is None:
        return interval
    exponent = min(max(int(attempt or 0), 0), 6)
    return int(min(interval * (2 ** exponent), max_delay))


def _safe_error_detail(response: Any) -> str:
    """Extract a short provider error message without echoing the body."""
    try:
        data = response.json()
    except Exception:
        return ""
    if not isinstance(data, dict):
        return ""
    candidates: list[dict[str, Any]] = [data]
    error = data.get("error")
    if isinstance(error, dict):
        candidates.append(error)
        errors = error.get("errors")
        if isinstance(errors, list) and errors and isinstance(errors[0], dict):
            candidates.append(errors[0])
    elif isinstance(error, str) and error.strip():
        return error.strip()[:300]
    for source in candidates:
        for key in ("message", "error_description", "reason", "code"):
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:300]
    return ""


def _map_status_error(
    provider: str,
    status_code: int,
    detail: str,
) -> tuple[ConnectorErrorCode, bool]:
    lowered = detail.lower()
    if status_code == 401:
        return ConnectorErrorCode.AUTH_FAILED, False
    if status_code == 403:
        if any(hint in lowered for hint in _RATE_LIMIT_HINTS):
            return ConnectorErrorCode.RATE_LIMITED, True
        return ConnectorErrorCode.FORBIDDEN, False
    if status_code == 404:
        return ConnectorErrorCode.NOT_FOUND, False
    if status_code == 408:
        return ConnectorErrorCode.TIMEOUT, True
    if status_code == 410:
        # Google syncToken / Graph deltaLink expired: retry with a reset cursor.
        return ConnectorErrorCode.PROVIDER_ERROR, True
    if status_code == 429:
        return ConnectorErrorCode.RATE_LIMITED, True
    if status_code >= 500:
        return ConnectorErrorCode.UNAVAILABLE, True
    return ConnectorErrorCode.BAD_REQUEST, False


def raise_for_status(
    response: Any,
    provider: str,
    *,
    reset_on: tuple[int, ...] = (),
) -> None:
    status = int(getattr(response, "status_code", 0) or 0)
    if status < 400:
        return
    headers = _headers_dict(getattr(response, "headers", None))
    detail = _safe_error_detail(response)
    code, retryable = _map_status_error(provider, status, detail)
    message = f"{provider} request failed ({status})."
    if detail:
        message = f"{message} {detail}"
    raise PollingError(
        code,
        message[:600],
        retryable=retryable,
        retry_after=_retry_after_seconds(headers),
        reset_cursor=status in reset_on,
        status_code=status,
        provider=provider,
    )


@asynccontextmanager
async def _use_client(http_client: Any):
    if http_client is not None:
        yield http_client
        return
    from app.security.safe_http_client import get_safe_http_client

    async with get_safe_http_client() as client:
        yield client


async def _request_json(
    client: Any,
    method: str,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    params: Mapping[str, Any] | None = None,
    data: Any = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> Any:
    response = await client.request(
        method,
        url,
        headers=dict(headers or {}),
        params=dict(params or {}),
        data=data,
        timeout=timeout,
    )
    raise_for_status(response, "http")
    try:
        return response.json()
    except Exception as exc:
        raise PollingError(
            ConnectorErrorCode.PROVIDER_ERROR,
            "Provider returned a non-JSON response.",
            retryable=False,
        ) from exc


# ----------------------------------------------------------------------
# OAuth token resolution
# ----------------------------------------------------------------------


_TOKEN_CACHE: dict[str, tuple[str, float]] = {}


def reset_token_cache() -> None:
    """Clear the in-process access-token cache (tests / credential rotation)."""
    _TOKEN_CACHE.clear()


def _credential_identity(credentials: Mapping[str, Any]) -> str:
    return str(
        credentials.get("_credential_id")
        or credentials.get("user")
        or credentials.get("username")
        or credentials.get("refresh_token")
        or "anonymous"
    )


def _token_cache_key(provider: str, credentials: Mapping[str, Any], extra: str = "") -> str:
    material = "|".join(
        (
            provider,
            _credential_identity(credentials),
            str(credentials.get("tenant_id") or ""),
            str(credentials.get("client_id") or ""),
            extra,
        )
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _cached_access_token(key: str) -> str | None:
    cached = _TOKEN_CACHE.get(key)
    if cached and cached[1] > time.monotonic():
        return cached[0]
    if cached:
        _TOKEN_CACHE.pop(key, None)
    return None


def _store_access_token(key: str, token: str, expires_at: float | None) -> None:
    ttl = 3000.0
    if expires_at:
        ttl = max(expires_at - time.time() - 60.0, 30.0)
    _TOKEN_CACHE[key] = (token, time.monotonic() + ttl)


def _has_fresh_access_token(credentials: Mapping[str, Any]) -> bool:
    token = str(credentials.get("access_token") or "").strip()
    if not token:
        return False
    expires_at = credentials.get("expires_at")
    try:
        when = float(expires_at or 0)
    except (TypeError, ValueError):
        return True
    return not when or time.time() + 60.0 < when


def _token_refresh_error(provider: str, exc: Exception) -> PollingError:
    text = str(exc).lower()
    retryable = any(
        marker in text
        for marker in (" 429", " 500", " 502", " 503", " 504", "timeout", "timed out", "unreachable")
    )
    if " 429" in text:
        code = ConnectorErrorCode.RATE_LIMITED
    elif retryable:
        code = ConnectorErrorCode.UNAVAILABLE
    else:
        code = ConnectorErrorCode.AUTH_FAILED
    return PollingError(
        code,
        f"{provider} OAuth refresh failed; reconnect the account in Credentials.",
        retryable=retryable,
        provider=provider,
    )


async def _google_access_token(
    credentials: Mapping[str, Any],
    *,
    http_client: Any,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Return a credential copy with a valid Google access token."""
    creds = dict(credentials or {})
    if not force_refresh and _has_fresh_access_token(creds):
        return creds

    from app.providers.google_service_account import (
        has_service_account,
        mint_service_account_token,
        service_account_cache_key,
    )

    try:
        # Mirror the Google Sheets provider preference: a refresh token bound
        # to the authorizing user wins over a service-account key when both
        # happen to be stored on the credential.  A service account is only
        # the fallback when no user refresh token is present.
        uses_service_account = has_service_account(creds) and not str(
            creds.get("refresh_token") or ""
        ).strip()
    except Exception as exc:
        raise PollingError(
            ConnectorErrorCode.BAD_REQUEST,
            f"Invalid Google service account credentials: {exc}",
            retryable=False,
            provider="google",
        ) from exc

    if uses_service_account:
        sa_key = service_account_cache_key(creds)
        key = _token_cache_key("google-sa", creds, extra=sa_key[-32:])
        if not force_refresh:
            cached = _cached_access_token(key)
            if cached:
                return {**creds, "access_token": cached}
        try:
            token, expires_at = await mint_service_account_token(
                creds, http_client=http_client
            )
        except Exception as exc:
            code = ConnectorErrorCode.AUTH_FAILED
            retryable = False
            try:
                raw_code = getattr(exc, "code", "")
                if raw_code:
                    code = ConnectorErrorCode(raw_code)
                retryable = bool(getattr(exc, "retryable", False))
            except ValueError:
                pass
            raise PollingError(
                code,
                str(exc),
                retryable=retryable,
                provider="google",
            ) from exc
        _store_access_token(key, token, expires_at)
        return {**creds, "access_token": token, "expires_at": expires_at}

    refresh_token = str(creds.get("refresh_token") or "").strip()
    key = _token_cache_key("google", creds, extra=_sha256(refresh_token)[:16])
    if not force_refresh:
        cached = _cached_access_token(key)
        if cached:
            return {**creds, "access_token": cached}

    if not refresh_token:
        raise PollingError(
            ConnectorErrorCode.NOT_CONFIGURED,
            "This trigger needs a Google credential with a refresh_token or "
            f"service_account_json ({_GOOGLE_SCOPES_HINT}); reconnect or add the "
            "service account in Credentials.",
            retryable=False,
            provider="google",
        )

    try:
        from app.config import get_settings

        settings = get_settings()
    except Exception:
        settings = None
    client_id = str(creds.get("client_id") or (getattr(settings, "google_client_id", "") or "")).strip()
    client_secret = str(
        creds.get("client_secret") or (getattr(settings, "google_client_secret", "") or "")
    ).strip()
    if not client_id or not client_secret:
        raise PollingError(
            ConnectorErrorCode.NOT_CONFIGURED,
            "Google OAuth is not configured on the server (GOOGLE_CLIENT_ID / "
            "GOOGLE_CLIENT_SECRET).",
            retryable=False,
            provider="google",
        )

    from app.credentials.oauth_manager import OAuthManager, get_oauth_manager

    refresh_data = {
        **creds,
        "token_url": GOOGLE_TOKEN_URL,
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
    }
    manager = OAuthManager(http_client=http_client) if http_client is not None else get_oauth_manager()
    try:
        refreshed = await manager.refresh(refresh_data)
    except ValueError as exc:
        raise _token_refresh_error("google", exc) from exc
    except Exception as exc:  # network errors from injected clients
        raise _token_refresh_error("google", exc) from exc

    token = str(refreshed.get("access_token") or "").strip()
    if not token:
        raise PollingError(
            ConnectorErrorCode.AUTH_FAILED,
            "Google token response did not contain an access token.",
            retryable=False,
            provider="google",
        )
    expires_at = refreshed.get("expires_at")
    _store_access_token(key, token, float(expires_at) if expires_at else None)
    return {**creds, "access_token": token, "expires_at": expires_at}


def _validate_tenant(tenant: str) -> str:
    value = str(tenant or "").strip()
    if not value or "/" in value or "?" in value or "#" in value or "@" in value:
        raise PollingError(
            ConnectorErrorCode.NOT_CONFIGURED,
            "Microsoft Graph credentials need a valid tenant_id.",
            retryable=False,
            provider="microsoft_graph",
        )
    return value


def _graph_token_url(tenant: str) -> str:
    return GRAPH_TOKEN_URL_TEMPLATE.format(tenant=quote(tenant, safe=".-"))


async def _graph_access_token(
    credentials: Mapping[str, Any],
    *,
    http_client: Any,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Return a credential copy with a valid Microsoft Graph access token.

    Supports both shapes the repository already stores:

    * ``refresh_token`` OAuth connections (authorization-code flow), and
    * the existing ``microsoft_graph`` app credential
      (tenant_id/client_id/client_secret -> client-credentials grant).
    """
    creds = dict(credentials or {})
    if not force_refresh and _has_fresh_access_token(creds):
        return creds

    tenant = _validate_tenant(str(creds.get("tenant_id") or ""))
    client_id = str(creds.get("client_id") or "").strip()
    client_secret = str(creds.get("client_secret") or "").strip()
    if not client_id or not client_secret:
        raise PollingError(
            ConnectorErrorCode.NOT_CONFIGURED,
            "Microsoft Outlook needs a microsoft_graph credential with "
            "tenant_id, client_id and client_secret.",
            retryable=False,
            provider="microsoft_graph",
        )

    token_url = _graph_token_url(tenant)
    refresh_token = str(creds.get("refresh_token") or "").strip()
    key = _token_cache_key(
        "microsoft_graph",
        creds,
        extra=(
            f"{'refresh' if refresh_token else 'client'}:"
            f"{_sha256(refresh_token)[:16] if refresh_token else ''}"
        ),
    )
    if not force_refresh:
        cached = _cached_access_token(key)
        if cached:
            return {**creds, "access_token": cached}

    if refresh_token:
        form = {
            "grant_type": "refresh_token",
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "scope": "https://graph.microsoft.com/.default offline_access",
        }
    elif not force_refresh:
        form = {
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": "https://graph.microsoft.com/.default",
        }
    else:
        form = {
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": "https://graph.microsoft.com/.default",
        }

    try:
        async with _use_client(http_client) as client:
            response = await client.request(
                "POST",
                token_url,
                data=urlencode(form),
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                    "Accept-Encoding": "identity",
                },
                timeout=DEFAULT_TIMEOUT,
            )
    except httpx.TimeoutException as exc:
        raise PollingError(
            ConnectorErrorCode.TIMEOUT,
            "Microsoft token endpoint timed out.",
            retryable=True,
            provider="microsoft_graph",
        ) from exc
    except Exception as exc:
        raise PollingError(
            ConnectorErrorCode.UNAVAILABLE,
            "Microsoft token endpoint is unreachable.",
            retryable=True,
            provider="microsoft_graph",
        ) from exc

    status = int(getattr(response, "status_code", 0) or 0)
    if status >= 400:
        headers = _headers_dict(getattr(response, "headers", None))
        if status == 429:
            code, retryable = ConnectorErrorCode.RATE_LIMITED, True
        elif status >= 500:
            code, retryable = ConnectorErrorCode.UNAVAILABLE, True
        else:
            code, retryable = ConnectorErrorCode.AUTH_FAILED, False
        raise PollingError(
            code,
            f"Microsoft rejected the token request ({status}); reconnect the account.",
            retryable=retryable,
            retry_after=_retry_after_seconds(headers),
            status_code=status,
            provider="microsoft_graph",
        )

    try:
        data = response.json()
        token = str(data["access_token"]).strip()
        expires_in = float(data.get("expires_in", 3600))
    except Exception as exc:
        raise PollingError(
            ConnectorErrorCode.AUTH_FAILED,
            "Microsoft token response was malformed.",
            retryable=False,
            provider="microsoft_graph",
        ) from exc
    if not token:
        raise PollingError(
            ConnectorErrorCode.AUTH_FAILED,
            "Microsoft token response did not contain an access token.",
            retryable=False,
            provider="microsoft_graph",
        )

    expires_at = time.time() + expires_in
    _store_access_token(key, token, expires_at)

    if refresh_token and data.get("refresh_token") and creds.get("_credential_id"):
        # Best-effort rotation persistence; a failure must not break polling.
        try:
            from app.credentials.oauth_manager import get_oauth_manager
            from app.db import get_session

            rotated = {
                **creds,
                "access_token": token,
                "expires_at": expires_at,
                "refresh_token": str(data["refresh_token"]),
            }
            with get_session() as db:
                get_oauth_manager().persist_refresh(
                    db, str(creds.get("_credential_id") or ""), rotated
                )
        except Exception:
            logger.warning(
                "failed to persist rotated Microsoft refresh token for credential %s",
                creds.get("_credential_id"),
                exc_info=True,
            )

    return {**creds, "access_token": token, "expires_at": expires_at}


# ----------------------------------------------------------------------
# Base poller
# ----------------------------------------------------------------------


class NativePoller:
    """Provider poller contract used by the polling daemon."""

    key: str = ""
    provider: str = ""
    credential_type: str | None = None
    default_interval_seconds: int = DEFAULT_INTERVAL
    supports_oauth: bool = False
    reset_status_codes: tuple[int, ...] = ()

    def __init__(
        self,
        options: Mapping[str, Any] | None = None,
        http_client: Any = None,
    ) -> None:
        self.options = dict(options or {})
        self.http_client = http_client

    # -- credential / cursor hooks -------------------------------------

    async def resolve_credentials(
        self, credentials: Mapping[str, Any], *, force_refresh: bool = False
    ) -> dict[str, Any]:
        return dict(credentials or {})

    async def initial_cursor(
        self, credentials: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Seed a durable cursor for a newly registered trigger."""
        return {}

    # -- contract -------------------------------------------------------

    def build_request(
        self, credentials: Mapping[str, Any], cursor: Mapping[str, Any] | None
    ) -> PollRequest:
        raise NotImplementedError

    def parse_response(
        self,
        payload: Any,
        cursor: Mapping[str, Any] | None = None,
    ) -> PollResult:
        raise NotImplementedError

    def dedupe_key(self, item: Mapping[str, Any]) -> str:
        raise NotImplementedError

    # -- execution ------------------------------------------------------

    async def fetch(
        self,
        credentials: Mapping[str, Any],
        cursor: Mapping[str, Any] | str | None = None,
    ) -> PollResult:
        normalized = _normalize_cursor(cursor)
        creds = await self.resolve_credentials(credentials)
        try:
            return await self._fetch_once(creds, normalized)
        except PollingError as exc:
            if exc.status_code == 401 and self.supports_oauth:
                refreshed = await self.resolve_credentials(credentials, force_refresh=True)
                return await self._fetch_once(refreshed, normalized)
            raise

    async def _fetch_once(
        self, credentials: Mapping[str, Any], cursor: dict[str, Any]
    ) -> PollResult:
        request = self.build_request(credentials, cursor)
        parse_cursor = dict(cursor)
        parse_cursor.update(request.cursor_hint or {})
        if request.transport == "imap":
            payload = await self._execute_imap(credentials, request)
            return self.parse_response(payload, parse_cursor)

        payload, headers, status = await self._execute_http(request)
        rate_limit = rate_limit_metadata(headers)
        if status == 304:
            return PollResult(
                items=[],
                next_cursor=dict(parse_cursor),
                metadata={"not_modified": True, "http_status": 304, "rate_limit": rate_limit},
            )
        result = self.parse_response(payload, parse_cursor)
        result.metadata.setdefault("http_status", status)
        if rate_limit:
            result.metadata["rate_limit"] = rate_limit
        return result

    async def _execute_http(
        self, request: PollRequest
    ) -> tuple[Any, dict[str, str], int]:
        kwargs: dict[str, Any] = {
            "headers": request.headers or {},
            "timeout": request.timeout,
        }
        if request.params:
            kwargs["params"] = request.params
        if request.body is not None:
            if request.body_format == "json":
                kwargs["json"] = request.body
            elif request.body_format == "form":
                kwargs["data"] = (
                    urlencode(request.body)
                    if isinstance(request.body, dict)
                    else request.body
                )
            else:
                kwargs["content"] = request.body
        try:
            async with _use_client(self.http_client) as client:
                response = await client.request(request.method, request.url, **kwargs)
        except PollingError:
            raise
        except httpx.TimeoutException as exc:
            raise PollingError(
                ConnectorErrorCode.TIMEOUT,
                f"{self.provider} request timed out.",
                retryable=True,
                provider=self.provider,
            ) from exc
        except Exception as exc:
            raise PollingError(
                ConnectorErrorCode.UNAVAILABLE,
                f"{self.provider} endpoint is unreachable.",
                retryable=True,
                provider=self.provider,
            ) from exc

        status = int(getattr(response, "status_code", 0) or 0)
        headers = _headers_dict(getattr(response, "headers", None))
        raise_for_status(response, self.provider, reset_on=self.reset_status_codes)
        payload = self._decode_response(response)
        return payload, headers, status

    def _decode_response(self, response: Any) -> Any:
        try:
            return response.json()
        except Exception as exc:
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                f"{self.provider} returned a non-JSON response.",
                retryable=False,
                provider=self.provider,
            ) from exc

    async def _execute_imap(
        self, credentials: Mapping[str, Any], request: PollRequest
    ) -> Any:
        raise PollingError(
            ConnectorErrorCode.NOT_CONFIGURED,
            f"{self.provider} does not implement an IMAP transport.",
            retryable=False,
            provider=self.provider,
        )


# ----------------------------------------------------------------------
# Gmail
# ----------------------------------------------------------------------


class GmailPoller(NativePoller):
    """Gmail ``messages.list`` with an optional ``history.list`` cursor.

    Registration seeds ``history_id`` through :meth:`initial_cursor`.  When a
    history id is present the poller uses ``users.history.list`` and advances
    the cursor to the response's ``historyId``.  Without one it falls back to
    ``messages.list`` with a search query; dedupe by message id keeps repeated
    results safe while the history id is being bootstrapped.
    """

    key = "gmail_trigger"
    provider = "gmail"
    credential_type = "gmail"
    supports_oauth = True

    async def resolve_credentials(
        self, credentials: Mapping[str, Any], *, force_refresh: bool = False
    ) -> dict[str, Any]:
        return await _google_access_token(
            credentials, http_client=self.http_client, force_refresh=force_refresh
        )

    async def initial_cursor(
        self, credentials: Mapping[str, Any]
    ) -> dict[str, Any]:
        creds = await self.resolve_credentials(credentials)
        token = str(creds.get("access_token") or "").strip()
        if not token:
            raise PollingError(
                ConnectorErrorCode.AUTH_FAILED,
                "Gmail credential did not produce an access token.",
                retryable=False,
                provider=self.provider,
            )
        async with _use_client(self.http_client) as client:
            payload = await _request_json(
                client,
                "GET",
                GMAIL_PROFILE_URL,
                headers=self._auth_headers(token),
                timeout=float(self.options.get("timeout_seconds") or DEFAULT_TIMEOUT),
            )
        history_id = str(payload.get("historyId") or "").strip() if isinstance(payload, dict) else ""
        if not history_id:
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Gmail profile did not return a historyId.",
                retryable=False,
                provider=self.provider,
            )
        return {"history_id": history_id}

    @staticmethod
    def _auth_headers(token: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Accept-Encoding": "identity",
        }

    def _cfg_int(self, name: str, default: int, low: int, high: int) -> int:
        try:
            value = int(self.options.get(name, default))
        except (TypeError, ValueError):
            value = default
        return min(max(value, low), high)

    def build_request(
        self, credentials: Mapping[str, Any], cursor: Mapping[str, Any] | None
    ) -> PollRequest:
        cursor = cursor or {}
        token = str(credentials.get("access_token") or "").strip()
        if not token:
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Gmail needs an OAuth access token; resolve credentials first.",
                retryable=False,
                provider=self.provider,
            )
        max_results = self._cfg_int("max_results", 50, 1, 100)
        query = str(self.options.get("query") or "").strip()
        history_id = str(cursor.get("history_id") or "").strip()
        start_history_id = str(cursor.get("start_history_id") or "").strip() or history_id
        page_token = str(cursor.get("page_token") or "").strip()

        if history_id:
            params: dict[str, Any] = {
                "startHistoryId": start_history_id,
                "historyTypes": "messageAdded",
                "maxResults": max_results,
            }
            if page_token:
                params["pageToken"] = page_token
            if self.options.get("label_ids"):
                labels = self.options.get("label_ids")
                if isinstance(labels, str):
                    labels = [labels]
                first = str((labels or [""])[0] or "").strip()
                if first:
                    params["labelId"] = first
            return PollRequest(
                method="GET",
                url=GMAIL_HISTORY_URL,
                headers=self._auth_headers(token),
                params=params,
                timeout=float(self.options.get("timeout_seconds") or DEFAULT_TIMEOUT),
            )

        params = {"maxResults": max_results}
        if query:
            params["q"] = query
        if page_token:
            params["pageToken"] = page_token
        if self.options.get("include_spam_trash"):
            params["includeSpamTrash"] = "true"
        labels = self.options.get("label_ids")
        if labels:
            if isinstance(labels, str):
                labels = [labels]
            labels = [str(label) for label in labels if str(label).strip()]
            if labels:
                params["labelIds"] = labels
        return PollRequest(
            method="GET",
            url=GMAIL_MESSAGES_URL,
            headers=self._auth_headers(token),
            params=params,
            timeout=float(self.options.get("timeout_seconds") or DEFAULT_TIMEOUT),
        )

    async def _fetch_once(
        self, credentials: Mapping[str, Any], cursor: dict[str, Any]
    ) -> PollResult:
        if not cursor and not str(self.options.get("query") or "").strip():
            # First poll with no search filter: seed historyId from the
            # mailbox profile so the trigger starts from "now" instead of
            # replaying an unbounded messages.list result set.  A configured
            # query deliberately keeps messages.list mode (history.list has
            # no free-text search).
            cursor = {**cursor, **await self.initial_cursor(credentials)}
        try:
            return await super()._fetch_once(credentials, cursor)
        except PollingError as exc:
            if cursor.get("history_id") and exc.status_code in (404, 410):
                exc.reset_cursor = True
            raise

    def parse_response(
        self,
        payload: Any,
        cursor: Mapping[str, Any] | None = None,
    ) -> PollResult:
        cursor = cursor or {}
        if not isinstance(payload, dict):
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Gmail returned a non-object payload.",
                retryable=False,
                provider=self.provider,
            )
        history = payload.get("history")
        items: list[dict[str, Any]] = []
        is_history_response = (
            isinstance(history, list)
            or "historyId" in payload
            or bool(cursor.get("history_id"))
        )
        if is_history_response:
            seen: set[str] = set()
            for record in history if isinstance(history, list) else []:
                if not isinstance(record, dict):
                    continue
                added = record.get("messagesAdded")
                if isinstance(added, list):
                    for entry in added:
                        message = entry.get("message") if isinstance(entry, dict) else None
                        if isinstance(message, dict):
                            message_id = str(message.get("id") or "").strip()
                            if message_id and message_id not in seen:
                                seen.add(message_id)
                                items.append({**message, "history_id": record.get("id")})
            next_cursor: dict[str, Any] = {}
            latest_history = str(payload.get("historyId") or "").strip()
            page_token = str(payload.get("nextPageToken") or "").strip()
            if page_token:
                next_cursor = {
                    "history_id": latest_history or cursor.get("history_id"),
                    "start_history_id": cursor.get("start_history_id")
                    or cursor.get("history_id")
                    or latest_history,
                    "page_token": page_token,
                }
            else:
                next_cursor = {
                    "history_id": latest_history or cursor.get("history_id"),
                }
                if next_cursor["history_id"] is None:
                    next_cursor.pop("history_id")
            return PollResult(
                items=items,
                next_cursor=next_cursor,
                metadata={"raw_count": len(items), "mode": "history"},
            )

        messages = payload.get("messages")
        if messages is None:
            messages = []
        if not isinstance(messages, list):
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Gmail messages.list returned an invalid 'messages' field.",
                retryable=False,
                provider=self.provider,
            )
        normalized: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for message in messages:
            if not isinstance(message, dict):
                continue
            message_id = str(message.get("id") or "").strip()
            if message_id and message_id in seen_ids:
                continue
            if message_id:
                seen_ids.add(message_id)
            normalized.append(message)
        next_cursor = {}
        page_token = str(payload.get("nextPageToken") or "").strip()
        if page_token:
            next_cursor["page_token"] = page_token
        return PollResult(
            items=normalized,
            next_cursor=next_cursor,
            metadata={"raw_count": len(normalized), "mode": "messages"},
        )

    def dedupe_key(self, item: Mapping[str, Any]) -> str:
        message_id = str(item.get("id") or "").strip()
        if message_id:
            return f"gmail:message:{message_id}"
        return _key(
            "gmail:message",
            {
                "thread": item.get("threadId"),
                "label_ids": item.get("labelIds"),
                "snippet": item.get("snippet"),
            },
        )


# ----------------------------------------------------------------------
# Google Calendar
# ----------------------------------------------------------------------


class GoogleCalendarPoller(NativePoller):
    """Calendar ``events.list`` with a durable ``syncToken`` cursor."""

    key = "google_calendar_trigger"
    provider = "google_calendar"
    credential_type = "google_calendar"
    supports_oauth = True
    reset_status_codes = (410,)

    async def resolve_credentials(
        self, credentials: Mapping[str, Any], *, force_refresh: bool = False
    ) -> dict[str, Any]:
        return await _google_access_token(
            credentials, http_client=self.http_client, force_refresh=force_refresh
        )

    def _cfg_int(self, name: str, default: int, low: int, high: int) -> int:
        try:
            value = int(self.options.get(name, default))
        except (TypeError, ValueError):
            value = default
        return min(max(value, low), high)

    @staticmethod
    def _auth_headers(token: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Accept-Encoding": "identity",
        }

    def build_request(
        self, credentials: Mapping[str, Any], cursor: Mapping[str, Any] | None
    ) -> PollRequest:
        cursor = cursor or {}
        token = str(credentials.get("access_token") or "").strip()
        if not token:
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Google Calendar needs an OAuth access token; resolve credentials first.",
                retryable=False,
                provider=self.provider,
            )
        calendar_id = str(self.options.get("calendar_id") or "primary").strip() or "primary"
        max_results = self._cfg_int("max_results", 250, 1, 2500)
        sync_token = str(cursor.get("sync_token") or "").strip()
        page_token = str(cursor.get("page_token") or "").strip()

        params: dict[str, Any] = {
            "singleEvents": "true",
            "showDeleted": "true",
            "maxResults": max_results,
        }
        hint: dict[str, Any] = {}
        if sync_token:
            params["syncToken"] = sync_token
        else:
            window_start = str(cursor.get("window_start") or "").strip()
            if not window_start:
                days = self._cfg_int("lookback_days", 7, 1, 365)
                window_start = (
                    datetime.now(UTC) - timedelta(days=days)
                ).isoformat().replace("+00:00", "Z")
                hint["window_start"] = window_start
            params["timeMin"] = window_start
            params["orderBy"] = "startTime"
        if page_token:
            params["pageToken"] = page_token
        encoded_calendar = quote(calendar_id, safe=".-_~")
        return PollRequest(
            method="GET",
            url=f"{GOOGLE_CALENDAR_API_BASE}/calendars/{encoded_calendar}/events",
            headers=self._auth_headers(token),
            params=params,
            timeout=float(self.options.get("timeout_seconds") or DEFAULT_TIMEOUT),
            cursor_hint=hint,
        )

    def parse_response(
        self,
        payload: Any,
        cursor: Mapping[str, Any] | None = None,
    ) -> PollResult:
        cursor = cursor or {}
        if not isinstance(payload, dict):
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Google Calendar returned a non-object payload.",
                retryable=False,
                provider=self.provider,
            )
        raw_items = payload.get("items")
        if raw_items is None:
            raw_items = []
        if not isinstance(raw_items, list):
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Google Calendar returned an invalid 'items' field.",
                retryable=False,
                provider=self.provider,
            )
        items: list[dict[str, Any]] = []
        cancelled = 0
        for event in raw_items:
            if not isinstance(event, dict):
                continue
            if str(event.get("status") or "").lower() == "cancelled":
                cancelled += 1
                continue
            items.append(event)

        next_cursor = dict(cursor)
        sync_token = str(payload.get("nextSyncToken") or "").strip()
        page_token = str(payload.get("nextPageToken") or "").strip()
        if sync_token:
            next_cursor = {"sync_token": sync_token}
        elif page_token:
            next_cursor["page_token"] = page_token
            if sync_token:
                next_cursor["sync_token"] = sync_token
        else:
            next_cursor.pop("page_token", None)
        return PollResult(
            items=items,
            next_cursor=next_cursor,
            metadata={
                "raw_count": len(raw_items),
                "cancelled_count": cancelled,
                "mode": "sync" if cursor.get("sync_token") else "full",
            },
        )

    def dedupe_key(self, item: Mapping[str, Any]) -> str:
        event_id = str(item.get("id") or "").strip()
        updated = str(item.get("updated") or item.get("etag") or "").strip()
        if event_id and updated:
            return f"calendar:event:{event_id}:{updated}"
        if event_id:
            return f"calendar:event:{event_id}"
        return _key("calendar:event", item)


# ----------------------------------------------------------------------
# Microsoft Outlook (Graph mail delta)
# ----------------------------------------------------------------------


def _assert_graph_url(url: str) -> str:
    parsed = urlparse(url)
    if (
        parsed.scheme.lower() != "https"
        or (parsed.hostname or "").lower() != "graph.microsoft.com"
        or parsed.username
        or parsed.password
    ):
        raise PollingError(
            ConnectorErrorCode.BAD_REQUEST,
            "Microsoft Graph delta link must point at graph.microsoft.com.",
            retryable=False,
            provider="microsoft_graph",
        )
    return url


class MicrosoftOutlookPoller(NativePoller):
    """Graph mail delta query with ``@odata.deltaLink`` cursor semantics."""

    key = "microsoft_outlook_trigger"
    provider = "microsoft_graph"
    credential_type = "microsoft_graph"
    supports_oauth = True
    reset_status_codes = (410,)

    async def resolve_credentials(
        self, credentials: Mapping[str, Any], *, force_refresh: bool = False
    ) -> dict[str, Any]:
        mailbox = str(self.options.get("mailbox") or "").strip()
        if not credentials.get("refresh_token") and not mailbox:
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Outlook trigger needs a delegated OAuth credential with a "
                "refresh_token, or a 'mailbox' option for an app-only "
                "microsoft_graph credential.",
                retryable=False,
                provider=self.provider,
            )
        return await _graph_access_token(
            credentials, http_client=self.http_client, force_refresh=force_refresh
        )

    def _cfg_int(self, name: str, default: int, low: int, high: int) -> int:
        try:
            value = int(self.options.get(name, default))
        except (TypeError, ValueError):
            value = default
        return min(max(value, low), high)

    @staticmethod
    def _auth_headers(token: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Accept-Encoding": "identity",
        }

    def build_request(
        self, credentials: Mapping[str, Any], cursor: Mapping[str, Any] | None
    ) -> PollRequest:
        cursor = cursor or {}
        token = str(credentials.get("access_token") or "").strip()
        if not token:
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Microsoft Outlook needs an OAuth access token; resolve credentials first.",
                retryable=False,
                provider=self.provider,
            )
        delta_link = str(cursor.get("delta_link") or "").strip()
        next_link = str(cursor.get("next_link") or "").strip()
        headers = self._auth_headers(token)
        if delta_link:
            return PollRequest(
                method="GET",
                url=_assert_graph_url(delta_link),
                headers=headers,
                timeout=float(self.options.get("timeout_seconds") or DEFAULT_TIMEOUT),
            )
        if next_link:
            return PollRequest(
                method="GET",
                url=_assert_graph_url(next_link),
                headers=headers,
                timeout=float(self.options.get("timeout_seconds") or DEFAULT_TIMEOUT),
            )

        folder = str(self.options.get("folder") or "Inbox").strip() or "Inbox"
        encoded_folder = quote(folder, safe="")
        mailbox = str(self.options.get("mailbox") or "").strip()
        if mailbox:
            mailbox_path = f"/users/{quote(mailbox, safe='')}"
        elif credentials.get("refresh_token"):
            mailbox_path = "/me"
        else:
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                "App-only Outlook polling needs a 'mailbox' option "
                "(user principal name or id) because Graph /me is delegated-only.",
                retryable=False,
                provider=self.provider,
            )
        top = self._cfg_int("max_results", 50, 1, 200)
        params = {
            "$top": top,
            "$select": (
                "id,subject,from,receivedDateTime,isRead,bodyPreview,"
                "webLink,lastModifiedDateTime"
            ),
        }
        return PollRequest(
            method="GET",
            url=f"{GRAPH_API_BASE}{mailbox_path}/mailFolders/{encoded_folder}/messages/delta",
            headers=headers,
            params=params,
            timeout=float(self.options.get("timeout_seconds") or DEFAULT_TIMEOUT),
        )

    def parse_response(
        self,
        payload: Any,
        cursor: Mapping[str, Any] | None = None,
    ) -> PollResult:
        cursor = cursor or {}
        if not isinstance(payload, dict):
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Microsoft Graph returned a non-object payload.",
                retryable=False,
                provider=self.provider,
            )
        raw_items = payload.get("value")
        if raw_items is None:
            raw_items = []
        if not isinstance(raw_items, list):
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Microsoft Graph returned an invalid 'value' field.",
                retryable=False,
                provider=self.provider,
            )
        items = [
            item
            for item in raw_items
            if isinstance(item, dict) and item.get("@removed") is None
        ]
        next_cursor = dict(cursor)
        delta_link = str(payload.get("@odata.deltaLink") or "").strip()
        next_link = str(payload.get("@odata.nextLink") or "").strip()
        if delta_link:
            next_cursor = {"delta_link": _assert_graph_url(delta_link)}
        elif next_link:
            next_cursor = dict(cursor)
            next_cursor["next_link"] = _assert_graph_url(next_link)
        else:
            # Never loop on a consumed pagination link.
            next_cursor.pop("next_link", None)
        return PollResult(
            items=items,
            next_cursor=next_cursor,
            metadata={
                "raw_count": len(raw_items),
                "mode": "delta",
                "removed_count": len(raw_items) - len(items),
            },
        )

    def dedupe_key(self, item: Mapping[str, Any]) -> str:
        message_id = str(item.get("id") or "").strip()
        if message_id:
            # Delta also reports read/move updates; a "new mail" trigger must
            # not re-fire for the same message when its flags change.
            return f"outlook:message:{message_id}"
        return _key("outlook:message", item)


# ----------------------------------------------------------------------
# IMAP
# ----------------------------------------------------------------------


def _imap_connect(credentials: Mapping[str, Any], *, timeout: float) -> imaplib.IMAP4:
    host = str(credentials.get("host") or "").strip()
    port = int(credentials.get("port") or 993)
    if credentials.get("use_tls", True):
        return imaplib.IMAP4_SSL(host, port, timeout=timeout)
    return imaplib.IMAP4(host, port, timeout=timeout)


def _imap_raw_message(fetched: Any) -> bytes | None:
    for part in fetched or []:
        if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], bytes):
            return part[1]
        if isinstance(part, list):
            nested = _imap_raw_message(part)
            if nested:
                return nested
    return None


def _imap_body_text(message: Any) -> str:
    if message.is_multipart():
        fallback = ""
        for part in message.walk():
            if part.get_content_maintype() != "text":
                continue
            try:
                text = part.get_content()
            except Exception:
                continue
            if not isinstance(text, str):
                continue
            if part.get_content_subtype() == "plain":
                return text[:100_000]
            if not fallback:
                fallback = text
        return fallback[:100_000]
    try:
        content = message.get_content()
    except Exception:
        return ""
    return (content if isinstance(content, str) else "")[:100_000]


def _parse_imap_message(raw: bytes, uid: int) -> dict[str, Any]:
    message = message_from_bytes(raw, policy=email_policy.default)
    return {
        "uid": uid,
        "message_id": str(message.get("Message-ID") or "").strip(),
        "from": str(message.get("From") or ""),
        "to": str(message.get("To") or ""),
        "subject": str(message.get("Subject") or ""),
        "date": str(message.get("Date") or ""),
        "body_text": _imap_body_text(message),
    }


def _uidvalidity(client: imaplib.IMAP4) -> str:
    try:
        _code, values = client.response("UIDVALIDITY")
    except Exception:
        return ""
    if not values:
        return ""
    value = values[0]
    if isinstance(value, bytes):
        return value.decode("ascii", errors="replace").strip()
    return str(value or "").strip()


def _fetch_imap_sync(
    credentials: Mapping[str, Any], request: PollRequest
) -> dict[str, Any]:
    params = request.params
    folder = str(params.get("folder") or "INBOX")
    criteria = str(params.get("criteria") or "UNSEEN")
    last_uid = int(params.get("last_uid") or 0)
    previous_uidvalidity = str(params.get("uidvalidity") or "")
    limit = int(params.get("limit") or 20)
    mark_seen = bool(params.get("mark_seen"))
    username = str(credentials.get("username") or "")
    password = str(credentials.get("password") or "")

    try:
        client = _imap_connect(credentials, timeout=request.timeout)
    except (OSError, imaplib.IMAP4.error) as exc:
        raise PollingError(
            ConnectorErrorCode.UNAVAILABLE,
            "IMAP connection failed.",
            retryable=True,
            provider="email_read_imap",
        ) from exc

    try:
        try:
            client.login(username, password)
        except imaplib.IMAP4.error as exc:
            raise PollingError(
                ConnectorErrorCode.AUTH_FAILED,
                "IMAP login failed; check the mailbox credential.",
                retryable=False,
                provider="email_read_imap",
            ) from exc

        escaped_folder = folder.replace('"', '\\"')
        status, _ = client.select(f'"{escaped_folder}"', readonly=not mark_seen)
        if status != "OK":
            raise PollingError(
                ConnectorErrorCode.NOT_FOUND,
                f"IMAP folder '{folder}' is unavailable.",
                retryable=False,
                provider="email_read_imap",
            )

        current_uidvalidity = _uidvalidity(client)
        reset = bool(
            previous_uidvalidity
            and current_uidvalidity
            and previous_uidvalidity != current_uidvalidity
        )
        if reset:
            last_uid = 0

        status, data = client.uid("SEARCH", cast(str, None), criteria)
        if status != "OK":
            raise PollingError(
                ConnectorErrorCode.UNAVAILABLE,
                "IMAP search failed.",
                retryable=True,
                provider="email_read_imap",
            )
        raw_uids = (data[0] if data else b"") or b""
        uids: list[int] = []
        for value in raw_uids.split():
            try:
                uid = int(value)
            except (TypeError, ValueError):
                continue
            if uid > last_uid:
                uids.append(uid)
        uids = sorted(set(uids))[: max(limit, 1)]

        items: list[dict[str, Any]] = []
        max_uid = last_uid
        for uid in uids:
            status, fetched = client.uid("FETCH", str(uid), "(UID RFC822)")
            if status != "OK":
                break
            raw = _imap_raw_message(fetched)
            if raw is None:
                break
            item = _parse_imap_message(raw, uid)
            items.append(item)
            max_uid = max(max_uid, uid)
            if mark_seen:
                try:
                    client.uid("STORE", str(uid), "+FLAGS", r"(\Seen)")
                except imaplib.IMAP4.error:
                    pass

        return {
            "folder": folder,
            "items": items,
            "uidvalidity": current_uidvalidity or previous_uidvalidity,
            "last_uid": max_uid,
            "reset": reset,
            "criteria": criteria,
        }
    except PollingError:
        raise
    except (OSError, imaplib.IMAP4.error) as exc:
        raise PollingError(
            ConnectorErrorCode.UNAVAILABLE,
            "IMAP read failed.",
            retryable=True,
            provider="email_read_imap",
        ) from exc
    finally:
        try:
            client.close()
        except Exception:
            pass
        try:
            client.logout()
        except Exception:
            pass


class EmailReadImapPoller(NativePoller):
    """Stateful IMAP poller using UIDVALIDITY + last-UID cursor semantics."""

    key = "email_read_imap"
    provider = "email_read_imap"
    credential_type = "imap"

    def _cfg_int(self, name: str, default: int, low: int, high: int) -> int:
        try:
            value = int(self.options.get(name, default))
        except (TypeError, ValueError):
            value = default
        return min(max(value, low), high)

    def build_request(
        self, credentials: Mapping[str, Any], cursor: Mapping[str, Any] | None
    ) -> PollRequest:
        cursor = cursor or {}
        host = str(credentials.get("host") or "").strip()
        username = str(credentials.get("username") or "").strip()
        password = str(credentials.get("password") or "")
        if not host or not username or not password:
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                "The IMAP trigger needs an imap credential (host, username, password).",
                retryable=False,
                provider=self.provider,
            )
        use_tls = bool(credentials.get("use_tls", True))
        try:
            port = int(credentials.get("port") or (993 if use_tls else 143))
        except (TypeError, ValueError):
            port = 993 if use_tls else 143
        folder = str(self.options.get("folder") or cursor.get("mailbox") or "INBOX").strip() or "INBOX"
        unseen_only = bool(self.options.get("unseen_only", True))
        criteria = "UNSEEN" if unseen_only else "ALL"
        last_uid = 0
        try:
            last_uid = int(cursor.get("last_uid") or 0)
        except (TypeError, ValueError):
            last_uid = 0
        timeout = float(self.options.get("timeout_seconds") or DEFAULT_TIMEOUT)
        scheme = "imaps" if use_tls else "imap"
        return PollRequest(
            method="IMAP",
            url=f"{scheme}://{host}:{port}/{quote(folder, safe='')}",
            params={
                "folder": folder,
                "criteria": criteria,
                "last_uid": last_uid,
                "uidvalidity": str(cursor.get("uidvalidity") or ""),
                "limit": self._cfg_int("limit", 20, 1, 200),
                "mark_seen": bool(self.options.get("mark_seen", False)),
            },
            transport="imap",
            timeout=timeout,
        )

    async def _execute_imap(
        self, credentials: Mapping[str, Any], request: PollRequest
    ) -> Any:
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(_fetch_imap_sync, credentials, request),
                timeout=request.timeout + 10.0,
            )
        except asyncio.TimeoutError as exc:
            raise PollingError(
                ConnectorErrorCode.TIMEOUT,
                "IMAP read timed out.",
                retryable=True,
                provider=self.provider,
            ) from exc

    def parse_response(
        self,
        payload: Any,
        cursor: Mapping[str, Any] | None = None,
    ) -> PollResult:
        cursor = cursor or {}
        if isinstance(payload, dict):
            raw_items = payload.get("items") or []
            folder = str(payload.get("folder") or cursor.get("mailbox") or "INBOX")
            uidvalidity = str(payload.get("uidvalidity") or cursor.get("uidvalidity") or "")
            last_uid = payload.get("last_uid", cursor.get("last_uid", 0))
            reset = bool(payload.get("reset"))
        elif isinstance(payload, list):
            raw_items = payload
            folder = str(cursor.get("mailbox") or "INBOX")
            uidvalidity = str(cursor.get("uidvalidity") or "")
            last_uid = cursor.get("last_uid", 0)
            reset = False
        else:
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "IMAP poller received an invalid payload.",
                retryable=False,
                provider=self.provider,
            )
        if not isinstance(raw_items, list):
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "IMAP poller received an invalid item list.",
                retryable=False,
                provider=self.provider,
            )
        items = [item for item in raw_items if isinstance(item, dict)]
        try:
            last_uid_int = int(last_uid or 0)
        except (TypeError, ValueError):
            last_uid_int = 0
        next_cursor = {
            "mailbox": folder,
            "uidvalidity": uidvalidity,
            "last_uid": last_uid_int,
        }
        if not uidvalidity:
            next_cursor.pop("uidvalidity")
        return PollResult(
            items=items,
            next_cursor=next_cursor,
            metadata={"raw_count": len(items), "uidvalidity_reset": reset},
        )

    def dedupe_key(self, item: Mapping[str, Any]) -> str:
        message_id = str(item.get("message_id") or "").strip()
        if message_id:
            return f"imap:message:{message_id}"
        return _key(
            "imap:message",
            {
                "uid": item.get("uid"),
                "subject": item.get("subject"),
                "date": item.get("date"),
                "from": item.get("from"),
            },
        )


# ----------------------------------------------------------------------
# RSS / Atom
# ----------------------------------------------------------------------


def _local_name(tag: Any) -> str:
    text = str(tag or "")
    return text.rsplit("}", 1)[-1].lower()


def _child(element: Any, *names: str) -> Any:
    wanted = {name.lower() for name in names}
    for child in list(element):
        if _local_name(child.tag) in wanted:
            return child
    return None


def _child_text(element: Any, *names: str) -> str:
    child = _child(element, *names)
    if child is None:
        return ""
    text = "".join(child.itertext()).strip()
    return text[:20_000]


def _atom_link(entry: Any) -> str:
    candidates = []
    for child in list(entry):
        if _local_name(child.tag) != "link":
            continue
        href = str(child.get("href") or "").strip()
        if href:
            candidates.append((str(child.get("rel") or "alternate").lower(), href))
    for rel, href in candidates:
        if rel == "alternate":
            return href
    return candidates[0][1] if candidates else ""


def _rss_link(entry: Any) -> str:
    atom = _atom_link(entry)
    if atom:
        return atom
    return _child_text(entry, "link")


def _rss_entries(root: Any) -> list[Any]:
    root_name = _local_name(root.tag)
    if root_name in ("rss", "rdf"):
        channel = _child(root, "channel")
        if channel is not None:
            entries = [child for child in list(channel) if _local_name(child.tag) in ("item", "entry")]
            if entries:
                return entries
        return [child for child in list(root) if _local_name(child.tag) in ("item", "entry")]
    if root_name == "feed":
        return [child for child in list(root) if _local_name(child.tag) == "entry"]
    # Some feeds omit the expected root; accept direct item/entry children.
    return [child for child in list(root) if _local_name(child.tag) in ("item", "entry")]


class RssFeedReadPoller(NativePoller):
    """RSS 2.0 / Atom poller with ETag/Last-Modified conditional GETs."""

    key = "rss_feed_read_trigger"
    provider = "rss_feed"
    credential_type = None

    def build_request(
        self, credentials: Mapping[str, Any], cursor: Mapping[str, Any] | None
    ) -> PollRequest:
        cursor = cursor or {}
        url = str(self.options.get("url") or credentials.get("url") or "").strip()
        parsed = urlparse(url)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            raise PollingError(
                ConnectorErrorCode.BAD_REQUEST,
                "RSS trigger requires a valid http(s) feed URL.",
                retryable=False,
                provider=self.provider,
            )
        if parsed.username or parsed.password:
            raise PollingError(
                ConnectorErrorCode.BAD_REQUEST,
                "Feed credentials in the URL are not allowed; use an RSS credential.",
                retryable=False,
                provider=self.provider,
            )
        headers = {
            "Accept": (
                "application/rss+xml, application/atom+xml, application/xml;q=0.9, "
                "*/*;q=0.8"
            ),
            "Accept-Encoding": "identity",
            "User-Agent": "Flowsmith-RSS-Poller/1.0",
        }
        etag = str(cursor.get("etag") or "").strip()
        last_modified = str(cursor.get("last_modified") or "").strip()
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified
        username = str(credentials.get("username") or "").strip()
        password = str(credentials.get("password") or "")
        token = str(
            credentials.get("bearer_token") or credentials.get("token") or ""
        ).strip()
        if username and password:
            encoded = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {encoded}"
        elif token:
            headers["Authorization"] = f"Bearer {token}"
        api_key = str(credentials.get("api_key") or "").strip()
        if api_key:
            headers["X-Api-Key"] = api_key
        return PollRequest(
            method="GET",
            url=url,
            headers=headers,
            timeout=float(self.options.get("timeout_seconds") or 20.0),
        )

    def _decode_response(self, response: Any) -> Any:
        headers = _headers_dict(getattr(response, "headers", None))
        content = getattr(response, "content", None)
        if content is None:
            content = getattr(response, "text", "")
        return {"content": content, "headers": headers}

    def parse_response(
        self,
        payload: Any,
        cursor: Mapping[str, Any] | None = None,
    ) -> PollResult:
        cursor = cursor or {}
        headers: dict[str, str] = {}
        if isinstance(payload, dict) and "content" in payload:
            content = payload.get("content")
            headers = _headers_dict(payload.get("headers"))
        else:
            content = payload
        if isinstance(content, str):
            content = content.encode("utf-8", errors="replace")
        if not isinstance(content, (bytes, bytearray)):
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "RSS poller received an invalid body.",
                retryable=False,
                provider=self.provider,
            )
        if len(content) > MAX_HTTP_BYTES:
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "RSS feed exceeds the 2 MB response cap.",
                retryable=False,
                provider=self.provider,
            )
        try:
            root = _safe_xml_fromstring(bytes(content))
        except Exception as exc:
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "RSS/Atom XML could not be parsed.",
                retryable=False,
                provider=self.provider,
            ) from exc

        entries = _rss_entries(root)
        items: list[dict[str, Any]] = []
        limit = self._cfg_int("limit", 20, 1, 200)
        for entry in entries[:limit]:
            item = {
                "title": _child_text(entry, "title"),
                "link": _rss_link(entry),
                "description": _child_text(
                    entry, "description", "summary", "content", "encoded"
                ),
                "published": _child_text(
                    entry, "pubdate", "published", "updated", "date"
                ),
                "guid": _child_text(entry, "guid", "id"),
                "author": _child_text(entry, "author", "creator"),
            }
            items.append(item)

        next_cursor: dict[str, Any] = {}
        etag = headers.get("etag") or str(cursor.get("etag") or "")
        last_modified = headers.get("last-modified") or str(
            cursor.get("last_modified") or ""
        )
        if etag:
            next_cursor["etag"] = etag
        if last_modified:
            next_cursor["last_modified"] = last_modified
        return PollResult(
            items=items,
            next_cursor=next_cursor,
            metadata={"raw_count": len(items), "entry_count": len(entries)},
        )

    def dedupe_key(self, item: Mapping[str, Any]) -> str:
        guid = str(item.get("guid") or "").strip()
        if guid:
            return f"rss:guid:{_sha256(guid)}"
        link = str(item.get("link") or "").strip()
        if link:
            return f"rss:link:{_sha256(link)}"
        return _key(
            "rss:item",
            {
                "title": item.get("title"),
                "published": item.get("published"),
                "description": item.get("description"),
            },
        )

    def _cfg_int(self, name: str, default: int, low: int, high: int) -> int:
        try:
            value = int(self.options.get(name, default))
        except (TypeError, ValueError):
            value = default
        return min(max(value, low), high)


# ----------------------------------------------------------------------
# Registry and daemon-facing helpers
# ----------------------------------------------------------------------


_POLLERS: dict[str, type[NativePoller]] = {
    GmailPoller.key: GmailPoller,
    GoogleCalendarPoller.key: GoogleCalendarPoller,
    MicrosoftOutlookPoller.key: MicrosoftOutlookPoller,
    EmailReadImapPoller.key: EmailReadImapPoller,
    RssFeedReadPoller.key: RssFeedReadPoller,
}

#: Node type -> poller key.  Node types are exact provider trigger keys.
NATIVE_POLLER_NODE_TYPES: dict[str, str] = {
    "gmail_trigger": GmailPoller.key,
    "google_calendar_trigger": GoogleCalendarPoller.key,
    "microsoft_outlook_trigger": MicrosoftOutlookPoller.key,
    "email_read_imap": EmailReadImapPoller.key,
    "rss_feed_read_trigger": RssFeedReadPoller.key,
}

#: Options copied from node parameters into the poller.  Anything not listed
#: (including ``interval_seconds``) is daemon configuration, not provider
#: configuration.
_NODE_OPTION_FIELDS: dict[str, tuple[str, ...]] = {
    "gmail_trigger": ("query", "max_results", "include_spam_trash", "label_ids", "timeout_seconds"),
    "google_calendar_trigger": ("calendar_id", "lookback_days", "max_results", "timeout_seconds"),
    "microsoft_outlook_trigger": ("folder", "mailbox", "max_results", "timeout_seconds"),
    "email_read_imap": ("folder", "unseen_only", "limit", "mark_seen", "timeout_seconds"),
    "rss_feed_read_trigger": ("url", "limit", "timeout_seconds"),
}


def get_native_poller(
    poller_key: str,
    *,
    options: Mapping[str, Any] | None = None,
    http_client: Any = None,
) -> NativePoller:
    cls = _POLLERS.get(str(poller_key or ""))
    if cls is None:
        raise PollingError(
            ConnectorErrorCode.NOT_CONFIGURED,
            f"No native poller is implemented for '{poller_key}'. "
            f"Supported: {', '.join(sorted(_POLLERS))}.",
            retryable=False,
            provider=str(poller_key or ""),
        )
    return cls(options=options, http_client=http_client)


def poller_options_from_node(
    node_type: str, parameters: Mapping[str, Any] | None
) -> dict[str, Any]:
    """Select provider options from a node's parameter dictionary."""
    params = dict(parameters or {})
    fields = _NODE_OPTION_FIELDS.get(node_type, ())
    return {name: params[name] for name in fields if name in params}


def native_poller_key_for_node(node_type: str) -> str | None:
    return NATIVE_POLLER_NODE_TYPES.get(node_type)


async def fetch_native_poll(
    poller_key: str,
    *,
    credentials: Mapping[str, Any] | None = None,
    cursor: Mapping[str, Any] | str | None = None,
    options: Mapping[str, Any] | None = None,
    http_client: Any = None,
) -> PollResult:
    """Build, execute, and parse one native poll.

    The polling daemon calls this when a ``PollingTrigger`` row belongs to a
    native node.  ``credential_id`` resolution stays in the daemon; this
    function receives the already-decrypted credential dictionary.
    """
    poller = get_native_poller(poller_key, options=options, http_client=http_client)
    return await poller.fetch(credentials or {}, cursor)


async def bootstrap_native_cursor(
    poller_key: str,
    *,
    credentials: Mapping[str, Any] | None = None,
    options: Mapping[str, Any] | None = None,
    http_client: Any = None,
) -> dict[str, Any]:
    """Return the initial durable cursor for a newly registered trigger."""
    poller = get_native_poller(poller_key, options=options, http_client=http_client)
    return await poller.initial_cursor(credentials or {})


def validate_native_poller_key(poller_key: str) -> bool:
    return str(poller_key or "") in _POLLERS


#: First-wave trigger keys that are intentionally not implemented.  Each reason
#: names the missing runtime contract; none of these are silently mapped to the
#: generic HTTP poller.
UNSUPPORTED_NATIVE_POLLERS: dict[str, str] = {
    "google_drive_trigger": (
        "google_drive_trigger (Google Drive) is not implemented in this wave: "
        "changes.list needs a startPageToken bootstrap, 410 resync, and "
        "changes.watch channel registration/renewal; the polling daemon has no "
        "watch-channel lifecycle."
    ),
    "google_sheets_trigger": (
        "google_sheets_trigger (Google Sheets) is not implemented in this wave: "
        "there is no revision or cell-delta cursor, so a poller would have to "
        "re-read the whole selected range and would miss deletes without a "
        "snapshot diff."
    ),
    "microsoft_one_drive_trigger": (
        "microsoft_one_drive_trigger (Microsoft OneDrive) is not implemented in "
        "this wave: Graph drive delta requires driveId/shared-folder resolution "
        "plus 410 resync, and change notifications need subscription validation "
        "and renewal."
    ),
    "microsoft_share_point_trigger": (
        "microsoft_share_point_trigger (Microsoft SharePoint) is not implemented "
        "in this wave: Graph list/drive delta requires site and drive resolution, "
        "410 resync, and notification subscription lifecycle support that is not "
        "present."
    ),
    "microsoft_teams_trigger": (
        "microsoft_teams_trigger (Microsoft Teams) is not implemented in this "
        "wave: channel/chat message delta is not uniform across teams, and "
        "change notifications require Graph subscription validation, encryption, "
        "and renewal."
    ),
    "local_file_trigger": (
        "local_file_trigger (Local File) is not implemented in this wave: there "
        "is no filesystem watcher (watchdog/inotify), and mtime polling cannot "
        "distinguish a replaced file from an edited one or report unlink events."
    ),
    "sse_trigger": (
        "sse_trigger (SSE) is not implemented in this wave: the polling daemon "
        "is request/response and there is no long-lived text/event-stream client "
        "with Last-Event-ID reconnection and cursor replay."
    ),
}


__all__ = [
    "EmailReadImapPoller",
    "GmailPoller",
    "GoogleCalendarPoller",
    "MicrosoftOutlookPoller",
    "NATIVE_POLLER_NODE_TYPES",
    "NativePoller",
    "PollRequest",
    "PollResult",
    "PollingError",
    "RssFeedReadPoller",
    "UNSUPPORTED_NATIVE_POLLERS",
    "bootstrap_native_cursor",
    "decode_cursor",
    "encode_cursor",
    "fetch_native_poll",
    "get_native_poller",
    "native_poller_key_for_node",
    "next_poll_delay",
    "poller_options_from_node",
    "rate_limit_metadata",
    "reset_token_cache",
    "validate_native_poller_key",
]
