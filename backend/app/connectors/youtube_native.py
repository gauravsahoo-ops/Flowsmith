"""Native YouTube Data API v3 connector with Google OAuth2 refresh tokens.

YouTube uses Google's fixed OAuth2 token endpoint and a fixed API host. The
connector inherits the shared Google token lifecycle: an in-memory access-token
cache keyed by stored credential identity, refresh-on-expiry, and a one-shot
401 refresh-and-retry. Only read-only Data API operations are implemented;
resumable binary video uploads remain out of scope.
"""

from __future__ import annotations

from typing import Any

from app.connectors import (
    ConnectorDefinitionV1,
    ConnectorErrorCode,
    make_connector_error,
)
from app.connectors.google_native import (
    GOOGLE_TOKEN_URL,
    GoogleNativeConnector,
    GoogleOperation,
    GoogleSpec,
    build_google_definition,
)


YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"

YOUTUBE_CREDENTIAL_FIELDS = (
    "refresh_token",
    "client_id",
    "client_secret",
    "access_token",
    "expires_at",
)
YOUTUBE_SECRET_FIELDS = ("refresh_token", "client_secret", "access_token")

YOUTUBE_SPEC = GoogleSpec(
    key="you_tube",
    display_name="YouTube",
    description=(
        "YouTube Data API v3 search, videos, playlists, playlist items, and "
        "channel videos."
    ),
    category="social",
    base_url=YOUTUBE_API_BASE,
    credential_fields=YOUTUBE_CREDENTIAL_FIELDS,
    secret_fields=YOUTUBE_SECRET_FIELDS,
    operations={
        "search": GoogleOperation(
            "search",
            "Search",
            "GET",
            "/search",
            ("q",),
            description=(
                "Search YouTube; q is required. Pass type, maxResults, "
                "pageToken, regionCode, or other Data API params, and override "
                "part when needed (defaults to snippet)."
            ),
        ),
        "get_video": GoogleOperation(
            "get_video",
            "Get Video",
            "GET",
            "/videos",
            ("id",),
            description=(
                "Get one or more videos by comma-separated id. Override part "
                "when needed (defaults to snippet)."
            ),
        ),
        "list_playlists": GoogleOperation(
            "list_playlists",
            "List Playlists",
            "GET",
            "/playlists",
            (),
            description=(
                "List playlists; pass channelId, id, or mine. Override part "
                "when needed (defaults to snippet)."
            ),
        ),
        "list_playlist_items": GoogleOperation(
            "list_playlist_items",
            "List Playlist Items",
            "GET",
            "/playlistItems",
            ("playlistId",),
            description=(
                "List items in a playlist. Override part when needed "
                "(defaults to snippet)."
            ),
        ),
        "list_channel_videos": GoogleOperation(
            "list_channel_videos",
            "List Channel Videos",
            "GET",
            "/search",
            ("channelId",),
            description=(
                "List a channel's videos with type=video and order=date "
                "applied by default. Pass maxResults, pageToken, or other "
                "Data API params; override part when needed (defaults to "
                "snippet)."
            ),
        ),
    },
)

_OPERATION_DEFAULTS: dict[str, dict[str, Any]] = {
    "search": {"part": "snippet"},
    "get_video": {"part": "snippet"},
    "list_playlists": {"part": "snippet"},
    "list_playlist_items": {"part": "snippet"},
    "list_channel_videos": {
        "part": "snippet",
        "type": "video",
        "order": "date",
    },
}

_LIST_PLAYLISTS_SELECTORS = ("channelId", "id", "mine")


class YouTubeNativeConnector(GoogleNativeConnector):
    """YouTube connector with per-operation Data API query defaults."""

    def _merge_query_defaults(
        self, operation: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        op_key = (operation or str(payload.get("operation") or "")).lower()
        defaults = _OPERATION_DEFAULTS.get(op_key)
        if not defaults:
            return payload

        merged = dict(payload)
        raw_params = merged.get("params")
        if raw_params is None:
            merged["params"] = dict(defaults)
        elif isinstance(raw_params, dict):
            params = dict(raw_params)
            for name, value in defaults.items():
                params.setdefault(name, value)
            merged["params"] = params
        return merged

    @staticmethod
    def _validate_list_playlists(params: dict[str, Any]) -> None:
        if any(str(params.get(name) or "").strip() for name in _LIST_PLAYLISTS_SELECTORS):
            return
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            (
                "YouTube operation 'list_playlists' requires one of: "
                "channelId, id, mine."
            ),
            retryable=False,
        )

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raw_payload = payload if isinstance(payload, dict) else {}
        op_key = (operation or str(raw_payload.get("operation") or "")).lower()
        merged_payload = self._merge_query_defaults(op_key, raw_payload)

        if op_key == "list_playlists":
            params = merged_payload.get("params")
            if isinstance(params, dict):
                self._validate_list_playlists(params)

        return await super().op_execute(operation, merged_payload, context)


def build_youtube_definition(
    spec: GoogleSpec = YOUTUBE_SPEC,
) -> ConnectorDefinitionV1:
    """Build the registry definition for the native YouTube connector."""
    definition = build_google_definition(spec)
    metadata = dict(definition.metadata)
    metadata.update(
        {
            "batch": "catalog_conversion_35",
            "api": "youtube_data_v3",
            "read_only": True,
        }
    )
    return definition.model_copy(update={"metadata": metadata})


__all__ = [
    "GOOGLE_TOKEN_URL",
    "YOUTUBE_API_BASE",
    "YOUTUBE_CREDENTIAL_FIELDS",
    "YOUTUBE_SECRET_FIELDS",
    "YOUTUBE_SPEC",
    "YouTubeNativeConnector",
    "build_youtube_definition",
]
