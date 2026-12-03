"""Native read-only X (Twitter) connector for the X API v2.

The connector uses an app-only bearer token against the fixed API host
``https://api.x.com/2``. Operation paths and query parameters are declared
here; callers cannot supply an arbitrary ``endpoint_url`` and no request body
is ever sent. Posting, direct messages, likes, and other user-context writes
are intentionally not implemented because they require OAuth 2.0 user tokens
with write scopes, which an app-only bearer token does not grant.
"""

from __future__ import annotations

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


TWITTER_API_BASE = "https://api.x.com/2"
TWITTER_CONNECTOR_KEY = "twitter"
TWITTER_DISPLAY_NAME = "X (Twitter)"
TWITTER_BEARER_FIELD = "bearer_token"

_PATH_FIELD_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")

_FIELD_PARAMS = (
    "expansions",
    "tweet.fields",
    "user.fields",
    "media.fields",
    "place.fields",
    "poll.fields",
)


@dataclass(frozen=True)
class TwitterOperation:
    """One explicit read-only X API v2 operation."""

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
class TwitterConnectorSpec:
    """Fixed host, credentials, and operation map for the X connector."""

    key: str
    display_name: str
    description: str
    category: str
    base_url: str
    operations: dict[str, TwitterOperation]
    credential_fields: tuple[str, ...] = (TWITTER_BEARER_FIELD,)
    secret_fields: tuple[str, ...] = (TWITTER_BEARER_FIELD,)


TWITTER_OPERATIONS: dict[str, TwitterOperation] = {
    "search_recent": TwitterOperation(
        key="search_recent",
        display_name="Search Recent Tweets",
        method="GET",
        path="/tweets/search/recent",
        requires=("query",),
        query_params=(
            "query",
            "max_results",
            "next_token",
            "since_id",
            "until_id",
            "start_time",
            "end_time",
            "sort_order",
            *_FIELD_PARAMS,
        ),
        description=(
            "Search Tweets from the last seven days. params.query is required; "
            "max_results, cursors, time bounds, sort_order, expansions, and "
            "field selectors are optional."
        ),
    ),
    "get_tweet": TwitterOperation(
        key="get_tweet",
        display_name="Get Tweet",
        method="GET",
        path="/tweets/{id}",
        requires=("id",),
        query_params=_FIELD_PARAMS,
        description=(
            "Fetch one Tweet by ID. Pass expansions and field selectors as "
            "optional params."
        ),
    ),
    "get_user_by_username": TwitterOperation(
        key="get_user_by_username",
        display_name="Get User by Username",
        method="GET",
        path="/users/by/username/{username}",
        requires=("username",),
        query_params=("expansions", "tweet.fields", "user.fields"),
        description=(
            "Look up an X user by username (without the leading @). Pass "
            "expansions or field selectors as optional params."
        ),
    ),
    "list_user_tweets": TwitterOperation(
        key="list_user_tweets",
        display_name="List User Tweets",
        method="GET",
        path="/users/{id}/tweets",
        requires=("id",),
        query_params=(
            "max_results",
            "pagination_token",
            "since_id",
            "until_id",
            "start_time",
            "end_time",
            "exclude",
            *_FIELD_PARAMS,
        ),
        description=(
            "List Tweets authored by a user ID. Pass max_results, "
            "pagination_token, time bounds, exclude, expansions, and field "
            "selectors as optional params."
        ),
    ),
}


TWITTER_SPEC = TwitterConnectorSpec(
    key=TWITTER_CONNECTOR_KEY,
    display_name=TWITTER_DISPLAY_NAME,
    description=(
        "Read-only X API v2 access for recent Tweet search, Tweet lookup, "
        "user lookup by username, and user timelines using an app-only "
        "bearer token."
    ),
    category="social",
    base_url=TWITTER_API_BASE,
    operations=TWITTER_OPERATIONS,
)

TWITTER_SPECS: dict[str, TwitterConnectorSpec] = {TWITTER_SPEC.key: TWITTER_SPEC}


