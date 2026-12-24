"""HubSpot provider client (Phase 33).

Owns every HubSpot HTTP concern so the connector layer stays a thin
operation mapper — the same layering as Salesforce:

    HubSpot connector (op_execute)
        -> HubSpotProviderClient (this module)
            -> SafeHTTPClient (SSRF-protected, redacted logging)
                -> HubSpot CRM v3 API

Auth: OAuth refresh-token flow ('Connect HubSpot') or a private-app
token. Access tokens expire (~30 min), so they are minted on demand
from the encrypted refresh token and cached in memory only. Client
id/secret come from SERVER settings for OAuth connections and are never
stored in the credential blob.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any

import httpx

from app.connectors import ConnectorError, ConnectorErrorCode, make_connector_error
from app.config import get_settings
from app.security.safe_http_client import get_safe_http_client

HUBSPOT_API_BASE = "https://api.hubapi.com"
HUBSPOT_FORMS_SUBMIT_BASE = "https://api.hsforms.com"
_FORM_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_PORTAL_ID_RE = re.compile(r"^\d{1,20}$")
_FORM_FIELD_NAME_RE = re.compile(r"^[A-Za-z0-9_.$-]{1,255}$")

# Standard CRM objects known to the v3 API. Custom objects are discovered
# live from /crm/v3/schemas; this set is only used to present the standard
# entries first in the object picker and remains the fallback when the
# portal's schema scope is unavailable.
STANDARD_OBJECTS = frozenset({
    "contacts", "companies", "deals", "tickets", "products", "quotes",
    "notes", "tasks", "calls", "emails", "meetings",
})
ENGAGEMENT_OBJECT_TYPES = {
    "note": "notes",
    "notes": "notes",
    "task": "tasks",
    "tasks": "tasks",
    "call": "calls",
    "calls": "calls",
    "email": "emails",
    "emails": "emails",
    "meeting": "meetings",
    "meetings": "meetings",
}
SEARCH_OPERATORS = frozenset({
    "EQ", "NEQ", "LT", "LTE", "GT", "GTE",
    "CONTAINS_TOKEN", "NOT_CONTAINS_TOKEN",
    "HAS_PROPERTY", "NOT_HAS_PROPERTY", "IN", "NOT_IN",
})
_PROPERTY_NAME_RE = re.compile(r"^[A-Za-z0-9_.]{1,255}$")

# HubSpot object type identifiers are the plural API name (contacts) or a
# custom-object type id such as "2-12345678". Validate the shape rather
# than allowlisting names: this still blocks path traversal and query
# injection, while allowing every valid custom object.
_OBJECT_TYPE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,127}$")

_STANDARD_OBJECT_LABELS = {
    "contacts": "Contacts",
    "companies": "Companies",
    "deals": "Deals",
    "tickets": "Tickets",
    "products": "Products",
    "quotes": "Quotes",
    "notes": "Notes",
    "tasks": "Tasks",
    "calls": "Calls",
    "emails": "Emails",
    "meetings": "Meetings",
}


class HubSpotProviderClient:
    """Low-level HubSpot REST client (CRM v3)."""

    def __init__(self) -> None:
        self._access_tokens: dict[str, tuple[str, float]] = {}  # refresh_token -> (token, expires_at)
        self._lock = asyncio.Lock()

    def reset(self) -> None:
        self._access_tokens.clear()

    def _apply_server_oauth_config(self, creds: dict[str, Any]) -> dict[str, Any]:
        """Inject OAuth app credentials for a HubSpot connection.

        HubSpot credentials created by the OAuth connect flow intentionally do
        not carry the app's client id/secret (they are server configuration).
        Prefer the tenant-scoped encrypted ``hubspot_oauth_config`` credential;
        fall back to the credential bundle and deployment settings. This keeps
        refreshes working after a client-secret rotation instead of reusing a
        stale secret from an older credential blob.
        """
        if not (creds.get("oauth") or creds.get("refresh_token")):
            return creds
        settings = get_settings()
        client_id = (creds.get("client_id") or "").strip()
        client_secret = (creds.get("client_secret") or "").strip()
        client_id = client_id or settings.hubspot_client_id
        client_secret = client_secret or settings.hubspot_client_secret
        if not client_id or not client_secret:
            credential_id = str(creds.get("_credential_id") or "").strip()
            if credential_id:
                try:
                    from app.db import get_session
                    from app.models.credential import Credential
                    from app.oauth_providers import HUBSPOT

                    with get_session() as db:
                        owner = db.get(Credential, credential_id)
                        owner_id = owner.user_id if owner is not None else None
                        if owner_id is not None:
                            cid, sec, _ = HUBSPOT.server_config(
                                settings, db=db, user_id=owner_id
                            )
                            client_id = client_id or cid
                            client_secret = client_secret or sec
                except Exception:
                    pass
        return {
            **creds,
            "client_id": client_id,
            "client_secret": client_secret,
        }

    # ------------------------------------------------------------------
    # Auth
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_creds(creds: dict[str, Any]) -> None:
        oauth = bool(creds.get("oauth")) or bool(creds.get("refresh_token"))
        private = bool(str(creds.get("private_token") or "").strip())
        if not oauth and not private:
            raise make_connector_error(
                ConnectorErrorCode.NOT_CONFIGURED,
                "HubSpot connector needs a 'hubspot' credential - connect it from the UI "
                "('Connect HubSpot') or provide a private_token.",
                retryable=False,
            )

    async def _refresh_access_token(
        self,
        refresh_token: str,
        client_id: str = "",
        client_secret: str = "",
    ) -> tuple[str, float]:
        """Exchange the refresh token for an access token.

        App credentials bound to the credential (database-only Connected App)
        take precedence over server settings. Returns (access_token,
        expires_at_epoch).
        """
        settings = get_settings()
        client_id = (client_id or "").strip() or settings.hubspot_client_id
        client_secret = (client_secret or "").strip() or settings.hubspot_client_secret
        if not client_id or not client_secret:
            raise make_connector_error(
                ConnectorErrorCode.NOT_CONFIGURED,
                "HubSpot OAuth is not configured on the server "
                "(HUBSPOT_CLIENT_ID/HUBSPOT_CLIENT_SECRET); use a private_token instead.",
                retryable=False,
            )
        body = (
            f"grant_type=refresh_token&client_id={client_id}"
            f"&client_secret={client_secret}&refresh_token={refresh_token}"
        )
        try:
            async with get_safe_http_client() as client:
                response = await client.request(
                    "POST",
                    f"{HUBSPOT_API_BASE}/oauth/v1/token",
                    data=body,
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                    timeout=30.0,
                )
        except httpx.TimeoutException as exc:
            raise make_connector_error(
                ConnectorErrorCode.TIMEOUT,
                "The token endpoint did not respond in time.",
                retryable=True,
            ) from exc
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.UNAVAILABLE,
                f"Token endpoint unreachable: {exc}",
                retryable=True,
            ) from exc
        if response.status_code >= 400:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                "HubSpot rejected the refresh token; reconnect the account.",
                retryable=False,
            )
        try:
            data = response.json()
            token = data["access_token"]
            expires_in = float(data.get("expires_in", 1800))
        except (ValueError, KeyError) as exc:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                "HubSpot token response malformed.",
                retryable=False,
            ) from exc
        # Refresh 60s early to dodge clock skew.
        return token, time.monotonic() + max(expires_in - 60.0, 30.0)

    async def _access_token(self, creds: dict[str, Any]) -> str:
        creds = self._apply_server_oauth_config(creds)
        private = str(creds.get("private_token") or "").strip()
        # An explicitly supplied private token wins over a stale ``oauth``
        # flag left behind by an edited/replaced OAuth credential.
        if private:
            return private
        refresh_token = str(creds.get("refresh_token") or "").strip()
        if not refresh_token:
            raise make_connector_error(
                ConnectorErrorCode.NOT_CONFIGURED,
                "HubSpot credential has no refresh_token/private_token.",
                retryable=False,
            )
        async with self._lock:
            cached = self._access_tokens.get(refresh_token)
            if cached and cached[1] > time.monotonic():
                return cached[0]
            token, expires_at = await self._refresh_access_token(
                refresh_token,
                str(creds.get("client_id") or "").strip(),
                str(creds.get("client_secret") or "").strip(),
            )
            self._access_tokens[refresh_token] = (token, expires_at)
            return token

    # ------------------------------------------------------------------
    # HTTP
    # ------------------------------------------------------------------

    async def request(
        self,
        creds: dict[str, Any],
        method: str,
        path: str,
        *,
        json_body: Any = None,
        params: dict[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> httpx.Response:
        """One authenticated API call; retries once on an auth failure by
        forcing a token refresh (401 after refresh => AUTH_FAILED)."""
        return await self.request_absolute(
            creds,
            method,
            f"{HUBSPOT_API_BASE}{path}",
            json_body=json_body,
            params=params,
            timeout=timeout,
        )

    async def request_absolute(
        self,
        creds: dict[str, Any],
        method: str,
        url: str,
        *,
        json_body: Any = None,
        params: dict[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> httpx.Response:
        """Authenticated call to an explicit HubSpot URL (e.g. api.hsforms.com)."""
        self._validate_creds(creds)
        token = await self._access_token(creds)
        force_refresh = False
        return await self._send_url(
            creds, method, url, token, json_body, params, timeout, force_refresh
        )

    async def _send(
        self,
        creds: dict[str, Any],
        method: str,
        path: str,
        token: str,
        json_body: Any,
        params: dict[str, Any] | None,
        timeout: float,
        force_refresh: bool,
    ) -> httpx.Response:
        return await self._send_url(
            creds,
            method,
            f"{HUBSPOT_API_BASE}{path}",
            token,
            json_body,
            params,
            timeout,
            force_refresh,
        )

    async def _send_url(
        self,
        creds: dict[str, Any],
        method: str,
        url: str,
        token: str,
        json_body: Any,
        params: dict[str, Any] | None,
        timeout: float,
        force_refresh: bool,
    ) -> httpx.Response:
        headers = {"Authorization": f"Bearer {token}", "Accept-Encoding": "identity"}
        try:
            async with get_safe_http_client() as client:
                response = await client.request(
                    method, url, json=json_body or None, params=params or None,
                    headers=headers, timeout=timeout,
                )
        except httpx.TimeoutException as exc:
            raise make_connector_error(
                ConnectorErrorCode.TIMEOUT,
                f"HubSpot did not respond within {timeout}s.",
                retryable=True,
            ) from exc
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.UNAVAILABLE,
                f"HubSpot unreachable: {exc}",
                retryable=True,
            ) from exc

        if (
            response.status_code == 401
            and not force_refresh
            and str(creds.get("refresh_token") or "").strip()
        ):
            # Access token expired/revoked mid-flight: refresh once. Private
            # app tokens cannot be refreshed, so a 401 is returned directly
            # instead of making a pointless duplicate request.
            refresh_token = str(creds.get("refresh_token") or "").strip()
            self._access_tokens.pop(refresh_token, None)
            fresh = await self._access_token(creds)
            return await self._send_url(
                creds, method, url, fresh, json_body, params, timeout, True
            )
        return response

    @staticmethod
    def _raise_for_status(response: httpx.Response, what: str) -> Any:
        if response.status_code < 400:
            return None
        message = f"HubSpot {what} failed ({response.status_code})."
        detail = ""
        try:
            data = response.json()
            if isinstance(data, dict):
                # v3 error shape: {"category": ..., "message": ...}
                detail = str(data.get("message") or "")
        except ValueError:
            pass
        if detail:
            message = f"{message} {detail[:300]}"

        code = ConnectorErrorCode.BAD_REQUEST
        retryable = False
        if response.status_code == 401:
            code = ConnectorErrorCode.AUTH_FAILED
        elif response.status_code == 403:
            code = ConnectorErrorCode.FORBIDDEN
        elif response.status_code == 404:
            code = ConnectorErrorCode.NOT_FOUND
        elif response.status_code == 429:
            code = ConnectorErrorCode.RATE_LIMITED
            retryable = True
        elif response.status_code >= 500:
            code = ConnectorErrorCode.UNAVAILABLE
            retryable = True
        raise make_connector_error(code, message, retryable=retryable)

    @staticmethod
    def _object_type(object_type: str) -> str:
        value = str(object_type or "").strip().lower()
        if not _OBJECT_TYPE_RE.fullmatch(value):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Unsupported HubSpot object_type '{object_type}'. Use a standard object "
                "name (contacts, companies, deals, tickets, products, quotes) or a "
                "custom object API name / object type id such as '2-12345678'.",
                retryable=False,
            )
        return value

    async def list_object_types(
        self,
        creds: dict[str, Any],
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Return standard and custom CRM object types for the picker.

        ``GET /crm/v3/schemas`` lists the portal's custom object schemas.
        Standard objects are always included so the picker remains usable
        with private apps that only have CRM object scopes (no schema read).
        """
        standard = [
            {
                "key": key,
                "label": _STANDARD_OBJECT_LABELS.get(key, key.replace("_", " ").title()),
                "object_type_id": None,
                "fully_qualified_name": None,
                "is_custom": False,
            }
            for key in sorted(STANDARD_OBJECTS)
        ]

        custom: list[dict[str, Any]] = []
        custom_error: str | None = None
        try:
            cursor: str | None = None
            pages = 0
            while True:
                params: dict[str, Any] = {"limit": 100}
                if cursor:
                    params["after"] = cursor
                response = await self.request(
                    creds, "GET", "/crm/v3/schemas", params=params, timeout=timeout,
                )
                if response.status_code in (403, 404):
                    # Not all private apps are granted crm.schemas.read. The
                    # standard objects still work; surface a warning instead of
                    # making the whole picker fail. A 401 is different: it means
                    # the credential itself is invalid/expired and must surface
                    # as an auth failure so the UI can prompt a reconnect.
                    custom_error = (
                        "Custom object discovery is unavailable for this connection "
                        f"(HubSpot returned {response.status_code}). Standard objects remain selectable."
                    )
                    break
                self._raise_for_status(response, "list object schemas")
                data = response.json()
                results = data.get("results") if isinstance(data, dict) else None
                if not isinstance(results, list):
                    raise make_connector_error(
                        ConnectorErrorCode.BAD_REQUEST,
                        "HubSpot schemas returned an unexpected payload.",
                        retryable=False,
                    )
                for schema in results:
                    if not isinstance(schema, dict):
                        continue
                    schema_name = str(schema.get("name") or "").strip().lower()
                    if schema_name and not _OBJECT_TYPE_RE.fullmatch(schema_name):
                        continue
                    # Custom object CRM/property endpoints require either the
                    # portal-scoped fullyQualifiedName (p<portal>_<name>) or
                    # the objectTypeId (2-<id>). The bare schema name is not
                    # accepted by HubSpot and causes 400s.
                    fully_qualified = str(
                        schema.get("fullyQualifiedName") or ""
                    ).strip().lower()
                    object_type_id = str(schema.get("objectTypeId") or "").strip().lower()
                    key = fully_qualified or object_type_id or schema_name
                    if not key or not _OBJECT_TYPE_RE.fullmatch(key):
                        continue
                    labels_raw = schema.get("labels")
                    labels: dict[str, Any] = labels_raw if isinstance(labels_raw, dict) else {}
                    custom.append({
                        "key": key,
                        "label": (
                            str(labels.get("plural") or "").strip()
                            or str(labels.get("singular") or "").strip()
                            or (schema_name or key).replace("_", " ").title()
                        ),
                        "object_type_id": schema.get("objectTypeId"),
                        "fully_qualified_name": schema.get("fullyQualifiedName"),
                        "is_custom": True,
                    })
                pages += 1
                paging = data.get("paging") if isinstance(data, dict) else None
                nxt = (paging or {}).get("next") if isinstance(paging, dict) else None
                cursor = str(nxt.get("after") or "") if isinstance(nxt, dict) else None
                if not cursor or pages >= 10:
                    break
        except asyncio.CancelledError:
            raise
        except ConnectorError as exc:
            # Malformed schema payloads degrade to standard objects. Auth,
            # permission, rate-limit and availability failures must surface
            # so the UI can prompt a reconnect or retry.
            if exc.code == ConnectorErrorCode.BAD_REQUEST.value:
                custom_error = f"Custom object discovery failed: {exc}"
            else:
                raise
        except Exception as exc:  # noqa: BLE001 - degrade to standard objects
            custom_error = f"Custom object discovery failed: {exc}"

        custom.sort(key=lambda item: (item["label"].lower(), item["key"]))
        objects = standard + custom
        return {
            "objects": objects,
            "count": len(objects),
            "standard_count": len(standard),
            "custom_count": len(custom),
            "custom_objects_available": custom_error is None,
            "custom_error": custom_error,
        }

    # ------------------------------------------------------------------
    # Operations (CRM v3 is uniform across standard objects)
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_filters(raw_filters: Any, *, where: str) -> list[dict[str, Any]]:
        if not isinstance(raw_filters, list):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"HubSpot {where} must be an array of filter objects.",
                retryable=False,
            )
        normalized: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_filters):
            if not isinstance(item, dict):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"HubSpot {where}[{idx}] must be an object.",
                    retryable=False,
                )
            prop = item.get("propertyName") or item.get("property_name") or item.get("property")
            prop = str(prop or "").strip()
            if not _PROPERTY_NAME_RE.fullmatch(prop):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"HubSpot {where}[{idx}] has an invalid property name '{prop}'.",
                    retryable=False,
                )
            operator = str(item.get("operator") or "EQ").strip().upper()
            if operator not in SEARCH_OPERATORS:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"HubSpot {where}[{idx}] has unsupported operator '{operator}'. "
                    f"Supported: {', '.join(sorted(SEARCH_OPERATORS))}.",
                    retryable=False,
                )
            entry: dict[str, Any] = {"propertyName": prop, "operator": operator}
            if operator not in ("HAS_PROPERTY", "NOT_HAS_PROPERTY"):
                if "value" not in item or item.get("value") is None:
                    raise make_connector_error(
                        ConnectorErrorCode.BAD_REQUEST,
                        f"HubSpot {where}[{idx}] operator {operator} requires a value.",
                        retryable=False,
                    )
                value = item.get("value")
                if isinstance(value, (dict, list)):
                    raise make_connector_error(
                        ConnectorErrorCode.BAD_REQUEST,
                        f"HubSpot {where}[{idx}] value must be a scalar or scalar array.",
                        retryable=False,
                    )
                entry["value"] = value
            normalized.append(entry)
        return normalized

    @classmethod
    def _normalize_filter_groups(
        cls,
        filter_groups: Any,
        filters: Any,
        search_field: str,
        search_value: Any,
        operator: str,
    ) -> list[dict[str, Any]]:
        groups: list[dict[str, Any]] = []
        raw_groups = filter_groups
        if isinstance(raw_groups, dict):
            raw_groups = [raw_groups]
        if raw_groups:
            if not isinstance(raw_groups, list):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "HubSpot filter_groups must be an array of {filters:[...]} groups.",
                    retryable=False,
                )
            for g_idx, group in enumerate(raw_groups):
                if isinstance(group, list):
                    entries = cls._normalize_filters(group, where=f"filter_groups[{g_idx}]")
                elif isinstance(group, dict):
                    entries = cls._normalize_filters(
                        group.get("filters", []), where=f"filter_groups[{g_idx}].filters"
                    )
                else:
                    raise make_connector_error(
                        ConnectorErrorCode.BAD_REQUEST,
                        f"HubSpot filter_groups[{g_idx}] must be an object or array.",
                        retryable=False,
                    )
                if entries:
                    groups.append({"filters": entries})
        elif filters:
            entries = cls._normalize_filters(filters, where="filters")
            if entries:
                groups.append({"filters": entries})
        if not groups:
            if search_value is None or str(search_value) == "":
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "HubSpot search requires search_value (with search_field) or a non-empty filter_groups array.",
                    retryable=False,
                )
            field_name = str(search_field or "email").strip()
            if not _PROPERTY_NAME_RE.fullmatch(field_name):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"HubSpot search has an invalid search_field '{field_name}'.",
                    retryable=False,
                )
            op = str(operator or "EQ").strip().upper()
            if op not in SEARCH_OPERATORS:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"HubSpot search has unsupported operator '{op}'.",
                    retryable=False,
                )
            entry = {"propertyName": field_name, "operator": op}
            if op not in ("HAS_PROPERTY", "NOT_HAS_PROPERTY"):
                entry["value"] = search_value
            groups.append({"filters": [entry]})
        return groups

    @classmethod
    def _normalize_sorts(cls, sorts: Any) -> list[dict[str, str]]:
        normalized: list[dict[str, str]] = []
        if not sorts:
            return normalized
        if isinstance(sorts, dict):
            sorts = [sorts]
        if not isinstance(sorts, list):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "HubSpot sorts must be an array of {propertyName, direction} objects.",
                retryable=False,
            )
        for idx, item in enumerate(sorts):
            if not isinstance(item, dict):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"HubSpot sorts[{idx}] must be an object.",
                    retryable=False,
                )
            prop = str(
                item.get("propertyName") or item.get("property_name") or item.get("property") or ""
            ).strip()
            if not _PROPERTY_NAME_RE.fullmatch(prop):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"HubSpot sorts[{idx}] has an invalid property name '{prop}'.",
                    retryable=False,
                )
            direction = str(item.get("direction") or "DESCENDING").strip().upper()
            if direction not in ("ASCENDING", "DESCENDING"):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"HubSpot sorts[{idx}] direction must be ASCENDING or DESCENDING.",
                    retryable=False,
                )
            normalized.append({"propertyName": prop, "direction": direction})
        return normalized

    @staticmethod
    def _normalize_property_list(properties: Any) -> list[str]:
        if not properties:
            return []
        if isinstance(properties, str):
            properties = [part.strip() for part in properties.split(",") if part.strip()]
        if not isinstance(properties, (list, tuple)):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "HubSpot properties must be an array of property names.",
                retryable=False,
            )
        out: list[str] = []
        for prop in properties:
            name = str(prop or "").strip()
            if not name:
                continue
            if not _PROPERTY_NAME_RE.fullmatch(name):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"HubSpot search has an invalid property name '{name}'.",
                    retryable=False,
                )
            out.append(name)
        return out

    async def search_records(
        self,
        creds: dict[str, Any],
        object_type: str,
        search_field: str = "",
        search_value: Any = None,
        timeout: float = 30.0,
        *,
        limit: int = 10,
        after: str | None = None,
        return_all: bool = False,
        max_pages: int = 10,
        filter_groups: Any = None,
        filters: Any = None,
        operator: str = "EQ",
        sorts: Any = None,
        properties: Any = None,
    ) -> dict[str, Any]:
        """Search records with filter groups, sorting and cursor pagination.

        Without ``filter_groups``/``filters`` this preserves the legacy
        ``search_field = search_value`` contract. Page two onward carries
        HubSpot's ``offset.after`` cursor in the request body.
        """
        ot = self._object_type(object_type)
        if limit < 1:
            limit = 10
        if limit > 100:
            limit = 100
        groups = self._normalize_filter_groups(
            filter_groups, filters, search_field, search_value, operator
        )
        sorts_norm = self._normalize_sorts(sorts)
        props_norm = self._normalize_property_list(properties)

        results: list[dict[str, Any]] = []
        cursor = str(after).strip() if after else None
        pages = 0
        paging: dict[str, Any] | None = None

        while True:
            body: dict[str, Any] = {
                "filterGroups": groups,
                "limit": limit,
            }
            if sorts_norm:
                body["sorts"] = sorts_norm
            if props_norm:
                body["properties"] = props_norm
            if cursor:
                body["offset"] = {"after": cursor}

            response = await self.request(
                creds, "POST", f"/crm/v3/objects/{ot}/search",
                json_body=body,
                timeout=timeout,
            )
            self._raise_for_status(response, "search")
            try:
                data = response.json()
            except ValueError as exc:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "HubSpot search returned malformed JSON.",
                    retryable=False,
                ) from exc
            if not isinstance(data, dict):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "HubSpot search returned an unexpected payload.",
                    retryable=False,
                )

            results.extend(data.get("results") or [])
            pages += 1

            paging = data.get("paging") if isinstance(data.get("paging"), dict) else None
            nxt = (paging or {}).get("next") if paging else None
            cursor = str(nxt.get("after") or "") if isinstance(nxt, dict) else None

            if not return_all or not cursor or pages >= max_pages:
                break

        record = results[0] if results else None
        return {
            "found": record is not None,
            "record": record,
            "records": results,
            "object_type": ot,
            "search_field": search_field,
            "total": len(results),
            "pages_fetched": pages,
            "has_more": bool(cursor),
            "next_offset": cursor or None,
            "filter_groups_count": len(groups),
        }

    async def create_engagement(
        self,
        creds: dict[str, Any],
        engagement_type: str,
        properties: dict[str, Any],
        *,
        associations: list[dict[str, Any]] | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Create an activity object (note/task/call/email/meeting) and link it."""
        key = str(engagement_type or "").strip().lower()
        object_type = ENGAGEMENT_OBJECT_TYPES.get(key)
        if not object_type:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Unsupported HubSpot engagement_type '{engagement_type}'. "
                "Use note, task, call, email, or meeting.",
                retryable=False,
            )
        if not isinstance(properties, dict) or not properties:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "create_engagement requires a non-empty properties map.",
                retryable=False,
            )
        created = await self.create_record(creds, object_type, properties, timeout=timeout)
        record_id = str(created.get("id") or "")
        linked: list[dict[str, Any]] = []
        for entry in associations or []:
            if not isinstance(entry, dict):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "associations entries must be {object_type, record_id} objects.",
                    retryable=False,
                )
            to_type = entry.get("object_type") or entry.get("to_object_type")
            to_id = entry.get("record_id") or entry.get("to_record_id") or entry.get("id")
            if not to_type or not to_id:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "Each association requires object_type and record_id.",
                    retryable=False,
                )
            linked.append(
                await self.associate_default(
                    creds, object_type, record_id, str(to_type), str(to_id), timeout=timeout
                )
            )
        return {
            "id": record_id,
            "object_type": object_type,
            "engagement_type": key,
            "record": created.get("record"),
            "associations": linked,
            "success": True,
        }

    async def associate_default(
        self,
        creds: dict[str, Any],
        from_object_type: str,
        from_record_id: str,
        to_object_type: str,
        to_record_id: str,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        from_ot = self._object_type(from_object_type)
        to_ot = self._object_type(to_object_type)
        fid = str(from_record_id or "").strip()
        tid = str(to_record_id or "").strip()
        if not fid or not tid:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "associate_default requires from_record_id and to_record_id.",
                retryable=False,
            )
        response = await self.request(
            creds, "PUT",
            f"/crm/v4/objects/{from_ot}/{fid}/associations/default/{to_ot}/{tid}",
            timeout=timeout,
        )
        self._raise_for_status(response, "associate")
        return {
            "from_object_type": from_ot,
            "from_record_id": fid,
            "to_object_type": to_ot,
            "to_record_id": tid,
            "success": True,
        }

    @staticmethod
    def _list_id(value: Any) -> str:
        raw = str(value or "").strip()
        if not re.fullmatch(r"\d{1,32}", raw):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "HubSpot list_id must be a numeric list id.",
                retryable=False,
            )
        return raw

    async def _resolve_contact_id(
        self,
        creds: dict[str, Any],
        *,
        record_id: Any = "",
        email: str = "",
        timeout: float = 30.0,
    ) -> str:
        rid = str(record_id or "").strip()
        email_clean = str(email or "").strip()
        if not rid and email_clean:
            found = await self.search_records(
                creds, "contacts", "email", email_clean,
                timeout=timeout, limit=1,
            )
            record = found.get("record") if found.get("found") else None
            if not isinstance(record, dict) or not record.get("id"):
                raise make_connector_error(
                    ConnectorErrorCode.NOT_FOUND,
                    f"No HubSpot contact found for email '{email_clean}'.",
                    retryable=False,
                )
            rid = str(record.get("id"))
        if not rid:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "A contact record_id or email is required.",
                retryable=False,
            )
        if not rid.isdigit():
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "HubSpot contact record_id must be numeric.",
                retryable=False,
            )
        return rid

    async def add_contact_to_list(
        self,
        creds: dict[str, Any],
        list_id: Any,
        *,
        email: str = "",
        record_id: Any = "",
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        lid = self._list_id(list_id)
        email_clean = str(email or "").strip()
        rid = await self._resolve_contact_id(
            creds, record_id=record_id, email=email_clean, timeout=timeout
        )
        response = await self.request(
            creds, "PUT", f"/crm/v3/lists/{lid}/memberships/add",
            json_body=[rid], timeout=timeout,
        )
        self._raise_for_status(response, "add to list")
        data: dict[str, Any] = {}
        if response.content:
            try:
                parsed = response.json()
                if isinstance(parsed, dict):
                    data = parsed
            except ValueError:
                data = {}
        return {
            "success": True,
            "list_id": lid,
            "email": email_clean or None,
            "record_id": rid,
            "http_status": response.status_code,
            # HubSpot's add endpoint spells this `recordsIdsAdded`.
            "added": list(data.get("recordsIdsAdded") or data.get("recordIdsAdded") or []),
            "missing": list(data.get("recordsMissing") or []),
        }

    async def remove_contact_from_list(
        self,
        creds: dict[str, Any],
        list_id: Any,
        *,
        record_id: Any = "",
        email: str = "",
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        lid = self._list_id(list_id)
        email_clean = str(email or "").strip()
        rid = await self._resolve_contact_id(
            creds, record_id=record_id, email=email_clean, timeout=timeout
        )
        response = await self.request(
            creds, "PUT", f"/crm/v3/lists/{lid}/memberships/remove",
            json_body=[rid], timeout=timeout,
        )
        self._raise_for_status(response, "remove from list")
        data: dict[str, Any] = {}
        if response.content:
            try:
                parsed = response.json()
                if isinstance(parsed, dict):
                    data = parsed
            except ValueError:
                data = {}
        return {
            "success": True,
            "list_id": lid,
            "email": email_clean or None,
            "record_id": rid,
            "http_status": response.status_code,
            "removed": list(data.get("recordIdsRemoved") or data.get("recordsIdsRemoved") or []),
            "missing": list(data.get("recordsMissing") or []),
        }

    async def list_records(
        self,
        creds: dict[str, Any],
        object_type: str,
        timeout: float = 30.0,
        *,
        limit: int = 100,
        after: str | None = None,
        properties: list[str] | None = None,
        archived: bool = False,
        return_all: bool = False,
        max_pages: int = 10,
    ) -> dict[str, Any]:
        """Page through every record of an object with the v3 cursor contract.

        ``GET /crm/v3/objects/{type}?limit=N&after=CURSOR`` returns
        ``paging.next.after``; that cursor is fed into the following request.
        """
        ot = self._object_type(object_type)
        if limit < 1 or limit > 250:
            limit = 100

        results: list[dict[str, Any]] = []
        cursor = str(after).strip() if after else None
        pages = 0
        next_cursor: str | None = None

        while True:
            params: dict[str, Any] = {"limit": limit}
            if cursor:
                params["after"] = cursor
            if properties:
                params["properties"] = ",".join(str(p) for p in properties)
            if archived:
                params["archived"] = "true"

            response = await self.request(
                creds, "GET", f"/crm/v3/objects/{ot}", params=params, timeout=timeout,
            )
            self._raise_for_status(response, "list")
            try:
                data = response.json()
            except ValueError as exc:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "HubSpot list returned malformed JSON.",
                    retryable=False,
                ) from exc
            if not isinstance(data, dict):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "HubSpot list returned an unexpected payload.",
                    retryable=False,
                )

            results.extend(data.get("results") or [])
            pages += 1

            paging = data.get("paging") if isinstance(data.get("paging"), dict) else None
            nxt = (paging or {}).get("next") if paging else None
            next_cursor = str(nxt.get("after") or "") if isinstance(nxt, dict) else None

            if not return_all or not next_cursor or pages >= max_pages:
                break
            cursor = next_cursor

        return {
            "object_type": ot,
            "records": results,
            "count": len(results),
            "pages_fetched": pages,
            "has_more": bool(next_cursor),
            "next_cursor": next_cursor or None,
        }

    async def delete_record(
        self,
        creds: dict[str, Any],
        object_type: str,
        record_id: str,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Delete a record, reporting the outcome from the actual HTTP status.

        HubSpot answers 204 with an empty body on success, so ``deleted`` is
        derived from the status line rather than from a payload we may not have
        received. A rejected call raises before anything is reported.
        """
        ot = self._object_type(object_type)
        response = await self.request(
            creds, "DELETE", f"/crm/v3/objects/{ot}/{record_id}", timeout=timeout,
        )
        self._raise_for_status(response, "delete")

        body: Any = None
        if response.content:
            try:
                body = response.json()
            except ValueError:
                body = None

        if isinstance(body, dict) and "deleted" in body:
            deleted = bool(body.get("deleted"))
        else:
            # No body (204) or an unstructured one: the 2xx status is the proof.
            deleted = 200 <= response.status_code < 300

        return {
            "id": record_id,
            "object_type": ot,
            "deleted": deleted,
            "http_status": response.status_code,
            "raw": body,
        }

    async def get_record(self, creds: dict[str, Any], object_type: str, record_id: str, timeout: float = 30.0) -> dict[str, Any]:
        ot = self._object_type(object_type)
        response = await self.request(
            creds, "GET", f"/crm/v3/objects/{ot}/{record_id}", timeout=timeout
        )
        self._raise_for_status(response, "get")
        return {"record": response.json()}

    async def create_record(self, creds: dict[str, Any], object_type: str, properties: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
        ot = self._object_type(object_type)
        response = await self.request(
            creds, "POST", f"/crm/v3/objects/{ot}",
            json_body={"properties": properties}, timeout=timeout,
        )
        self._raise_for_status(response, "create")
        record = response.json()
        return {"id": str(record.get("id", "")), "record": record, "success": True}

    async def update_record(self, creds: dict[str, Any], object_type: str, record_id: str, properties: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
        ot = self._object_type(object_type)
        response = await self.request(
            creds, "PATCH", f"/crm/v3/objects/{ot}/{record_id}",
            json_body={"properties": properties}, timeout=timeout,
        )
        self._raise_for_status(response, "update")
        record = response.json()
        return {"id": str(record.get("id", "")), "record": record, "success": True}

    async def get_properties(self, creds: dict[str, Any], object_type: str, timeout: float = 30.0) -> dict[str, Any]:
        ot = self._object_type(object_type)
        props: list[dict[str, Any]] = []
        after: str | None = None
        pages = 0
        while True:
            params: dict[str, Any] = {"limit": 100}
            if after:
                params["after"] = after
            response = await self.request(
                creds, "GET", f"/crm/v3/properties/{ot}",
                params=params, timeout=timeout,
            )
            self._raise_for_status(response, "get properties")
            data = response.json()
            page = data.get("results") if isinstance(data, dict) else []
            if isinstance(page, list):
                props.extend(item for item in page if isinstance(item, dict))
            pages += 1
            paging = data.get("paging") if isinstance(data, dict) else None
            nxt = paging.get("next") if isinstance(paging, dict) else None
            after = str(nxt.get("after") or "").strip() if isinstance(nxt, dict) else None
            if not after or pages >= 50:
                break
        return {"object_type": ot, "properties": props, "count": len(props), "success": True}

    async def associate_records(
        self,
        creds: dict[str, Any],
        from_object_type: str,
        from_record_id: str,
        to_object_type: str,
        to_record_id: str,
        association_type_id: str = "1",
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        from_ot = self._object_type(from_object_type)
        to_ot = self._object_type(to_object_type)
        fid = str(from_record_id or "").strip()
        tid = str(to_record_id or "").strip()
        aid = str(association_type_id or "1").strip()
        if not fid or not tid:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "associate_records requires from_record_id and to_record_id.",
                retryable=False,
            )
        response = await self.request(
            creds, "PUT", f"/crm/v3/objects/{from_ot}/{fid}/associations/{to_ot}/{tid}/{aid}",
            timeout=timeout,
        )
        self._raise_for_status(response, "associate")
        return {
            "from_object_type": from_ot,
            "from_record_id": fid,
            "to_object_type": to_ot,
            "to_record_id": tid,
            "association_type_id": aid,
            "success": True,
        }

    async def list_contact_lists(
        self,
        creds: dict[str, Any],
        timeout: float = 30.0,
        *,
        limit: int = 250,
    ) -> dict[str, Any]:
        """List HubSpot lists using the modern Lists API (requires crm.lists.read)."""
        try:
            count = int(limit)
        except (TypeError, ValueError):
            count = 250
        count = max(1, min(count, 250))
        response = await self.request(
            creds, "POST", "/crm/v3/lists/search",
            json_body={
                "objectTypeId": "0-1",
                "processingTypes": ["MANUAL", "SNAPSHOT", "DYNAMIC"],
            },
            timeout=timeout,
        )
        self._raise_for_status(response, "list contact lists")
        try:
            data = response.json()
        except ValueError as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "HubSpot list contact lists returned malformed JSON.",
                retryable=False,
            ) from exc
        raw_lists = data.get("lists") if isinstance(data, dict) else None
        if not isinstance(raw_lists, list):
            raw_lists = []
        lists: list[dict[str, Any]] = []
        for item in raw_lists[:count]:
            if not isinstance(item, dict):
                continue
            list_id = item.get("listId")
            if list_id is None:
                list_id = item.get("id")
            if list_id is None:
                continue
            raw_extra = item.get("additionalProperties")
            extra: dict[str, Any] = raw_extra if isinstance(raw_extra, dict) else {}
            raw_size = extra.get("hs_list_size", item.get("numContacts", item.get("size", 0)))
            try:
                size = int(raw_size or 0)
            except (TypeError, ValueError):
                size = 0
            lists.append({
                "id": str(list_id),
                "name": str(item.get("name") or f"List {list_id}"),
                "size": size,
            })
        return {"lists": lists, "count": len(lists), "success": True}

    async def get_owner(self, creds: dict[str, Any], owner_id: str, timeout: float = 30.0) -> dict[str, Any]:
        oid = str(owner_id or "").strip()
        if not oid:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=get_owner requires owner_id.",
                retryable=False,
            )
        response = await self.request(creds, "GET", f"/crm/v3/owners/{oid}", timeout=timeout)
        self._raise_for_status(response, "get owner")
        data = response.json()
        return {
            "id": str(data.get("id", "")),
            "email": data.get("email"),
            "first_name": data.get("firstName"),
            "last_name": data.get("lastName"),
            "user_id": data.get("userId"),
            "teams": [team.get("name") for team in (data.get("teams") or [])],
        }

    async def list_owners(self, creds: dict[str, Any], limit: int = 100, timeout: float = 30.0) -> dict[str, Any]:
        response = await self.request(
            creds,
            "GET",
            "/crm/v3/owners",
            params={"limit": max(1, min(int(limit or 100), 500))},
            timeout=timeout,
        )
        self._raise_for_status(response, "list owners")
        body = response.json() if response.content else {}
        owners = []
        for item in body.get("results", []) or []:
            owners.append(
                {
                    "id": str(item.get("id", "")),
                    "email": item.get("email"),
                    "first_name": item.get("firstName"),
                    "last_name": item.get("lastName"),
                    "user_id": item.get("userId"),
                }
            )
        return {"owners": owners, "count": len(owners), "success": True}

    async def list_pipelines(self, creds: dict[str, Any], object_type: str, timeout: float = 30.0) -> dict[str, Any]:
        ot = self._object_type(object_type)
        if ot not in ("deals", "tickets"):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "list_pipelines supports deals or tickets.",
                retryable=False,
            )
        response = await self.request(creds, "GET", f"/crm/v3/pipelines/{ot}", timeout=timeout)
        self._raise_for_status(response, "list pipelines")
        data = response.json()
        pipelines = [
            {
                "id": pipeline.get("id"),
                "label": pipeline.get("label"),
                "display_order": pipeline.get("displayOrder"),
                "stages": [
                    {
                        "id": stage.get("id"),
                        "label": stage.get("label"),
                        "display_order": stage.get("displayOrder"),
                        "probability": stage.get("metadata", {}).get("probability"),
                    }
                    for stage in (pipeline.get("stages") or [])
                ],
            }
            for pipeline in (data.get("results") or [])
        ]
        return {"object_type": ot, "pipelines": pipelines, "count": len(pipelines)}

    # ------------------------------------------------------------------
    # Forms API (marketing forms + secure submissions)
    # ------------------------------------------------------------------

    @staticmethod
    def _form_id(form_id: Any) -> str:
        value = str(form_id or "").strip()
        if not _FORM_ID_RE.fullmatch(value):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "HubSpot form_id must be a form GUID (letters, digits, '-' or '_').",
                retryable=False,
            )
        return value

    @staticmethod
    def _portal_id(portal_id: Any) -> str:
        value = str(portal_id or "").strip()
        if not _PORTAL_ID_RE.fullmatch(value):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "HubSpot portal_id must be a numeric portal id (or connect OAuth so hub_id is stored).",
                retryable=False,
            )
        return value

    @staticmethod
    def _normalize_form_fields(raw_fields: Any) -> list[dict[str, Any]]:
        if isinstance(raw_fields, dict):
            entries: list[dict[str, Any]] = []
            for name, value in raw_fields.items():
                entries.append({"name": name, "value": value})
        elif isinstance(raw_fields, list):
            entries = []
            for item in raw_fields:
                if not isinstance(item, dict):
                    raise make_connector_error(
                        ConnectorErrorCode.BAD_REQUEST,
                        "HubSpot form fields list entries must be {name, value} objects.",
                        retryable=False,
                    )
                entries.append(dict(item))
        else:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "HubSpot submit_form needs form_fields as an object map or list of {name, value} objects.",
                retryable=False,
            )
        if not entries:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "HubSpot submit_form needs at least one form field.",
                retryable=False,
            )
        if len(entries) > 1000:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "HubSpot submit_form accepts at most 1000 fields per submission.",
                retryable=False,
            )
        normalized: list[dict[str, Any]] = []
        for idx, entry in enumerate(entries):
            name = str(entry.get("name") or entry.get("field") or "").strip()
            if not _FORM_FIELD_NAME_RE.fullmatch(name):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"HubSpot form field[{idx}] has an invalid name '{name}'.",
                    retryable=False,
                )
            value = entry.get("value")
            if value is None:
                value = ""
            if isinstance(value, (dict, list, tuple, set)):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"HubSpot form field '{name}' value must be a scalar.",
                    retryable=False,
                )
            field_out: dict[str, Any] = {"name": name, "value": str(value)}
            object_type_id = entry.get("objectTypeId") or entry.get("object_type_id")
            if object_type_id not in (None, ""):
                field_out["objectTypeId"] = str(object_type_id).strip()
            normalized.append(field_out)
        return normalized

    async def get_form_fields(
        self,
        creds: dict[str, Any],
        form_id: Any,
        *,
        archived: bool | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Fetch a HubSpot form definition and flatten its fields for mapping."""
        fid = self._form_id(form_id)
        params: dict[str, Any] = {}
        if archived is not None:
            params["archived"] = "true" if archived else "false"
        response = await self.request(
            creds, "GET", f"/marketing/v3/forms/{fid}",
            params=params or None, timeout=timeout,
        )
        self._raise_for_status(response, "get form fields")
        try:
            data = response.json()
        except ValueError as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "HubSpot get form fields returned malformed JSON.",
                retryable=False,
            ) from exc
        if not isinstance(data, dict):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "HubSpot get form fields returned an unexpected payload.",
                retryable=False,
            )
        fields: list[dict[str, Any]] = []
        for group in data.get("fieldGroups") or []:
            if not isinstance(group, dict):
                continue
            group_type = group.get("groupType")
            for item in group.get("fields") or []:
                if not isinstance(item, dict):
                    continue
                field_out: dict[str, Any] = {
                    key: item.get(key)
                    for key in (
                        "objectTypeId", "name", "label", "fieldType",
                        "required", "hidden", "validation", "description",
                        "placeholder", "defaultValue",
                    )
                    if key in item
                }
                if group_type:
                    field_out["groupType"] = group_type
                raw_options = item.get("options")
                if isinstance(raw_options, list):
                    field_out["options"] = [
                        {
                            "label": option.get("label"),
                            "value": option.get("value"),
                        }
                        for option in raw_options
                        if isinstance(option, dict)
                    ]
                fields.append(field_out)
        return {
            "success": True,
            "form_id": str(data.get("id") or fid),
            "name": str(data.get("name") or ""),
            "form_type": str(data.get("formType") or ""),
            "archived": bool(data.get("archived", False)),
            "updated_at": data.get("updatedAt"),
            "fields": fields,
            "count": len(fields),
            "form": data,
        }

    async def submit_form(
        self,
        creds: dict[str, Any],
        form_id: Any,
        portal_id: Any,
        raw_fields: Any,
        *,
        context: dict[str, Any] | None = None,
        legal_consent_options: dict[str, Any] | None = None,
        submitted_at: str | None = None,
        skip_validation: bool = False,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Submit data to a HubSpot form via the authenticated secure endpoint."""
        fid = self._form_id(form_id)
        portal = self._portal_id(portal_id or creds.get("hub_id"))
        fields = self._normalize_form_fields(raw_fields)
        body: dict[str, Any] = {"fields": fields}
        if context is not None:
            if not isinstance(context, dict):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "HubSpot submit_form context must be an object.",
                    retryable=False,
                )
            if context:
                body["context"] = context
        if legal_consent_options is not None:
            if not isinstance(legal_consent_options, dict):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "HubSpot submit_form legal_consent_options must be an object.",
                    retryable=False,
                )
            if legal_consent_options:
                body["legalConsentOptions"] = legal_consent_options
        if submitted_at not in (None, ""):
            body["submittedAt"] = str(submitted_at).strip()
        if skip_validation:
            body["skipValidation"] = True
        url = (
            f"{HUBSPOT_FORMS_SUBMIT_BASE}/submissions/v3/integration/secure/"
            f"submit/{portal}/{fid}"
        )
        response = await self.request_absolute(
            creds, "POST", url, json_body=body, timeout=timeout,
        )
        self._raise_for_status(response, "submit form")
        payload: Any = {}
        if response.content:
            try:
                parsed = response.json()
                if isinstance(parsed, dict):
                    payload = parsed
            except ValueError:
                payload = {"text": response.text}
        return {
            "success": True,
            "form_id": fid,
            "portal_id": portal,
            "http_status": response.status_code,
            "inline_message": payload.get("inlineMessage") if isinstance(payload, dict) else None,
            "redirect_uri": payload.get("redirectUri") if isinstance(payload, dict) else None,
            "response": payload,
        }

