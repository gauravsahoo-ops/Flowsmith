"""Final native connectors for the remaining catalog gaps.

This module closes the last vendor/retired/security catalog cases honestly:

* Twist exposes read-only workspace, channel, thread, comment, inbox, and
  search operations against the fixed ``https://api.twist.com/api/v3`` host.
  Authentication is a user-supplied OAuth access token; no refresh grant is
  assumed because Twist's public OAuth documentation does not publish one.
* Philips Hue talks to an explicitly supplied local bridge IPv4 address with
  an application key. A dedicated :class:`SafeHTTPClient` allowlists exactly
  that bridge host on HTTP port 80, so the SSRF policy still rejects every
  other host instead of opening a general private-network path.
* LinkedIn exposes only the stable OIDC ``/v2/userinfo`` endpoint with a
  user-supplied OAuth access token. Profile, organization, and post APIs stay
  partner-gated and are not advertised.

``form``, ``flow``, and ``execute_command`` remain explicitly unsupported.
No operation accepts a caller-supplied endpoint URL, and none fabricates a
successful result when the vendor rejects the request.
"""

from __future__ import annotations

import ipaddress
import json
import math
import re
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


TWIST_API_BASE = "https://api.twist.com/api/v3"
TWIST_CONNECTOR_KEY = "twist"

LINKEDIN_USERINFO_URL = "https://api.linkedin.com/v2/userinfo"
LINKEDIN_CONNECTOR_KEY = "linked_in"

PHILIPS_HUE_CONNECTOR_KEY = "philips_hue"
PHILIPS_HUE_BASE_TEMPLATE = "http://{bridge_ip}/api/{application_key}"
PHILIPS_HUE_HTTP_PORT = 80

_HUE_APPLICATION_KEY_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")
_HUE_RESOURCE_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_PATH_FIELD_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


@dataclass(frozen=True)
class FinalVendorOperation:
    """One explicit read-only operation: fixed method plus relative path."""

    key: str
    display_name: str
    method: str
    path: str
    requires: tuple[str, ...] = ()
    query_params: tuple[str, ...] = ()
    retryable: bool = True
    idempotency: str = "idempotent"
    description: str = ""


@dataclass(frozen=True)
class FinalVendorSpec:
    """Fixed host, credential contract, and operation map for a connector."""

    key: str
    display_name: str
    description: str
    category: str
    base_url: str
    credential_fields: tuple[str, ...]
    secret_fields: tuple[str, ...]
    operations: dict[str, FinalVendorOperation]
    auth: str = "bearer"
    credential_description: str = ""


# ---------------------------------------------------------------------------
# Twist (read-only, static access token)
# ---------------------------------------------------------------------------