# Operations deliberately absent from the connector. They are recorded with
# concrete reasons instead of being advertised and then failing at runtime.
UNSUPPORTED_TWITTER_WRITE_OPERATIONS: dict[str, str] = {
    "create_tweet": (
        "Posting Tweets requires an OAuth 2.0 user-context access token with "
        "the tweet.write scope; this read-only connector only accepts an "
        "app-only bearer token."
    ),
    "delete_tweet": (
        "Deleting Tweets requires an OAuth 2.0 user-context access token with "
        "the tweet.write scope; app-only bearer tokens cannot delete content."
    ),
    "send_dm": (
        "Direct messages require an OAuth 2.0 user-context access token with "
        "dm.write; an app-only bearer token cannot act as a user."
    ),
    "like_tweet": (
        "Liking Tweets requires an OAuth 2.0 user-context access token with "
        "the like.write scope; this connector is read-only."
    ),
    "retweet": (
        "Retweeting requires an OAuth 2.0 user-context access token with the "
        "tweet.write scope; this connector is read-only."
    ),
    "follow_user": (
        "Following users requires an OAuth 2.0 user-context access token with "
        "the follows.write scope; this connector is read-only."
    ),
}


_PARAM_PROPERTIES: dict[str, dict[str, Any]] = {
    "query": {
        "type": "string",
        "description": "X search query, for example '#flowsmith -is:retweet'.",
    },
    "id": {
        "type": "string",
        "description": "Tweet ID or user ID, depending on the operation.",
    },
    "username": {
        "type": "string",
        "description": "X username without the leading '@'.",
    },
    "max_results": {
        "type": "integer",
        "description": "Maximum number of results returned by the API.",
    },
    "next_token": {
        "type": "string",
        "description": "Pagination token returned by a previous search.",
    },
    "pagination_token": {
        "type": "string",
        "description": "Pagination token returned by a previous timeline call.",
    },
    "since_id": {"type": "string", "description": "Return results newer than this ID."},
    "until_id": {"type": "string", "description": "Return results older than this ID."},
    "start_time": {
        "type": "string",
        "description": "Oldest acceptable UTC timestamp in RFC 3339 form.",
    },
    "end_time": {
        "type": "string",
        "description": "Newest acceptable UTC timestamp in RFC 3339 form.",
    },
    "sort_order": {
        "type": "string",
        "enum": ["recency", "relevancy"],
        "description": "Result ordering for recent search.",
    },
    "exclude": {
        "type": ["string", "array"],
        "items": {"type": "string"},
        "description": "Comma-separated or list values: retweets or replies.",
    },
    "expansions": {
        "type": ["string", "array"],
        "items": {"type": "string"},
        "description": "Comma-separated or list of expansion fields.",
    },
    "tweet.fields": {
        "type": ["string", "array"],
        "items": {"type": "string"},
        "description": "Comma-separated or list of Tweet fields.",
    },
    "user.fields": {
        "type": ["string", "array"],
        "items": {"type": "string"},
        "description": "Comma-separated or list of User fields.",
    },
    "media.fields": {
        "type": ["string", "array"],
        "items": {"type": "string"},
        "description": "Comma-separated or list of media fields.",
    },
    "place.fields": {
        "type": ["string", "array"],
        "items": {"type": "string"},
        "description": "Comma-separated or list of Place fields.",
    },
    "poll.fields": {
        "type": ["string", "array"],
        "items": {"type": "string"},
        "description": "Comma-separated or list of Poll fields.",
    },
}


class TwitterParams(BaseModel):
    """Payload accepted by every read-only X operation."""

    operation: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    body: dict[str, Any] | None = None
    timeout_seconds: float = Field(default=30.0, ge=1.0, le=300.0)


def _is_blank(value: Any) -> bool:
    return value is None or not str(value).strip()


def _reject_endpoint_url(payload: dict[str, Any]) -> None:
    """Reject an arbitrary endpoint before parsing or building a request.

    The connector only ever joins operation paths to the fixed X API host.
    Rejecting the field explicitly is clearer than silently discarding it and
    makes an attempted host override visible to the caller.
    """

    containers: list[Any] = [payload]
    for name in ("params", "query", "body"):
        value = payload.get(name)
        if isinstance(value, dict):
            containers.append(value)
    if any(isinstance(item, dict) and "endpoint_url" in item for item in containers):
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            (
                f"{TWITTER_DISPLAY_NAME} uses fixed X API endpoints; "
                "endpoint_url is not supported."
            ),
            retryable=False,
        )


