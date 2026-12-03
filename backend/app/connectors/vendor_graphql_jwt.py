"""GraphQL and JWT helpers for native catalog conversion batch 28.

Monday.com speaks GraphQL only: every operation is an explicit document POSTed
to the fixed ``https://api.monday.com/v2`` endpoint. Ghost's Admin API signs a
short-lived HS256 JWT from the ``id:secret`` admin key on every request and
targets the site's own ``/ghost/api/admin`` path.

Both connectors live here so ``vendor_rest_batch28`` stays a declarative REST
spec table. Neither accepts an arbitrary endpoint URL.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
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
    ConnectorError,
    ConnectorErrorCode,
    ConnectorSDK,
    make_connector_error,
)


MONDAY_API_URL = "https://api.monday.com/v2"

_GHOST_HOST_RE = re.compile(
    r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,251}[A-Za-z0-9])?(?::[0-9]{1,5})?"
)


@dataclass(frozen=True)
class GraphQLOperation:
    key: str
    display_name: str
    query: str
    requires: tuple[str, ...] = ()
    # (GraphQL variable name, payload field name)
    variable_map: tuple[tuple[str, str], ...] = ()
    integer_variables: tuple[str, ...] = ()
    retryable: bool = True
    idempotency: str = "idempotent"
    description: str = ""


MONDAY_OPERATIONS: dict[str, GraphQLOperation] = {
    "list_boards": GraphQLOperation(
        key="list_boards",
        display_name="List Boards",
        query="query($limit: Int) { boards(limit: $limit) { id name } }",
        variable_map=(("limit", "limit"),),
        integer_variables=("limit",),
        description="List Monday.com boards, optionally limited by params.limit.",
    ),
    "get_board": GraphQLOperation(
        key="get_board",
        display_name="Get Board",
        query=(
            "query($id: ID!) { boards(ids: [$id]) "
            "{ id name description groups { id title } } }"
        ),
        requires=("board_id",),
        variable_map=(("id", "board_id"),),
        description="Fetch one Monday.com board with its groups.",
    ),
    "list_items": GraphQLOperation(
        key="list_items",
        display_name="List Items",
        query=(
            "query($board: ID!, $limit: Int) { boards(ids: [$board]) "
            "{ items_page(limit: $limit) { cursor items { id name } } } }"
        ),
        requires=("board_id",),
        variable_map=(("board", "board_id"), ("limit", "limit")),
        integer_variables=("limit",),
        description="List items on a board using the items_page connection.",
    ),
    "create_item": GraphQLOperation(
        key="create_item",
        display_name="Create Item",
        query=(
            "mutation($board: ID!, $group: String, $name: String!) "
            "{ create_item(board_id: $board, group_id: $group, item_name: $name) "
            "{ id name } }"
        ),
        requires=("board_id", "item_name"),
        variable_map=(("board", "board_id"), ("group", "group_id"), ("name", "item_name")),
        retryable=False,
        idempotency="non_idempotent",
        description="Create an item on a board, optionally in a group.",
    ),
}


class MondayGraphQLParams(BaseModel):
    operation: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    body: dict[str, Any] | None = None
    timeout_seconds: float = Field(default=30.0, ge=1.0, le=300.0)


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
    if parsed is None or not math.isfinite(parsed) or parsed < 0:
        return None
    return parsed


def _raise_http_error(response: Any, display_name: str, what: str) -> None:
    status = int(getattr(response, "status_code", 0) or 0)
    if status < 400:
        return
    code = (
        ConnectorErrorCode.AUTH_FAILED
        if status in (401, 403)
        else ConnectorErrorCode.NOT_FOUND
        if status == 404
        else ConnectorErrorCode.RATE_LIMITED
        if status == 429
        else ConnectorErrorCode.UNAVAILABLE
        if status >= 500
        else ConnectorErrorCode.BAD_REQUEST
    )
    body = str(getattr(response, "text", "") or "")[:200]
    raise make_connector_error(
        code,
        f"{display_name} returned HTTP {status} during {what}: {body}",
        retryable=status in (429, 500, 502, 503, 504),
        retry_after=_retry_after(response),
    )


def _json_body(response: Any, display_name: str, what: str) -> dict[str, Any]:
    try:
        payload = response.json()
    except Exception as exc:
        raise make_connector_error(
            ConnectorErrorCode.PROVIDER_ERROR,
            f"{display_name} returned invalid JSON during {what}.",
            retryable=True,
        ) from exc
    if not isinstance(payload, dict):
        raise make_connector_error(
            ConnectorErrorCode.PROVIDER_ERROR,
            f"{display_name} returned an unexpected payload during {what}.",
            retryable=True,
        )
    return payload


def _graphql_variables(
    operation: GraphQLOperation,
    values: dict[str, Any],
    display_name: str,
) -> dict[str, Any]:
    variables: dict[str, Any] = {}
    for variable_name, field_name in operation.variable_map:
        value = values.get(field_name)
        if field_name in operation.integer_variables:
            try:
                number = int(value if value not in (None, "") else 25)
            except (TypeError, ValueError) as exc:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"{display_name} '{field_name}' must be an integer.",
                    retryable=False,
                ) from exc
            variables[variable_name] = max(1, min(number, 100))
        elif value in (None, "") and field_name not in operation.requires:
            variables[variable_name] = None
        else:
            variables[variable_name] = value
    return variables


class MondayGraphQLConnector(ConnectorSDK):
    """Native Monday.com connector with explicit GraphQL documents."""

    connector_id = "monday_com"
    display_name = "Monday.com"
    description = "Monday.com boards and items through the GraphQL v2 API."
    category = "productivity"
    version = "1.0.0"
    implementation_kind = "native"

    def __init__(self, operations: dict[str, GraphQLOperation] | None = None) -> None:
        self.operations = operations or MONDAY_OPERATIONS
        super().__init__(self.connector_id, self.display_name, self.description)

    @property
    def node_types(self) -> list[str]:
        return [self.connector_id]

    async def connect(self, config: dict[str, Any]) -> bool:
        token = str(config.get("api_token") or "").strip()
        self.status = "connected" if token else "initialized"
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
            params = MondayGraphQLParams.model_validate(payload or {})
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Invalid Monday.com payload: {exc}",
                retryable=False,
            ) from exc

        op_key = (operation or params.operation or "").lower()
        op = self.operations.get(op_key)
        if op is None:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Monday.com operation '{op_key}' is not supported.",
                retryable=False,
            )

        creds: dict[str, Any] = {}
        if context and context.get("credentials"):
            creds = context["credentials"].get(self.connector_id) or {}
        token = str(creds.get("api_token") or "").strip()
        if not token:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                "Monday.com requires an api_token.",
                retryable=False,
            )

        params_payload = {
            key: value
            for key, value in params.params.items()
            if key != "endpoint_url"
        }
        body_payload = {
            key: value
            for key, value in (params.body or {}).items()
            if key != "endpoint_url"
        }
        values = {**creds, **params_payload, **body_payload}
        missing = [name for name in op.requires if values.get(name) in (None, "")]
        if missing:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Monday.com {op.key} requires: {', '.join(sorted(set(missing)))}.",
                retryable=False,
            )

        variables = _graphql_variables(op, values, self.display_name)
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        }
        try:
            from app.security.safe_http_client import get_safe_http_client

            client = get_safe_http_client()
            response = await client.request(
                "POST",
                MONDAY_API_URL,
                headers=headers,
                json={"query": op.query, "variables": variables},
                timeout=params.timeout_seconds,
            )
        except httpx.TimeoutException as exc:
            raise make_connector_error(
                ConnectorErrorCode.TIMEOUT,
                "Monday.com request timed out.",
                retryable=True,
            ) from exc
        except ConnectorError:
            raise
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.PROVIDER_ERROR,
                f"Monday.com request failed: {exc}",
                retryable=True,
            ) from exc

        _raise_http_error(response, self.display_name, op.display_name)
        data = _json_body(response, self.display_name, op.display_name)
        errors = data.get("errors")
        if errors:
            first = errors[0] if isinstance(errors, list) and errors else errors
            message = (
                str(first.get("message", ""))[:200]
                if isinstance(first, dict)
                else str(first)[:200]
            )
            lowered = message.lower()
            code = (
                ConnectorErrorCode.AUTH_FAILED
                if any(word in lowered for word in ("auth", "token", "unauthor"))
                else ConnectorErrorCode.BAD_REQUEST
            )
            raise make_connector_error(
                code,
                f"Monday.com rejected {op.display_name}: {message}",
                retryable=False,
            )
        if "data" not in data:
            raise make_connector_error(
                ConnectorErrorCode.PROVIDER_ERROR,
                f"Monday.com returned no data during {op.display_name}.",
                retryable=True,
            )
        return {
            "success": True,
            "connector": self.connector_id,
            "operation": op.key,
            "status_code": response.status_code,
            "data": data.get("data"),
        }


@dataclass(frozen=True)
class GhostOperation:
    key: str
    display_name: str
    method: str
    path: str
    requires: tuple[str, ...] = ()
    retryable: bool = True
    idempotency: str = "idempotent"
    description: str = ""


GHOST_OPERATIONS: dict[str, GhostOperation] = {
    "get_site": GhostOperation(
        "get_site", "Get Site", "GET", "/site/",
        description="Read the Ghost site resource.",
    ),
    "list_posts": GhostOperation(
        "list_posts", "List Posts", "GET", "/posts/",
        description="List posts; pass limit, page, filter, fields, or include as params.",
    ),
    "get_post": GhostOperation(
        "get_post", "Get Post", "GET", "/posts/{post_id}/", ("post_id",),
        description="Fetch one post by ID or slug.",
    ),
    "create_post": GhostOperation(
        "create_post", "Create Post", "POST", "/posts/", ("title",),
        retryable=False,
        idempotency="non_idempotent",
        description="Create a draft post; pass html, status, slug, or tags as params.",
    ),
}


class GhostAdminParams(BaseModel):
    operation: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    body: dict[str, Any] | None = None
    timeout_seconds: float = Field(default=30.0, ge=1.0, le=300.0)


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _ghost_now() -> int:
    return int(time.time())


def _split_ghost_key(admin_api_key: str) -> tuple[str, bytes]:
    raw = str(admin_api_key or "").strip()
    key_id, separator, secret_hex = raw.partition(":")
    if not separator or not key_id or not secret_hex:
        raise make_connector_error(
            ConnectorErrorCode.AUTH_FAILED,
            "Ghost Admin API key must be in 'id:secret' format.",
            retryable=False,
        )
    if len(secret_hex) % 2 or not re.fullmatch(r"[0-9a-fA-F]+", secret_hex):
        raise make_connector_error(
            ConnectorErrorCode.AUTH_FAILED,
            "Ghost Admin API secret must be a hex string.",
            retryable=False,
        )
    return key_id, bytes.fromhex(secret_hex)


def build_ghost_jwt(admin_api_key: str, now: int | None = None) -> str:
    """Build the HS256 Admin API token Ghost expects (5 minute lifetime)."""
    key_id, secret = _split_ghost_key(admin_api_key)
    issued_at = int(now if now is not None else _ghost_now())
    header = {"alg": "HS256", "typ": "JWT", "kid": key_id}
    payload = {"iat": issued_at, "exp": issued_at + 300, "aud": "/admin/"}
    signing_input = (
        f"{_b64url(json.dumps(header, separators=(',', ':')).encode())}."
        f"{_b64url(json.dumps(payload, separators=(',', ':')).encode())}"
    )
    signature = hmac.new(secret, signing_input.encode("ascii"), hashlib.sha256).digest()
    return f"{signing_input}.{_b64url(signature)}"


def _ghost_base_url(site: str) -> str:
    host = str(site or "").strip()
    if not host or "://" in host or "/" in host or not _GHOST_HOST_RE.fullmatch(host):
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "Ghost requires a valid 'site' host such as ghost.example.com.",
            retryable=False,
        )
    return f"https://{host}/ghost/api/admin"


def _ghost_post_body(values: dict[str, Any]) -> dict[str, Any]:
    post = dict(values.get("__body__") or {})
    for field in (
        "title",
        "html",
        "status",
        "slug",
        "excerpt",
        "featured",
        "tags",
        "custom_excerpt",
    ):
        if values.get(field) not in (None, ""):
            post[field] = values[field]
    if not post.get("status"):
        post["status"] = "draft"
    return {"posts": [post]}


class GhostAdminConnector(ConnectorSDK):
    """Native Ghost Admin API connector with per-request JWT signing."""

    connector_id = "ghost"
    display_name = "Ghost"
    description = "Ghost Admin API posts and site metadata (JWT HS256 authentication)."
    category = "marketing"
    version = "1.0.0"
    implementation_kind = "native"

    def __init__(self, operations: dict[str, GhostOperation] | None = None) -> None:
        self.operations = operations or GHOST_OPERATIONS
        super().__init__(self.connector_id, self.display_name, self.description)

    @property
    def node_types(self) -> list[str]:
        return [self.connector_id]

    async def connect(self, config: dict[str, Any]) -> bool:
        admin_key = str(config.get("admin_api_key") or "").strip()
        site = str(config.get("site") or "").strip()
        if not admin_key or not site:
            self.status = "initialized"
            return False
        try:
            _split_ghost_key(admin_key)
            _ghost_base_url(site)
        except ConnectorError:
            self.status = "initialized"
            return False
        self.status = "connected"
        return True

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
            params = GhostAdminParams.model_validate(payload or {})
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Invalid Ghost payload: {exc}",
                retryable=False,
            ) from exc

        op_key = (operation or params.operation or "").lower()
        op = self.operations.get(op_key)
        if op is None:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Ghost operation '{op_key}' is not supported.",
                retryable=False,
            )

        creds: dict[str, Any] = {}
        if context and context.get("credentials"):
            creds = context["credentials"].get(self.connector_id) or {}
        admin_key = str(creds.get("admin_api_key") or "").strip()
        site = str(creds.get("site") or "").strip()
        if not admin_key:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                "Ghost requires an admin_api_key.",
                retryable=False,
            )
        if not site:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Ghost requires a site host.",
                retryable=False,
            )

        base = _ghost_base_url(site)
        token = build_ghost_jwt(admin_key)

        param_values = {
            key: value
            for key, value in params.params.items()
            if key != "endpoint_url"
        }
        body_values = {
            key: value
            for key, value in (params.body or {}).items()
            if key != "endpoint_url"
        }
        values = {**param_values, **body_values}
        missing = [name for name in op.requires if values.get(name) in (None, "")]
        if missing:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Ghost {op.key} requires: {', '.join(sorted(set(missing)))}.",
                retryable=False,
            )

        path = op.path
        for field_name in re.findall(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", path):
            value = str(values.get(field_name) or "").strip()
            if not value:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"Ghost {op.key} requires: {field_name}.",
                    retryable=False,
                )
            path = path.replace("{" + field_name + "}", quote(value, safe=""))

        headers = {
            "Accept": "application/json",
            "Authorization": f"Ghost {token}",
        }
        query: dict[str, Any] | None = None
        request_body: dict[str, Any] | None = None
        if op.method == "GET":
            query = {
                key: value
                for key, value in param_values.items()
                if key not in op.requires
            }
            query = query or None
        else:
            headers["Content-Type"] = "application/json"
            request_body = _ghost_post_body(
                {**values, "__body__": body_values}
            )

        try:
            from app.security.safe_http_client import get_safe_http_client

            client = get_safe_http_client()
            response = await client.request(
                op.method,
                f"{base}{path}",
                headers=headers,
                params=query,
                json=request_body,
                timeout=params.timeout_seconds,
            )
        except httpx.TimeoutException as exc:
            raise make_connector_error(
                ConnectorErrorCode.TIMEOUT,
                "Ghost request timed out.",
                retryable=True,
            ) from exc
        except ConnectorError:
            raise
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.PROVIDER_ERROR,
                f"Ghost request failed: {exc}",
                retryable=True,
            ) from exc

        _raise_http_error(response, self.display_name, op.display_name)
        try:
            data = response.json()
        except Exception:
            data = {"text": getattr(response, "text", "")}
        return {
            "success": True,
            "connector": self.connector_id,
            "operation": op.key,
            "status_code": response.status_code,
            "data": data,
        }