TWIST_OPERATIONS: dict[str, FinalVendorOperation] = {
    "get_session_user": FinalVendorOperation(
        key="get_session_user",
        display_name="Get Current User",
        method="GET",
        path="/users/get_session_user",
        description="Return the Twist user associated with the access token.",
    ),
    "get_default_workspace": FinalVendorOperation(
        key="get_default_workspace",
        display_name="Get Default Workspace",
        method="GET",
        path="/workspaces/get_default",
        description="Return the authenticated user's default workspace.",
    ),
    "list_workspaces": FinalVendorOperation(
        key="list_workspaces",
        display_name="List Workspaces",
        method="GET",
        path="/workspaces/get",
        description="List every workspace the authenticated user belongs to.",
    ),
    "get_workspace": FinalVendorOperation(
        key="get_workspace",
        display_name="Get Workspace",
        method="GET",
        path="/workspaces/getone",
        requires=("id",),
        query_params=("id",),
        description="Fetch one workspace by its numeric id.",
    ),
    "list_channels": FinalVendorOperation(
        key="list_channels",
        display_name="List Channels",
        method="GET",
        path="/channels/get",
        requires=("workspace_id",),
        query_params=("workspace_id", "archived"),
        description=(
            "List channels in a workspace. Pass archived as an optional "
            "boolean parameter."
        ),
    ),
    "get_channel": FinalVendorOperation(
        key="get_channel",
        display_name="Get Channel",
        method="GET",
        path="/channels/getone",
        requires=("id",),
        query_params=("id",),
        description="Fetch one channel by its numeric id.",
    ),
    "list_threads": FinalVendorOperation(
        key="list_threads",
        display_name="List Threads",
        method="GET",
        path="/threads/get",
        requires=("channel_id",),
        query_params=(
            "channel_id",
            "as_ids",
            "filter_by",
            "limit",
            "newer_than_ts",
            "older_than_ts",
            "before_id",
            "after_id",
            "workspace_id",
            "is_pinned",
            "is_starred",
            "order_by",
            "exclude_thread_ids",
        ),
        description=(
            "List threads in a channel. Pagination and filter parameters are "
            "declared explicitly; unknown query keys are not forwarded."
        ),
    ),
    "get_thread": FinalVendorOperation(
        key="get_thread",
        display_name="Get Thread",
        method="GET",
        path="/threads/getone",
        requires=("id",),
        query_params=("id",),
        description="Fetch one thread by its numeric id.",
    ),
    "list_comments": FinalVendorOperation(
        key="list_comments",
        display_name="List Comments",
        method="GET",
        path="/comments/get",
        requires=("thread_id",),
        query_params=(
            "thread_id",
            "newer_than_ts",
            "older_than_ts",
            "from_obj_index",
            "to_obj_index",
            "limit",
            "order_by",
            "as_ids",
        ),
        description="List comments in a thread with explicit pagination fields.",
    ),
    "get_comment": FinalVendorOperation(
        key="get_comment",
        display_name="Get Comment",
        method="GET",
        path="/comments/getone",
        requires=("id",),
        query_params=("id",),
        description="Fetch one comment by its numeric id.",
    ),
    "get_inbox": FinalVendorOperation(
        key="get_inbox",
        display_name="Get Inbox",
        method="GET",
        path="/inbox/get",
        requires=("workspace_id",),
        query_params=(
            "workspace_id",
            "limit",
            "newer_than_ts",
            "older_than_ts",
            "archive_filter",
            "order_by",
            "exclude_thread_ids",
        ),
        description="Return the authenticated user's inbox for a workspace.",
    ),
    "search": FinalVendorOperation(
        key="search",
        display_name="Search",
        method="GET",
        path="/search",
        requires=("workspace_id", "query"),
        query_params=(
            "workspace_id",
            "query",
            "limit",
            "cursor_mark",
            "type",
            "title",
            "from_user_id",
            "to_user_id",
            "to_group_id",
            "conversation_ids",
            "channel_ids",
            "before_ts",
            "after_ts",
        ),
        description=(
            "Search channels, threads, and conversations in a workspace. "
            "List filters are JSON-encoded exactly as Twist documents them."
        ),
    ),
}


TWIST_SPEC = FinalVendorSpec(
    key=TWIST_CONNECTOR_KEY,
    display_name="Twist",
    description=(
        "Read-only Twist workspaces, channels, threads, comments, inbox, and "
        "search using a user-supplied OAuth access token. Token refresh is "
        "outside this connector; supply a currently valid token."
    ),
    category="communication",
    base_url=TWIST_API_BASE,
    credential_fields=("access_token",),
    secret_fields=("access_token",),
    operations=TWIST_OPERATIONS,
    auth="bearer_access_token",
    credential_description=(
        "Twist OAuth access token. The public Twist OAuth documentation does "
        "not publish a refresh-token grant contract, so this connector does not "
        "attempt to refresh or silently reuse an expired token."
    ),
)


# ---------------------------------------------------------------------------
# LinkedIn (read-only OIDC userinfo, static access token)
# ---------------------------------------------------------------------------

LINKEDIN_OPERATIONS: dict[str, FinalVendorOperation] = {
    "get_userinfo": FinalVendorOperation(
        key="get_userinfo",
        display_name="Get OIDC User Info",
        method="GET",
        path="/userinfo",
        description=(
            "Return the OpenID Connect userinfo claims for the supplied "
            "LinkedIn access token (sub, name, given_name, family_name, "
            "picture, locale, and optional email/email_verified)."
        ),
    ),
}


LINKEDIN_SPEC = FinalVendorSpec(
    key=LINKEDIN_CONNECTOR_KEY,
    display_name="LinkedIn",
    description=(
        "Read-only LinkedIn OIDC userinfo using a user-supplied access token. "
        "Partner-gated profile, organization, and post APIs are not exposed."
    ),
    category="marketing",
    base_url="https://api.linkedin.com/v2",
    credential_fields=("access_token",),
    secret_fields=("access_token",),
    operations=LINKEDIN_OPERATIONS,
    auth="bearer_access_token",
    credential_description=(
        "LinkedIn OAuth access token with the openid and profile scopes (add "
        "email for email claims). Token acquisition and refresh happen outside "
        "this connector; no partner-gated scopes are assumed."
    ),
)