def _render_path(op: TwitterOperation, params: dict[str, Any]) -> str:
    missing = [name for name in op.requires if _is_blank(params.get(name))]
    if missing:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            (
                f"{TWITTER_DISPLAY_NAME} operation '{op.key}' requires: "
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
                    f"{TWITTER_DISPLAY_NAME} has an invalid value for "
                    f"path parameter '{name}'."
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
        parts = [str(item).strip() for item in value if str(item).strip()]
        return ",".join(parts) if parts else None
    return None


def _build_query(op: TwitterOperation, params: dict[str, Any]) -> dict[str, Any]:
    """Return only the operation's declared query parameters.

    Unknown keys are ignored rather than forwarded, so callers cannot extend
    the API contract with ad-hoc query fields.
    """

    query: dict[str, Any] = {}
    for name in op.query_params:
        if name not in params:
            continue
        value = _query_value(params[name])
        if value is not None:
            query[name] = value
    return query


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


class TwitterConnector(ConnectorSDK):
    """Read-only X API v2 connector using an app-only bearer token."""

    implementation_kind = "native"

    def __init__(self, spec: TwitterConnectorSpec = TWITTER_SPEC) -> None:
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
        _reject_endpoint_url(raw_payload)

        try:
            params = TwitterParams.model_validate(raw_payload)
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
        if isinstance(context, dict):
            credentials = context.get("credentials")
            if isinstance(credentials, dict):
                stored = credentials.get(self.spec.key)
                if isinstance(stored, dict):
                    creds = stored
        token = str(creds.get(TWITTER_BEARER_FIELD) or "").strip()
        if not token:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                f"{self.display_name} requires an app-only bearer token.",
                retryable=False,
            )
        if "\r" in token or "\n" in token:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                f"{self.display_name} bearer token contains invalid characters.",
                retryable=False,
            )

        path = _render_path(op, params.params)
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
                f"{self.spec.base_url}{path}",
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
                    f"{self.display_name} returned HTTP {response.status_code}: "
                    f"{response.text[:300]}"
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


def _operation_schema(op: TwitterOperation) -> dict[str, Any]:
    names = list(dict.fromkeys((*op.requires, *op.query_params)))
    properties = {
        name: dict(_PARAM_PROPERTIES.get(name, {"type": "string"}))
        for name in names
    }
    return {
        "type": "object",
        "properties": {
            "params": {
                "type": "object",
                "properties": properties,
                "required": list(op.requires),
            },
            "body": {
                "type": "object",
                "description": "Read-only operations do not use a request body.",
            },
        },
        "required": list(op.requires),
        "description": op.description,
    }


def build_twitter_definition(
    spec: TwitterConnectorSpec = TWITTER_SPEC,
) -> ConnectorDefinitionV1:
    """Build the registry definition for the native X connector."""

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
    credential_properties = {
        TWITTER_BEARER_FIELD: {
            "type": "string",
            "title": "Bearer Token",
            "format": "password",
            "description": (
                "X API v2 app-only bearer token used for read-only requests."
            ),
        }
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
                display_name="X (Twitter) App-Only Bearer Token",
                description=(
                    "App-only X API v2 bearer token. It grants read access only; "
                    "posting, direct messages, and likes require OAuth 2.0 "
                    "user-context authorization."
                ),
                secret_fields=list(spec.secret_fields),
                validation_schema={
                    "type": "object",
                    "properties": credential_properties,
                    "required": [TWITTER_BEARER_FIELD],
                },
                encryption_required=True,
            )
        },
        metadata={
            "implementation": "native",
            "batch": "catalog_conversion_36",
            "protocol": "rest",
            "auth": "bearer_token",
            "base_url": spec.base_url,
            "read_only": True,
            "unsupported_write_operations": dict(
                UNSUPPORTED_TWITTER_WRITE_OPERATIONS
            ),
        },
    )


def build_twitter_connectors() -> list[tuple[TwitterConnector, ConnectorDefinitionV1]]:
    """Return the native X connector paired with its definition."""

    return [(TwitterConnector(TWITTER_SPEC), build_twitter_definition(TWITTER_SPEC))]


__all__ = [
    "TWITTER_API_BASE",
    "TWITTER_BEARER_FIELD",
    "TWITTER_CONNECTOR_KEY",
    "TWITTER_DISPLAY_NAME",
    "TWITTER_OPERATIONS",
    "TWITTER_SPEC",
    "TWITTER_SPECS",
    "TwitterConnector",
    "TwitterConnectorSpec",
    "TwitterOperation",
    "TwitterParams",
    "UNSUPPORTED_TWITTER_WRITE_OPERATIONS",
    "build_twitter_connectors",
    "build_twitter_definition",
]
