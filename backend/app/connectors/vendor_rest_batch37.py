"""Catalog conversion batch 37: final native and retired/security cases.

This batch is the closing wrapper around :mod:`app.connectors.final_vendors`.
Twist, Philips Hue (local bridge), and LinkedIn OIDC userinfo are implemented
natively. ``form``, ``flow``, and ``execute_command`` remain explicitly
unsupported with concrete reasons in :data:`UNSUPPORTED_BATCH37_KEYS`.
"""

from __future__ import annotations

from app.connectors import ConnectorDefinitionV1, ConnectorSDK
from app.connectors.final_vendors import (
    FINAL_IMPLEMENTED_KEYS,
    FINAL_UNSUPPORTED_KEYS,
    FINAL_VENDOR_CATALOG_KEYS,
    FINAL_VENDOR_SPECS,
    LinkedInConnector,
    PhilipsHueConnector,
    TwistConnector,
    build_final_vendor_connectors,
)


BATCH37_CATALOG_KEYS = FINAL_VENDOR_CATALOG_KEYS
BATCH37_KEYS = BATCH37_CATALOG_KEYS
BATCH37_IMPLEMENTED_KEYS = FINAL_IMPLEMENTED_KEYS
UNSUPPORTED_BATCH37_KEYS: dict[str, str] = dict(FINAL_UNSUPPORTED_KEYS)
VENDOR_SPECS = FINAL_VENDOR_SPECS


def build_batch37_connectors() -> list[
    tuple[ConnectorSDK, ConnectorDefinitionV1]
]:
    """Return the batch 37 native connector/definition pairs."""

    return build_final_vendor_connectors()


__all__ = [
    "BATCH37_CATALOG_KEYS",
    "BATCH37_IMPLEMENTED_KEYS",
    "BATCH37_KEYS",
    "LinkedInConnector",
    "PhilipsHueConnector",
    "TwistConnector",
    "UNSUPPORTED_BATCH37_KEYS",
    "VENDOR_SPECS",
    "build_batch37_connectors",
]