# ---------------------------------------------------------------------------
# Philips Hue (read-only local bridge)
# ---------------------------------------------------------------------------

PHILIPS_HUE_OPERATIONS: dict[str, FinalVendorOperation] = {
    "get_bridge_config": FinalVendorOperation(
        key="get_bridge_config",
        display_name="Get Bridge Configuration",
        method="GET",
        path="/config",
        description="Return the local bridge configuration and software version.",
    ),
    "list_lights": FinalVendorOperation(
        key="list_lights",
        display_name="List Lights",
        method="GET",
        path="/lights",
        description="List every light known to the bridge.",
    ),
    "get_light": FinalVendorOperation(
        key="get_light",
        display_name="Get Light",
        method="GET",
        path="/lights/{light_id}",
        requires=("light_id",),
        description="Return one light by its bridge-assigned id.",
    ),
    "list_groups": FinalVendorOperation(
        key="list_groups",
        display_name="List Groups",
        method="GET",
        path="/groups",
        description="List every group known to the bridge.",
    ),
    "get_group": FinalVendorOperation(
        key="get_group",
        display_name="Get Group",
        method="GET",
        path="/groups/{group_id}",
        requires=("group_id",),
        description="Return one group by its bridge-assigned id.",
    ),
    "list_scenes": FinalVendorOperation(
        key="list_scenes",
        display_name="List Scenes",
        method="GET",
        path="/scenes",
        description="List every scene known to the bridge.",
    ),
    "list_schedules": FinalVendorOperation(
        key="list_schedules",
        display_name="List Schedules",
        method="GET",
        path="/schedules",
        description="List every schedule known to the bridge.",
    ),
    "list_sensors": FinalVendorOperation(
        key="list_sensors",
        display_name="List Sensors",
        method="GET",
        path="/sensors",
        description="List every sensor known to the bridge.",
    ),
    "get_sensor": FinalVendorOperation(
        key="get_sensor",
        display_name="Get Sensor",
        method="GET",
        path="/sensors/{sensor_id}",
        requires=("sensor_id",),
        description="Return one sensor by its bridge-assigned id.",
    ),
    "list_rules": FinalVendorOperation(
        key="list_rules",
        display_name="List Rules",
        method="GET",
        path="/rules",
        description="List every rule known to the bridge.",
    ),
    "list_resourcelinks": FinalVendorOperation(
        key="list_resourcelinks",
        display_name="List Resource Links",
        method="GET",
        path="/resourcelinks",
        description="List every resource link known to the bridge.",
    ),
}


PHILIPS_HUE_SPEC = FinalVendorSpec(
    key=PHILIPS_HUE_CONNECTOR_KEY,
    display_name="Philips Hue",
    description=(
        "Read-only Philips Hue local bridge resources. Supply the bridge's "
        "LAN IPv4 address and an application key created by pressing the "
        "bridge link button and posting to its local API."
    ),
    category="api",
    base_url=PHILIPS_HUE_BASE_TEMPLATE,
    credential_fields=("bridge_ip", "application_key"),
    secret_fields=("application_key",),
    operations=PHILIPS_HUE_OPERATIONS,
    auth="local_api_key",
    credential_description=(
        "The bridge IPv4 address and a local API application key. The bridge "
        "must be reachable on the LAN over HTTP port 80; this connector does "
        "not use the retired Hue cloud OAuth route."
    ),
)


FINAL_VENDOR_SPECS: dict[str, FinalVendorSpec] = {
    spec.key: spec for spec in (TWIST_SPEC, PHILIPS_HUE_SPEC, LINKEDIN_SPEC)
}

# Alias matching the table name used by earlier catalog-conversion batches.
VENDOR_SPECS = FINAL_VENDOR_SPECS

FINAL_IMPLEMENTED_KEYS = frozenset(FINAL_VENDOR_SPECS)


# ---------------------------------------------------------------------------
# Explicitly unsupported keys
# ---------------------------------------------------------------------------

