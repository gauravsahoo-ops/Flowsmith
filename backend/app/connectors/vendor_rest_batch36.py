"""Native read-only X (Twitter) connector for catalog conversion batch 36.

The X catalog candidate is implemented with the X API v2 and an app-only
bearer token. Only read operations are exposed. Write capabilities (posting,
deleting, direct messages, likes, retweets, follows) remain unsupported and are
recorded with concrete reasons in :data:`UNSUPPORTED_BATCH36_KEYS`.

The connector targets the fixed ``https://api.x.com/2`` host. Operation paths
and query parameters come from the connector's declaration; no operation
accepts an arbitrary ``endpoint_url``.
"""

from __future__ import annotations

from app.connectors import ConnectorDefinitionV1
from app.connectors.twitter_native import (
    TWITTER_SPEC,
    TWITTER_SPECS,
    TwitterConnector,
    TwitterConnectorSpec,
    UNSUPPORTED_TWITTER_WRITE_OPERATIONS,
    build_twitter_definition,
)


BATCH36_CATALOG_KEYS = frozenset({"twitter"})

# Alias matching the naming used by earlier catalog-conversion batches.
BATCH36_KEYS = BATCH36_CATALOG_KEYS

VENDOR_SPECS: dict[str, TwitterConnectorSpec] = dict(TWITTER_SPECS)

# Write capabilities intentionally not implemented. The X API requires OAuth
# 2.0 user-context tokens for these; the connector only holds an app-only
# read token, so advertising them would be a fake success waiting to happen.
UNSUPPORTED_BATCH36_KEYS: dict[str, str] = dict(
    UNSUPPORTED_TWITTER_WRITE_OPERATIONS
)


def build_batch36_connectors() -> list[tuple[TwitterConnector, ConnectorDefinitionV1]]:
    """Return the native X connector/definition pair for this batch."""

    return [(TwitterConnector(TWITTER_SPEC), build_twitter_definition(TWITTER_SPEC))]


__all__ = [
    "BATCH36_CATALOG_KEYS",
    "BATCH36_KEYS",
    "UNSUPPORTED_BATCH36_KEYS",
    "VENDOR_SPECS",
    "build_batch36_connectors",
]
