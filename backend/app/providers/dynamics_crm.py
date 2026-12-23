"""Microsoft Dynamics 365 / Dataverse Provider Client.

Owns Dataverse Web API v9.2 HTTP concerns (SSRF protection, authentication
token exchange and caching, OData query building, FetchXML, and error translation):

    DynamicsCrmConnector (op_execute)
        -> DynamicsCrmProviderClient (this module)
            -> SafeHTTPClient (SSRF-protected, redacted logging)
                -> Microsoft Dataverse Web API v9.2

Auth:
    1. OAuth2 refresh-token flow ("Connect Microsoft Dynamics 365"):
       User authorizes via Azure Entra ID; tokens are refreshed server-side.
    2. Server-to-Server (Client Credentials / Service Principal):
       Uses Azure App Registration client_id, client_secret, and tenant_id
       with scope {instance_url}/.default.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any
from urllib.parse import quote, urlencode, urlparse

import httpx

from app.config import get_settings
from app.connectors import ConnectorError, ConnectorErrorCode, make_connector_error
from app.security.safe_http_client import get_safe_http_client

logger = logging.getLogger(__name__)

# Standard entity names mapped to their canonical EntitySet names.
# Custom entities (e.g. 'new_project') are preserved or auto-pluralized.
STANDARD_ENTITY_SETS: dict[str, str] = {
    "account": "accounts",
    "accounts": "accounts",
    "contact": "contacts",
    "contacts": "contacts",
    "lead": "leads",
    "leads": "leads",
    "opportunity": "opportunities",
    "opportunities": "opportunities",
    "incident": "incidents",
    "incidents": "incidents",
    "case": "incidents",
    "cases": "incidents",
    "task": "tasks",
    "tasks": "tasks",
    "systemuser": "systemusers",
    "systemusers": "systemusers",
    "user": "systemusers",
    "users": "systemusers",
    "phonecall": "phonecalls",
    "phonecalls": "phonecalls",
    "email": "emails",
    "emails": "emails",
    "appointment": "appointments",
    "appointments": "appointments",
    "address": "addresses",
    "addresses": "addresses",
    "fax": "faxes",
    "faxes": "faxes",
}

ENTITY_SET_TO_LOGICAL: dict[str, str] = {
    "accounts": "account",
    "contacts": "contact",
    "leads": "lead",
    "opportunities": "opportunity",
    "incidents": "incident",
    "tasks": "task",
    "systemusers": "systemuser",
    "phonecalls": "phonecall",
    "emails": "email",
    "appointments": "appointment",
    "addresses": "address",
    "faxes": "fax",
}

_ENTITY_NAME_RE = re.compile(r"^[a-z_][a-z0-9_]{0,127}$")
_ACTION_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")



def normalize_entity_logical_name(name: str) -> str:
    """Resolve an entity set/alias to its Dataverse logical name."""
    cleaned = (name or "").strip().lower()
    if not cleaned:
        return ""
    if cleaned in ENTITY_SET_TO_LOGICAL:
        return ENTITY_SET_TO_LOGICAL[cleaned]
    if cleaned in STANDARD_ENTITY_SETS:
        return ENTITY_SET_TO_LOGICAL.get(STANDARD_ENTITY_SETS[cleaned], cleaned)
    return cleaned


def normalize_entity_set(name: str) -> str:
    """Normalize entity logical name or entity set name into its plural EntitySet identifier."""
    cleaned = (name or "").strip().lower()
    if not cleaned:
        return "accounts"
    if cleaned in STANDARD_ENTITY_SETS:
        return STANDARD_ENTITY_SETS[cleaned]
    # If it ends with 's', return as-is
    if cleaned.endswith("s"):
        return cleaned
    # Basic English pluralization fallback
    if cleaned.endswith("y") and not cleaned.endswith(("ay", "ey", "oy", "uy")):
        return f"{cleaned[:-1]}ies"
    if cleaned.endswith(("x", "z", "ch", "sh")):
        return f"{cleaned}es"
    return f"{cleaned}s"


def clean_guid(val: Any) -> str:
    """Strip braces and whitespace from a GUID string."""
    s = str(val or "").strip()
    match = re.search(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", s)
    if match:
        return match.group(0).lower()
    return s.strip("{}'\"")


def relativize_odata_url(link: str, instance_url: str) -> str:
    """Turn an absolute ``@odata.nextLink`` into the path+query the client expects.

    Dataverse returns next links as fully-qualified URLs pointing back at the
    instance that served the query. The HTTP layer always prefixes the instance
    URL itself, so an already-absolute link has to be reduced to its path or the
    two would concatenate into an invalid URL.
    """
    raw = (link or "").strip()
    if not raw:
        return raw
    base = (instance_url or "").strip().rstrip("/")
    if base and raw.startswith(base):
        raw = raw[len(base):]
    elif raw.startswith("http://") or raw.startswith("https://"):
        # A link pointing somewhere other than this instance cannot be safely
        # followed - hand back the path so the caller's error surfaces it.
        parsed = urlparse(raw)
        raw = f"{parsed.path}?{parsed.query}" if parsed.query else parsed.path
    return raw if raw.startswith("/") else f"/{raw}"


class DynamicsCrmProviderClient:
    """Low-level Microsoft Dynamics 365 / Dataverse REST client (Web API v9.2)."""

    def __init__(self) -> None:
        self._access_tokens: dict[str, tuple[str, float]] = {}  # cache_key -> (token, expires_at_monotonic)
        self._entity_set_cache: dict[tuple[str, str], str] = {}
        self._lock = asyncio.Lock()

    def reset(self) -> None:
        """Clear cached tokens and entity-set resolutions (useful in tests)."""
        self._access_tokens.clear()
        self._entity_set_cache.clear()

    # ------------------------------------------------------------------
    # Authentication & Token Resolution
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_creds(creds: dict[str, Any]) -> str:
        instance_url = str(creds.get("instance_url") or "").strip().rstrip("/")
        if not instance_url:
            raise make_connector_error(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Microsoft Dynamics 365 credential requires an instance_url (e.g. 'https://myorg.crm.dynamics.com').",
                retryable=False,
            )
        parsed = urlparse(instance_url)
        if (
            parsed.scheme != "https"
            or not parsed.netloc
            or parsed.username
            or parsed.password
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            raise make_connector_error(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Microsoft Dynamics 365 instance_url must be an https organization URL "
                "(e.g. 'https://myorg.crm.dynamics.com') with no path or query.",
                retryable=False,
            )
        auth_type = str(creds.get("auth_type") or "oauth2").lower()
        has_oauth = bool(creds.get("refresh_token") or creds.get("oauth") or creds.get("access_token"))
        has_s2s = bool(str(creds.get("client_id") or "").strip() and str(creds.get("client_secret") or "").strip())
        if auth_type == "client_credentials" and not has_s2s:
            raise make_connector_error(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Client credentials auth requires both client_id and client_secret.",
                retryable=False,
            )
        if not has_oauth and not has_s2s:
            raise make_connector_error(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Microsoft Dynamics 365 connector requires an authorized OAuth connection or S2S client credentials.",
                retryable=False,
            )
        return instance_url

    async def _get_client_credentials_token(
        self,
        tenant_id: str,
        client_id: str,
        client_secret: str,
        instance_url: str,
    ) -> tuple[str, float]:
        """Mint a token via Azure AD Client Credentials grant."""
        token_url = f"https://login.microsoftonline.com/{tenant_id or 'common'}/oauth2/v2.0/token"
        body = {
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": f"{instance_url}/.default",
        }
        try:
            async with get_safe_http_client() as client:
                resp = await client.request(
                    "POST",
                    token_url,
                    data=body,
                    headers={"Content-Type": "application/x-www-form-urlencoded", "Accept-Encoding": "identity"},
                    timeout=20.0,
                )
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.UNAVAILABLE,
                f"Azure AD token endpoint unreachable: {exc}",
                retryable=True,
            ) from exc

        if resp.status_code >= 400:
            error_desc = "Authentication failed"
            try:
                error_desc = resp.json().get("error_description", resp.text)
            except Exception:
                pass
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                f"Azure AD rejected client credentials: {error_desc}",
                retryable=False,
            )

        data = resp.json()
        token = data["access_token"]
        expires_in = float(data.get("expires_in", 3600))
        return token, time.monotonic() + max(expires_in - 60.0, 30.0)

    async def _refresh_oauth_token(
        self,
        tenant_id: str,
        refresh_token: str,
        client_id: str,
        client_secret: str,
        instance_url: str = "",
    ) -> tuple[str, float]:
        """Exchange an OAuth refresh token for an access token."""
        settings = get_settings()
        cid = client_id or getattr(settings, "dynamics_crm_client_id", "")
        csec = client_secret or getattr(settings, "dynamics_crm_client_secret", "")
        token_url = f"https://login.microsoftonline.com/{tenant_id or 'common'}/oauth2/v2.0/token"

        body = {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": cid,
        }
        if instance_url:
            body["scope"] = f"{instance_url.rstrip('/')}/.default offline_access"
        if csec:
            body["client_secret"] = csec

        try:
            async with get_safe_http_client() as client:
                resp = await client.request(
                    "POST",
                    token_url,
                    data=body,
                    headers={"Content-Type": "application/x-www-form-urlencoded", "Accept-Encoding": "identity"},
                    timeout=20.0,
                )
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.UNAVAILABLE,
                f"Azure AD token endpoint unreachable: {exc}",
                retryable=True,
            ) from exc

        if resp.status_code >= 400:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                "Microsoft Dynamics 365 rejected the refresh token. Reconnect the account.",
                retryable=False,
            )

        data = resp.json()
        token = data["access_token"]
        expires_in = float(data.get("expires_in", 3600))
        return token, time.monotonic() + max(expires_in - 60.0, 30.0)

    async def _access_token(self, creds: dict[str, Any], instance_url: str) -> str:
        """Resolve and cache a valid Bearer access token."""
        auth_type = str(creds.get("auth_type") or "oauth2").lower()
        tenant_id = str(creds.get("tenant_id") or "common").strip()
        client_id = str(creds.get("client_id") or "").strip()
        client_secret = str(creds.get("client_secret") or "").strip()
        refresh_token = str(creds.get("refresh_token") or "").strip()
        # 0. Fast-path: if caller already has a valid, unexpired access_token, reuse immediately
        static_token = str(creds.get("access_token") or "").strip()
        expires_at = float(creds.get("expires_at") or 0)
        if static_token and expires_at > time.time() + 60.0:
            return static_token

        # 1. Server-to-server client credentials
        if auth_type == "client_credentials" or (not refresh_token and client_id and client_secret):
            cache_key = f"s2s:{tenant_id}:{client_id}:{instance_url}"
            async with self._lock:
                cached = self._access_tokens.get(cache_key)
                if cached and cached[1] > time.monotonic():
                    return cached[0]
                token, exp = await self._get_client_credentials_token(
                    tenant_id, client_id, client_secret, instance_url
                )
                self._access_tokens[cache_key] = (token, exp)
                return token

        # 2. OAuth refresh token flow
        if refresh_token:
            cache_key = f"oauth:{refresh_token}"
            async with self._lock:
                cached = self._access_tokens.get(cache_key)
                if cached and cached[1] > time.monotonic():
                    return cached[0]
                token, exp = await self._refresh_oauth_token(
                    tenant_id, refresh_token, client_id, client_secret, instance_url
                )
                self._access_tokens[cache_key] = (token, exp)
                return token

        # 3. Static access token fallback
        if static_token:
            return static_token

        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "Dynamics 365 credential lacks valid authentication tokens or credentials.",
            retryable=False,
        )

    # ------------------------------------------------------------------
    # HTTP Request & Error Normalization
    # ------------------------------------------------------------------

    async def request(
        self,
        creds: dict[str, Any],
        method: str,
        path: str,
        *,
        json_body: Any = None,
        headers: dict[str, str] | None = None,
        timeout: float = 30.0,
    ) -> httpx.Response:
        """Execute an authenticated call against Dataverse Web API v9.2."""
        instance_url = self._validate_creds(creds)
        token = await self._access_token(creds, instance_url)

        req_headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "OData-MaxVersion": "4.0",
            "OData-Version": "4.0",
            "Content-Type": "application/json; charset=utf-8",
            "Accept-Encoding": "identity",
        }
        if method.upper() in ("POST", "PATCH", "PUT"):
            req_headers["Prefer"] = "return=representation"
        if headers:
            req_headers.update(headers)

        clean_path = path if path.startswith("/") else f"/{path}"
        url = f"{instance_url}{clean_path}"

        try:
            async with get_safe_http_client() as client:
                resp = await client.request(
                    method.upper(),
                    url,
                    json=json_body if json_body is not None else None,
                    headers=req_headers,
                    timeout=timeout,
                )
        except ConnectorError:
            raise
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.UNAVAILABLE,
                f"Dynamics 365 endpoint unreachable: {exc}",
                retryable=True,
            ) from exc

        # Handle specific error status codes
        if resp.status_code >= 400:
            error_code = ConnectorErrorCode.PROVIDER_ERROR
            retryable = False
            retry_after: float | None = None

            if resp.status_code in (401, 403):
                error_code = ConnectorErrorCode.AUTH_FAILED
            elif resp.status_code == 404:
                error_code = ConnectorErrorCode.NOT_FOUND
            elif resp.status_code == 429:
                error_code = ConnectorErrorCode.RATE_LIMITED
                retryable = True
                try:
                    retry_after = float(resp.headers.get("Retry-After", 5.0))
                except Exception:
                    retry_after = 5.0
            elif resp.status_code in (408, 502, 503, 504) or resp.status_code >= 500:
                error_code = ConnectorErrorCode.UNAVAILABLE
                retryable = True
            elif resp.status_code in (400, 422):
                error_code = ConnectorErrorCode.VALIDATION_ERROR

            # Extract Dataverse error message
            msg = f"Dynamics 365 error (HTTP {resp.status_code})"
            try:
                err_data = resp.json().get("error", {})
                if isinstance(err_data, dict):
                    msg = err_data.get("message") or msg
            except Exception:
                pass

            raise make_connector_error(
                error_code,
                msg,
                retryable=retryable,
                retry_after=retry_after,
            )

        return resp

    # ------------------------------------------------------------------
    # High-Level Dataverse Web API v9.2 Operations
    # ------------------------------------------------------------------

    async def _lookup_entity_definition(
        self,
        creds: dict[str, Any],
        name: str,
        *,
        timeout: float = 30.0,
    ) -> dict[str, Any] | None:
        """Resolve an entity logical name or entity set via metadata."""
        cleaned = str(name or "").strip().lower()
        if not _ENTITY_NAME_RE.fullmatch(cleaned):
            return None
        filter_expr = (
            f"LogicalName eq '{cleaned}' or EntitySetName eq '{cleaned}'"
        )
        path = (
            "/api/data/v9.2/EntityDefinitions?$select=LogicalName,EntitySetName&$filter="
            + quote(filter_expr, safe="")
        )
        try:
            resp = await self.request(creds, "GET", path, timeout=timeout)
            rows = resp.json().get("value") or []
        except ConnectorError:
            return None
        for row in rows:
            if not isinstance(row, dict):
                continue
            logical = str(row.get("LogicalName") or "").strip().lower()
            entity_set = str(row.get("EntitySetName") or "").strip().lower()
            if logical or entity_set:
                return {
                    "LogicalName": logical,
                    "EntitySetName": entity_set,
                }
        return None

    @staticmethod
    def _entity_input(entity_set: str) -> str:
        return str(entity_set or "").strip().lower() or "accounts"

    def _fast_entity_set(self, creds: dict[str, Any], entity_set: str) -> tuple[str, str]:
        cleaned = self._entity_input(entity_set)
        if not _ENTITY_NAME_RE.fullmatch(cleaned):
            raise make_connector_error(
                ConnectorErrorCode.VALIDATION_ERROR,
                f"Invalid Dataverse entity name '{cleaned}'. Use letters, digits, and underscores.",
                retryable=False,
            )
        instance_url = self._validate_creds(creds)
        canonical = STANDARD_ENTITY_SETS.get(cleaned) or normalize_entity_set(cleaned)
        if cleaned not in STANDARD_ENTITY_SETS:
            cached = self._entity_set_cache.get((instance_url, cleaned))
            if cached:
                canonical = cached
        return cleaned, canonical

    async def _request_entity(
        self,
        creds: dict[str, Any],
        entity_set: str,
        method: str,
        path_builder: Any,
        *,
        timeout: float = 30.0,
        **kwargs: Any,
    ) -> tuple[httpx.Response, str]:
        """Request an entity path, resolving custom logical names on 404.

        Dataverse pluralizes logical names itself (for example a custom table
        named ``new_leads`` lives at ``/new_leadses``). A caller may supply
        either spelling. Known standard entities use the static map; custom
        names first try the conventional pluralization and, if Dataverse
        reports the segment missing, resolve the real EntitySetName from
        metadata and retry once.
        """
        cleaned, canonical = self._fast_entity_set(creds, entity_set)
        known = cleaned in STANDARD_ENTITY_SETS
        cache_key = (self._validate_creds(creds), cleaned)
        try:
            resp = await self.request(
                creds,
                method,
                path_builder(canonical),
                timeout=timeout,
                **kwargs,
            )
            if not known:
                self._entity_set_cache[cache_key] = canonical
            return resp, canonical
        except ConnectorError as exc:
            if (
                not known
                and exc.code == ConnectorErrorCode.NOT_FOUND.value
            ):
                resolved = await self._lookup_entity_definition(
                    creds, cleaned, timeout=timeout
                )
                resolved_set = str((resolved or {}).get("EntitySetName") or "").strip().lower()
                if (
                    resolved_set
                    and resolved_set != canonical
                    and _ENTITY_NAME_RE.fullmatch(resolved_set)
                ):
                    resp = await self.request(
                        creds,
                        method,
                        path_builder(resolved_set),
                        timeout=timeout,
                        **kwargs,
                    )
                    self._entity_set_cache[cache_key] = resolved_set
                    return resp, resolved_set
            raise

    @staticmethod
    def _safe_record_id(record_id: Any, operation: str) -> str:
        guid = clean_guid(record_id)
        if not guid or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", guid):
            raise make_connector_error(
                ConnectorErrorCode.VALIDATION_ERROR,
                f"Dynamics 365 {operation} operation requires a valid record_id (GUID).",
                retryable=False,
            )
        return guid

    async def who_am_i(self, creds: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
        """Verify connection and retrieve User, BusinessUnit, and Organization GUIDs."""
        resp = await self.request(creds, "GET", "/api/data/v9.2/WhoAmI", timeout=timeout)
        return resp.json()

    async def describe_entity(self, creds: dict[str, Any], entity: str, timeout: float = 30.0) -> dict[str, Any]:
        """Return attribute metadata for one Dataverse entity.

        Accepts either a logical entity name (``new_leads``) or an entity set
        name (``new_leadses``); entity-set inputs are resolved through metadata
        when the direct logical-name lookup is not found.
        """
        logical = normalize_entity_logical_name(entity)
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", logical):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "describe_entity requires a valid logical entity name.",
                retryable=False,
            )
        select_query = (
            "/api/data/v9.2/EntityDefinitions(LogicalName='{logical}')/Attributes"
            "?$select=LogicalName,DisplayName,AttributeType,RequiredLevel,IsValidForCreate,IsValidForUpdate"
        )
        try:
            resp = await self.request(
                creds, "GET", select_query.format(logical=logical), timeout=timeout
            )
        except ConnectorError as exc:
            if exc.code != ConnectorErrorCode.NOT_FOUND.value:
                raise
            resolved = await self._lookup_entity_definition(
                creds, str(entity or "").strip(), timeout=timeout
            )
            alt_logical = str((resolved or {}).get("LogicalName") or "").strip().lower()
            if not alt_logical or alt_logical == logical:
                raise
            logical = alt_logical
            resp = await self.request(
                creds, "GET", select_query.format(logical=logical), timeout=timeout
            )
        data = resp.json()
        fields = []
        for item in data.get("value", []) or []:
            display = ((item.get("DisplayName") or {}).get("UserLocalizedLabel") or {}).get("Label")
            required = str((item.get("RequiredLevel") or {}).get("Value") or "").lower() in (
                "applicationrequired",
                "systemrequired",
            )
            fields.append(
                {
                    "name": item.get("LogicalName"),
                    "label": display or item.get("LogicalName"),
                    "type": item.get("AttributeType"),
                    "required": required,
                    "createable": item.get("IsValidForCreate", True),
                    "updateable": item.get("IsValidForUpdate", True),
                }
            )
        return {"entity": logical, "fields": fields, "count": len(fields)}

    async def list_tables(self, creds: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
        """List Dataverse entity definitions (logical name, display name, entity set)."""
        path = "/api/data/v9.2/EntityDefinitions?$select=LogicalName,DisplayName,EntitySetName"
        instance_url = str(creds.get("instance_url") or "").strip().rstrip("/")
        tables: list[dict[str, Any]] = []
        next_link = ""
        for _ in range(20):
            target = relativize_odata_url(next_link, instance_url) if next_link else path
            resp = await self.request(creds, "GET", target, timeout=timeout)
            data = resp.json()
            for item in data.get("value") or []:
                tables.append(
                    {
                        "logical_name": item.get("LogicalName"),
                        "display_name": ((item.get("DisplayName") or {}).get("UserLocalizedLabel") or {}).get("Label"),
                        "entity_set": item.get("EntitySetName"),
                    }
                )
            next_link = data.get("@odata.nextLink") or ""
            if not next_link:
                break
        return {"tables": tables, "count": len(tables)}

    async def query(
        self,
        creds: dict[str, Any],
        entity_set: str,
        *,
        filter_expr: str = "",
        select: str | list[str] = "",
        expand: str = "",
        orderby: str = "",
        top: int = 0,
        fetch_xml: str = "",
        timeout: float = 30.0,
    ) -> list[dict[str, Any]]:
        """Query Dataverse records using OData system query options or FetchXML.

        Kept list-returning for backwards compatibility; see :meth:`query_paged`
        for cursor metadata.
        """
        return (await self.query_paged(creds, entity_set, filter_expr=filter_expr, select=select,
                                       expand=expand, orderby=orderby, top=top,
                                       fetch_xml=fetch_xml, timeout=timeout))["records"]

    async def query_paged(
        self,
        creds: dict[str, Any],
        entity_set: str,
        *,
        filter_expr: str = "",
        select: str | list[str] = "",
        expand: str = "",
        orderby: str = "",
        top: int = 0,
        fetch_xml: str = "",
        page_size: int = 0,
        return_all: bool = True,
        max_pages: int = 10,
        after: str = "",
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Query Dataverse, following ``@odata.nextLink`` with an explicit budget.

        Dataverse paginates with an opaque ``@odata.nextLink`` rather than a
        numeric offset, so the cursor this returns is that link. Passing it back
        via ``after`` resumes exactly where the previous run stopped.

        ``return_all=False`` fetches a single page and hands back the cursor, so
        a caller can walk a very large entity set one page at a time. ``max_pages``
        bounds how far one run will go either way.
        """
        cleaned, canonical = self._fast_entity_set(creds, entity_set)
        max_pages = max(1, int(max_pages or 10))
        target_top = int(top) if top and int(top) > 0 else 0
        requested_page_size = int(page_size) if page_size and int(page_size) > 0 else 0
        # Dataverse only emits @odata.nextLink when paging is driven by the
        # Prefer: odata.maxpagesize header; $top is treated as a total cap and
        # suppresses the next link. Keep the legacy single-shot $top behavior
        # when no explicit page size is requested, and switch to maxpagesize
        # whenever callers ask for server-driven paging (or a >5000 cap).
        prefer_headers: dict[str, str] | None = None
        use_top_param = False
        if requested_page_size > 0:
            prefer_headers = {"Prefer": f"odata.maxpagesize={requested_page_size}"}
        elif target_top > 5000:
            prefer_headers = {"Prefer": "odata.maxpagesize=5000"}
        elif target_top > 0:
            use_top_param = True

        instance_url = self._validate_creds(creds)

        # FetchXML pages internally; Dataverse ignores $skip and $top query
        # options on fetchXml queries, so paging is link-driven.
        if fetch_xml and fetch_xml.strip():
            encoded_xml = quote(fetch_xml.strip(), safe="")
            path = f"/api/data/v9.2/{canonical}?fetchXml={encoded_xml}"
            if after.strip():
                target = relativize_odata_url(after.strip(), instance_url)
                resp = await self.request(
                    creds, "GET", target, headers=prefer_headers, timeout=timeout
                )
            else:
                def _fetch_path(cs: str) -> str:
                    return f"/api/data/v9.2/{cs}?fetchXml={encoded_xml}"

                resp, canonical = await self._request_entity(
                    creds,
                    cleaned,
                    "GET",
                    _fetch_path,
                    headers=prefer_headers,
                    timeout=timeout,
                )
            data = resp.json()
            records = list(data.get("value", []))
            next_link = data.get("@odata.nextLink") or ""
            page = 1
            while return_all and next_link and page < max_pages:
                page += 1
                next_resp = await self.request(
                    creds,
                    "GET",
                    relativize_odata_url(next_link, instance_url),
                    headers=prefer_headers,
                    timeout=timeout,
                )
                next_data = next_resp.json()
                page_records = next_data.get("value", [])
                if not page_records:
                    break
                records.extend(page_records)
                next_link = next_data.get("@odata.nextLink") or ""
            if target_top and len(records) > target_top:
                records = records[:target_top]
                next_link = ""
            return {
                "records": records,
                "count": len(records),
                "pages_fetched": page,
                "next_link": next_link or None,
                "has_more": bool(next_link),
                "entity": canonical,
            }

        params: dict[str, str] = {}
        if filter_expr.strip():
            params["$filter"] = filter_expr.strip()
        if select:
            params["$select"] = ",".join(select) if isinstance(select, list) else select.strip()
        if expand.strip():
            params["$expand"] = expand.strip()
        if orderby.strip():
            params["$orderby"] = orderby.strip()
        if use_top_param:
            params["$top"] = str(target_top)

        query_str = f"?{urlencode(params)}" if params else ""

        # Resuming from an opaque cursor: the link already carries every query
        # option, so it is requested verbatim rather than rebuilt.
        initial_resp: httpx.Response | None = None
        if after.strip():
            path = relativize_odata_url(after.strip(), instance_url)
        else:
            def _odata_path(cs: str) -> str:
                return f"/api/data/v9.2/{cs}{query_str}"

            initial_resp, canonical = await self._request_entity(
                creds,
                cleaned,
                "GET",
                _odata_path,
                headers=prefer_headers,
                timeout=timeout,
            )
            path = f"/api/data/v9.2/{canonical}{query_str}"

        records: list[dict[str, Any]] = []
        next_link: str = ""
        page = 0

        while True:
            page += 1
            if page == 1 and initial_resp is not None:
                resp = initial_resp
            else:
                target = relativize_odata_url(next_link, instance_url) if next_link else path
                resp = await self.request(
                    creds, "GET", target, headers=prefer_headers, timeout=timeout
                )
            data = resp.json()
            records.extend(data.get("value", []))
            next_link = data.get("@odata.nextLink") or ""

            if not next_link:
                break
            if not return_all or page >= max_pages:
                break
            if target_top and len(records) >= target_top:
                break

        if target_top and len(records) > target_top:
            records = records[:target_top]
            # We truncated, so the link no longer lines up with what we return.
            next_link = ""

        return {
            "records": records,
            "count": len(records),
            "pages_fetched": page,
            "next_link": next_link or None,
            "has_more": bool(next_link),
            "entity": canonical,
        }

    async def get_record(
        self,
        creds: dict[str, Any],
        entity_set: str,
        record_id: str,
        *,
        select: str | list[str] = "",
        expand: str = "",
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Fetch a single record by entity and GUID."""
        guid = self._safe_record_id(record_id, "get")

        params: dict[str, str] = {}
        if select:
            params["$select"] = ",".join(select) if isinstance(select, list) else select.strip()
        if expand.strip():
            params["$expand"] = expand.strip()

        query_str = f"?{urlencode(params)}" if params else ""

        def _path(cs: str) -> str:
            return f"/api/data/v9.2/{cs}({guid}){query_str}"

        resp, _canonical = await self._request_entity(
            creds, entity_set, "GET", _path, timeout=timeout
        )
        return resp.json()

    async def create_record(
        self,
        creds: dict[str, Any],
        entity_set: str,
        data: dict[str, Any],
        *,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Create a new record in Dataverse."""
        if not data or not isinstance(data, dict):
            raise make_connector_error(
                ConnectorErrorCode.VALIDATION_ERROR,
                "Dynamics 365 create operation requires record data.",
                retryable=False,
            )

        resp, canonical_set = await self._request_entity(
            creds,
            entity_set,
            "POST",
            lambda cs: f"/api/data/v9.2/{cs}",
            json_body=data,
            timeout=timeout,
        )
        if resp.status_code == 201 or resp.text:
            try:
                return resp.json()
            except Exception:
                pass

        # Parse ID from OData-EntityId header if body is empty
        entity_id_header = resp.headers.get("OData-EntityId", "")
        created_id = clean_guid(entity_id_header)
        return {"id": created_id, "entity_set": canonical_set, "created": True}

    async def update_record(
        self,
        creds: dict[str, Any],
        entity_set: str,
        record_id: str,
        data: dict[str, Any],
        *,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Update an existing record in Dataverse by GUID."""
        guid = self._safe_record_id(record_id, "update")
        if not data or not isinstance(data, dict):
            raise make_connector_error(
                ConnectorErrorCode.VALIDATION_ERROR,
                "Dynamics 365 update operation requires record data to apply.",
                retryable=False,
            )

        headers = {"If-Match": "*"}
        resp, canonical_set = await self._request_entity(
            creds,
            entity_set,
            "PATCH",
            lambda cs: f"/api/data/v9.2/{cs}({guid})",
            json_body=data,
            headers=headers,
            timeout=timeout,
        )
        if resp.text:
            try:
                return resp.json()
            except Exception:
                pass
        return {"id": guid, "entity_set": canonical_set, "updated": True}

    async def upsert_record(
        self,
        creds: dict[str, Any],
        entity_set: str,
        key_field: str,
        key_value: str,
        data: dict[str, Any],
        *,
        record_id: str = "",
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Create or update a record using a primary-key GUID or alternate key.

        Dataverse treats a PATCH without ``If-Match`` as an upsert. A GUID URI
        lets callers upsert without pre-configuring an alternate key (parity
        with the n8n Dataverse Create or Update row-ID mode), while an
        alternate-key URI preserves the existing key-based behavior.
        """
        if not data or not isinstance(data, dict):
            raise make_connector_error(
                ConnectorErrorCode.VALIDATION_ERROR,
                "Dynamics 365 upsert operation requires record data to apply.",
                retryable=False,
            )

        guid = self._safe_record_id(record_id, "upsert") if str(record_id or "").strip() else ""
        if guid:
            resp, canonical_set = await self._request_entity(
                creds,
                entity_set,
                "PATCH",
                lambda cs: f"/api/data/v9.2/{cs}({guid})",
                json_body=data,
                timeout=timeout,
            )
            if resp.text:
                try:
                    return resp.json()
                except Exception:
                    pass
            return {"id": guid, "entity_set": canonical_set, "upserted": True}

        k_field = (key_field or "").strip().lower()
        k_val = (key_value or "").strip()
        if not k_field or not k_val:
            raise make_connector_error(
                ConnectorErrorCode.VALIDATION_ERROR,
                "Dynamics 365 upsert operation requires a record_id GUID or key_field and key_value.",
                retryable=False,
            )
        if not _ENTITY_NAME_RE.fullmatch(k_field):
            raise make_connector_error(
                ConnectorErrorCode.VALIDATION_ERROR,
                "Dynamics 365 upsert alternate key_field must be a valid column name.",
                retryable=False,
            )

        # Alternate key format: /entitySet(keyName='keyValue')
        encoded_val = quote(k_val, safe="")
        resp, canonical_set = await self._request_entity(
            creds,
            entity_set,
            "PATCH",
            lambda cs: f"/api/data/v9.2/{cs}({k_field}='{encoded_val}')",
            json_body=data,
            timeout=timeout,
        )
        if resp.text:
            try:
                return resp.json()
            except Exception:
                pass
        return {"key_field": k_field, "key_value": k_val, "entity_set": canonical_set, "upserted": True}

    async def delete_record(
        self,
        creds: dict[str, Any],
        entity_set: str,
        record_id: str,
        *,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Delete a record by GUID."""
        guid = self._safe_record_id(record_id, "delete")
        _resp, canonical_set = await self._request_entity(
            creds,
            entity_set,
            "DELETE",
            lambda cs: f"/api/data/v9.2/{cs}({guid})",
            timeout=timeout,
        )
        return {"id": guid, "entity_set": canonical_set, "deleted": True}

    async def execute_action(
        self,
        creds: dict[str, Any],
        action_name: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Execute a custom or unbound Dataverse action."""
        act = (action_name or "").strip().lstrip("/")
        if not act:
            raise make_connector_error(
                ConnectorErrorCode.VALIDATION_ERROR,
                "Dynamics 365 execute_action requires an action_name.",
                retryable=False,
            )
        if not _ACTION_NAME_RE.fullmatch(act):
            raise make_connector_error(
                ConnectorErrorCode.VALIDATION_ERROR,
                "Dynamics 365 execute_action action_name must be a valid Dataverse action name.",
                retryable=False,
            )

        path = f"/api/data/v9.2/{act}"
        resp = await self.request(
            creds, "POST", path, json_body=payload or {}, timeout=timeout
        )
        if resp.text:
            try:
                return resp.json()
            except Exception:
                pass
        return {"action": act, "status": "executed"}