FINAL_UNSUPPORTED_KEYS: dict[str, str] = {
    "form": (
        "n8n's Form node is a UI-only, mid-execution workflow surface: it "
        "renders a hosted form page and pauses the running execution until the "
        "page is submitted, or renders a Form Ending completion page/redirect. "
        "FlowSmith already has form_trigger for starting a workflow from a form "
        "submission and respond_to_webhook for writing an HTTP response, but "
        "neither can pause a running execution and resume it with a rendered "
        "intermediate form. A fixed-host REST connector cannot provide that "
        "render/wait/resume surface, so form stays unsupported rather than "
        "pretending the existing trigger and response nodes cover it."
    ),
    "flow": (
        "The upstream Flow task/project service has shut down; its API no "
        "longer responds and n8n marks both Flow and Flow Trigger as unable to "
        "connect. There is no live fixed host or documented API contract left "
        "to call, so a native connector would only produce fake failures. The "
        "key is retired and intentionally unsupported."
    ),
    "execute_command": (
        "n8n's Execute Command node runs arbitrary OS commands through "
        "child_process on the worker. Reproducing it natively would create a "
        "remote-code-execution surface that bypasses connector SSRF and "
        "credential boundaries, and it has no fixed vendor host or REST "
        "contract. Arbitrary shell execution is intentionally unsupported for "
        "security."
    ),
}

FINAL_VENDOR_CATALOG_KEYS = frozenset(FINAL_VENDOR_SPECS) | frozenset(
    FINAL_UNSUPPORTED_KEYS
)


# ---------------------------------------------------------------------------
# Shared request plumbing
# ---------------------------------------------------------------------------


class FinalVendorParams(BaseModel):
    """Payload accepted by the read-only final vendor connectors."""

    operation: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    body: dict[str, Any] | None = None
    timeout_seconds: float = Field(default=30.0, ge=1.0, le=300.0)


def _is_blank(value: Any) -> bool:
    return value is None or not str(value).strip()


def _credentials(context: dict[str, Any] | None, key: str) -> dict[str, Any]:
    if not isinstance(context, dict):
        return {}
    credentials = context.get("credentials")
    if not isinstance(credentials, dict):
        return {}
    stored = credentials.get(key)
    return stored if isinstance(stored, dict) else {}


def _reject_endpoint_url(payload: dict[str, Any], display_name: str) -> None:
    """Reject a caller-supplied endpoint before any request is built."""

    containers: list[Any] = [payload]
    for name in ("params", "query", "body"):
        value = payload.get(name)
        if isinstance(value, dict):
            containers.append(value)
    if any(
        isinstance(item, dict) and "endpoint_url" in item for item in containers
    ):
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            (
                f"{display_name} uses fixed vendor endpoints; endpoint_url "
                "is not supported."
            ),
            retryable=False,
        )


def _retry_after(response: Any) -> float | None:
    try:
        raw = response.headers.get("Retry-After")
    except (AttributeError, TypeError):
        return None
    if not raw:
        return None
    try:
        parsed = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(parsed) or parsed < 0:
        return None
    return parsed


def _status_error(status_code: int) -> tuple[ConnectorErrorCode, bool]:
    if 300 <= status_code < 400:
        return ConnectorErrorCode.PROVIDER_ERROR, False
    if status_code == 401:
        return ConnectorErrorCode.AUTH_FAILED, False
    if status_code == 403:
        return ConnectorErrorCode.FORBIDDEN, False
    if status_code == 404:
        return ConnectorErrorCode.NOT_FOUND, False
    if status_code == 429:
        return ConnectorErrorCode.RATE_LIMITED, True
    if status_code >= 500:
        return ConnectorErrorCode.UNAVAILABLE, True
    return ConnectorErrorCode.BAD_REQUEST, False


def _render_path(op: FinalVendorOperation, params: dict[str, Any], display_name: str) -> str:
    missing = [name for name in op.requires if _is_blank(params.get(name))]
    if missing:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            (
                f"{display_name} operation '{op.key}' requires: "
                f"{', '.join(sorted(set(missing)))}."
            ),
            retryable=False,
        )
    rendered = op.path
    for name in _PATH_FIELD_RE.findall(op.path):
        value = str(params.get(name)).strip()
        if (
            value in {".", ".."}
            or any(char in value for char in "/\\?#")
            or any(ord(char) < 32 for char in value)
        ):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                (
                    f"{display_name} has an invalid value for path parameter "
                    f"'{name}'."
                ),
                retryable=False,
            )
        rendered = rendered.replace("{" + name + "}", quote(value, safe=""))
    return rendered


