"""Native connectors for catalog conversion batch 35.

Batch 35 converts YouTube from a catalog-only candidate into a native,
read-only YouTube Data API v3 connector using Google OAuth2 refresh tokens.
The connector owns the fixed Google token endpoint and the fixed YouTube API
host; no operation accepts an arbitrary ``endpoint_url``.

Resumable binary uploads are deliberately not implemented here and are listed
in :data:`UNSUPPORTED_BATCH35_KEYS` with the concrete blocker.
"""

from __future__ import annotations

from app.connectors import ConnectorDefinitionV1
from app.connectors.youtube_native import (
    YouTubeNativeConnector,
    build_youtube_definition,
    YOUTUBE_SPEC,
)


BATCH35_CATALOG_KEYS = frozenset({"you_tube"})

# Alias matching the naming used by earlier catalog-conversion batches.
BATCH35_KEYS = BATCH35_CATALOG_KEYS


VENDOR_SPECS = {
    "you_tube": YOUTUBE_SPEC,
}


UNSUPPORTED_BATCH35_KEYS: dict[str, str] = {
    "you_tube_upload": (
        "Resumable binary video uploads require YouTube's resumable upload "
        "protocol (session initiation, chunked PUT requests, and media "
        "streaming), which is out of scope for this read-only Data API "
        "workstream."
    ),
}


def build_batch35_connectors() -> list[
    tuple[YouTubeNativeConnector, ConnectorDefinitionV1]
]:
    """Build connector/definition pairs for batch 35."""
    return [
        (
            YouTubeNativeConnector(spec),
            build_youtube_definition(spec),
        )
        for spec in VENDOR_SPECS.values()
    ]


__all__ = [
    "BATCH35_CATALOG_KEYS",
    "BATCH35_KEYS",
    "UNSUPPORTED_BATCH35_KEYS",
    "VENDOR_SPECS",
    "build_batch35_connectors",
]