def _query_value(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, (list, tuple, set)):
        items = list(value)
        if not items:
            return None
        # Twist documents list filters as JSON-encoded arrays, not repeated
        # query parameters. Keep the exact representation the API expects.
        return json.dumps(items, separators=(",", ":"))
    return None


def _build_query(
    op: FinalVendorOperation, params: dict[str, Any]
) -> dict[str, Any]:
    declared = tuple(dict.fromkeys((*op.requires, *op.query_params)))
    query: dict[str, Any] = {}
    for name in declared:
        if name not in params:
            continue
        value = _query_value(params[name])
        if value is not None:
            query[name] = value
    return query


class BearerReadConnector(ConnectorSDK):
    """Read-only fixed-host connector using a user-supplied bearer token."""

    implementation_kind = "native"

    def __init__(self, spec: FinalVendorSpec) -> None:
        self.spec = spec
        super().__init__(spec.key, spec.display_name, spec.description)
        self.version = "1.0.0"
        self.category = spec.category

    @property
    def node_types(self) -> list[str]:
        return [self.spec.key]

    async def connect(self, config: dict[str, Any]) -> bool:
        configured = all(
            not _is_blank(config.get(name)) for name in self.spec.credential_fields
        )
        self.status = "connected" if configured else "initialized"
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
        raw_payload = payload or {}
        if not isinstance(raw_payload, dict):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Invalid {self.display_name} payload: expected an object.",
                retryable=False,
            )
        _reject_endpoint_url(raw_payload, self.display_name)

        try:
            params = FinalVendorParams.model_validate(raw_payload)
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

        creds = _credentials(context, self.spec.key)
        token = str(creds.get("access_token") or "").strip()
        if not token:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                (
                    f"{self.display_name} requires an OAuth access token in "
                    "the access_token credential field."
                ),
                retryable=False,
            )
        if "\r" in token or "\n" in token:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                f"{self.display_name} access token contains invalid characters.",
                retryable=False,
            )

        path = _render_path(op, params.params, self.display_name)
        query = _build_query(op, params.params)
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
        }

        try:
            from app.security.safe_http_client import get_safe_http_client

            client = get_safe_http_client()
            response = await client.request(
                op.method,
                f"{self.spec.base_url.rstrip('/')}{path}",
                headers=headers,
                params=query or None,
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

        if response.status_code >= 300:
            code, retryable = _status_error(response.status_code)
            raise make_connector_error(
                code,
                (
                    f"{self.display_name} returned HTTP "
                    f"{response.status_code}: {response.text[:300]}"
                ),
                retryable=retryable,
                retry_after=_retry_after(response),
            )

        try:
            data = response.json()
        except (ValueError, json.JSONDecodeError):
            data = {"text": response.text}

        return {
            "success": True,
            "connector": self.spec.key,
            "operation": op.key,
            "status_code": response.status_code,
            "data": data,
        }


class TwistConnector(BearerReadConnector):
    """Read-only Twist connector with a static OAuth access token."""

    def __init__(self, spec: FinalVendorSpec = TWIST_SPEC) -> None:
        super().__init__(spec)


class LinkedInConnector(BearerReadConnector):
    """Read-only LinkedIn OIDC userinfo connector."""

    def __init__(self, spec: FinalVendorSpec = LINKEDIN_SPEC) -> None:
        super().__init__(spec)


def _validate_bridge_ip(value: Any) -> str:
    raw = str(value or "").strip()
    try:
        address = ipaddress.ip_address(raw)
    except ValueError as exc:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "Philips Hue bridge_ip must be an explicit IPv4 address.",
            retryable=False,
        ) from exc
    if not isinstance(address, ipaddress.IPv4Address):
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "Philips Hue bridge_ip must be an IPv4 address.",
            retryable=False,
        )
    if (
        not address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_unspecified
    ):
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            (
                "Philips Hue bridge_ip must be a private LAN address, not a "
                "public, loopback, link-local, multicast, or unspecified "
                "address."
            ),
            retryable=False,
        )
    return str(address)


def _hue_error_entries(data: Any) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            entries.append(error)
    elif isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                continue
            error = item.get("error")
            if isinstance(error, dict):
                entries.append(error)
    return entries


def _raise_hue_error(
    entries: list[dict[str, Any]], operation: str
) -> None:
    first = entries[0]
    raw_type = first.get("type")
    try:
        error_type = int(raw_type) if raw_type is not None else 0
    except (TypeError, ValueError, OverflowError):
        error_type = 0
    if error_type == 1:
        code = ConnectorErrorCode.AUTH_FAILED
        retryable = False
    elif error_type == 3:
        code = ConnectorErrorCode.NOT_FOUND
        retryable = False
    elif error_type == 901:
        code = ConnectorErrorCode.UNAVAILABLE
        retryable = True
    else:
        code = ConnectorErrorCode.BAD_REQUEST
        retryable = False
    description = str(first.get("description") or "unknown Hue error")[:200]
    address = str(first.get("address") or "")[:200]
    location = f" at {address}" if address else ""
    raise make_connector_error(
        code,
        (
            f"Philips Hue operation '{operation}' failed with error type "
            f"{error_type}{location}: {description}"
        ),
        retryable=retryable,
    )


class PhilipsHueConnector(ConnectorSDK):
    """Read-only Philips Hue local bridge connector."""

    implementation_kind = "native"

    def __init__(self, spec: FinalVendorSpec = PHILIPS_HUE_SPEC) -> None:
        self.spec = spec
        super().__init__(spec.key, spec.display_name, spec.description)
        self.version = "1.0.0"
        self.category = spec.category
        self._clients: dict[str, Any] = {}

    @property
    def node_types(self) -> list[str]:
        return [self.spec.key]

    async def connect(self, config: dict[str, Any]) -> bool:
        configured = all(
            not _is_blank(config.get(name)) for name in self.spec.credential_fields
        )
        self.status = "connected" if configured else "initialized"
        return self.status == "connected"

    async def disconnect(self) -> None:
        for client in self._clients.values():
            try:
                await client.close()
            except Exception:
                pass
        self._clients.clear()
        self.status = "disconnected"
        self._metadata.clear()

    def _client_for(self, bridge_ip: str) -> Any:
        """Return a client that allowlists exactly one bridge host and port."""

        client = self._clients.get(bridge_ip)
        if client is None:
            from app.security.safe_http_client import SafeHTTPClient

            client = SafeHTTPClient(
                allowed_hosts=frozenset({bridge_ip}),
                allowed_ports=frozenset({PHILIPS_HUE_HTTP_PORT}),
                max_redirects=0,
            )
            self._clients[bridge_ip] = client
        return client

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raw_payload = payload or {}
        if not isinstance(raw_payload, dict):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Invalid {self.display_name} payload: expected an object.",
                retryable=False,
            )
        _reject_endpoint_url(raw_payload, self.display_name)

        try:
            params = FinalVendorParams.model_validate(raw_payload)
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

        creds = _credentials(context, self.spec.key)
        bridge_ip = _validate_bridge_ip(creds.get("bridge_ip"))
        application_key = str(creds.get("application_key") or "").strip()
        if not _HUE_APPLICATION_KEY_RE.fullmatch(application_key):
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                (
                    "Philips Hue requires an application_key containing only "
                    "letters, digits, underscores, or hyphens."
                ),
                retryable=False,
            )

        path = _render_path(op, params.params, self.display_name)
        base = (
            f"http://{bridge_ip}/api/"
            f"{quote(application_key, safe='')}"
        )
        client = self._client_for(bridge_ip)

        try:
            response = await client.request(
                op.method,
                f"{base}{path}",
                headers={"Accept": "application/json"},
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

        if response.status_code >= 300:
            code, retryable = _status_error(response.status_code)
            raise make_connector_error(
                code,
                (
                    f"{self.display_name} returned HTTP "
                    f"{response.status_code}: {response.text[:300]}"
                ),
                retryable=retryable,
                retry_after=_retry_after(response),
            )

        try:
            data: Any = response.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise make_connector_error(
                ConnectorErrorCode.PROVIDER_ERROR,
                (
                    f"{self.display_name} operation '{op.key}' returned a "
                    "non-JSON response; the local bridge API contract was not "
                    "satisfied."
                ),
                retryable=False,
            ) from exc

        error_entries = _hue_error_entries(data)
        if error_entries:
            _raise_hue_error(error_entries, op.key)

        return {
            "success": True,
            "connector": self.spec.key,
            "operation": op.key,
            "status_code": response.status_code,
            "data": data,
        }


# ---------------------------------------------------------------------------
# Definitions
# ---------------------------------------------------------------------------


def _operation_schema(op: FinalVendorOperation) -> dict[str, Any]:
    declared = list(dict.fromkeys((*op.requires, *op.query_params)))
    properties = {name: {"type": "string"} for name in declared}
    return {
        "type": "object",
        "properties": {
            "operation": {"type": "string"},
            "params": {
                "type": "object",
                "properties": properties,
                "required": list(op.requires),
                "additionalProperties": False,
            },
            "body": {
                "type": "object",
                "description": "Read-only operations do not use a request body.",
            },
            "timeout_seconds": {
                "type": "number",
                "minimum": 1,
                "maximum": 300,
                "default": 30,
            },
        },
        "required": list(op.requires),
        "description": op.description,
    }


def _build_definition(spec: FinalVendorSpec) -> ConnectorDefinitionV1:
    operations = {
        key: ConnectorOperationV1(
            connector_key=spec.key,
            connector_version="1.0.0",
            operation_key=key,
            operation_version="1.0.0",
            display_name=op.display_name,
            description=op.description or f"{op.display_name} for {spec.display_name}.",
            input_schema=_operation_schema(op),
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
            "type": "string",
            "title": field.replace("_", " ").title(),
        }
        if field in spec.secret_fields:
            prop["format"] = "password"
        credential_properties[field] = prop

    metadata: dict[str, Any] = {
        "implementation": "native",
        "batch": "catalog_conversion_37",
        "protocol": "rest",
        "auth": spec.auth,
        "read_only": True,
    }
    if spec.key == PHILIPS_HUE_CONNECTOR_KEY:
        metadata.update(
            {
                "transport": "http",
                "local_bridge": True,
                "ssrf_scope": "exact_bridge_ip",
                "bridge_port": PHILIPS_HUE_HTTP_PORT,
            }
        )
    else:
        metadata["base_url"] = spec.base_url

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
                    spec.credential_description
                    or f"Credentials for {spec.display_name}."
                ),
                secret_fields=list(spec.secret_fields),
                validation_schema={
                    "type": "object",
                    "properties": credential_properties,
                    "required": list(spec.credential_fields),
                },
                encryption_required=True,
            )
        },
        metadata=metadata,
    )


def build_final_vendor_connectors() -> list[
    tuple[ConnectorSDK, ConnectorDefinitionV1]
]:
    """Build the native final-vendor connector/definition pairs.

    ``form``, ``flow``, and ``execute_command`` are intentionally absent; see
    :data:`FINAL_UNSUPPORTED_KEYS` for their concrete reasons.
    """

    return [
        (TwistConnector(TWIST_SPEC), _build_definition(TWIST_SPEC)),
        (
            PhilipsHueConnector(PHILIPS_HUE_SPEC),
            _build_definition(PHILIPS_HUE_SPEC),
        ),
        (LinkedInConnector(LINKEDIN_SPEC), _build_definition(LINKEDIN_SPEC)),
    ]


__all__ = [
    "BearerReadConnector",
    "FINAL_IMPLEMENTED_KEYS",
    "FINAL_UNSUPPORTED_KEYS",
    "FINAL_VENDOR_CATALOG_KEYS",
    "FINAL_VENDOR_SPECS",
    "FinalVendorOperation",
    "FinalVendorParams",
    "FinalVendorSpec",
    "LINKEDIN_CONNECTOR_KEY",
    "LINKEDIN_OPERATIONS",
    "LINKEDIN_SPEC",
    "LINKEDIN_USERINFO_URL",
    "LinkedInConnector",
    "PHILIPS_HUE_BASE_TEMPLATE",
    "PHILIPS_HUE_CONNECTOR_KEY",
    "PHILIPS_HUE_HTTP_PORT",
    "PHILIPS_HUE_OPERATIONS",
    "PHILIPS_HUE_SPEC",
    "PhilipsHueConnector",
    "TWIST_API_BASE",
    "TWIST_CONNECTOR_KEY",
    "TWIST_OPERATIONS",
    "TWIST_SPEC",
    "TwistConnector",
    "VENDOR_SPECS",
    "build_final_vendor_connectors",
]
