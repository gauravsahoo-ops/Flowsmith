"""Credential catalog cleanup guards.

The credential picker is a product surface: every type shown there must be
backed by a visible connector or a runtime node.  The former 391 "predefined"
placeholder names and five legacy schemas are deliberately not exposed.
"""

from __future__ import annotations

from app.connectors import ensure_builtin_connectors, get_registry
from app.connectors.naming import is_hidden_in_catalog
from app.credentials.registry import (
    HIDDEN_CREDENTIAL_TYPE_IDS,
    PREDEFINED_CREDENTIALS,
    list_types,
)
from app.nodes.registry import NODE_REGISTRY

_EXPECTED_GENERIC_PRESETS = {
    "basic_auth",
    "bearer_auth",
    "custom_auth",
    "digest_auth",
    "header_auth",
    "oauth1",
    "oauth2",
    "query_auth",
}

_REMOVED_PLACEHOLDERS = {
    "Action Network API",
    "Airtable MCP OAuth2",
    "Zscaler ZIA API",
    "Zoho OAuth2 API",
}


def _visible_credential_types() -> set[str]:
    ensure_builtin_connectors()
    registry = get_registry()
    visible: set[str] = set()
    for info in registry.list_all():
        if is_hidden_in_catalog(info.connector_id):
            continue
        definition = registry.get_definition(info.connector_id)
        if definition:
            visible.update((definition.credential_types or {}).keys())
    for node_cls in NODE_REGISTRY.values():
        visible.update(getattr(node_cls, "credential_types", []) or [])
    return visible


def test_credential_catalog_matches_visible_connectors_and_nodes():
    types = {entry["type"] for entry in list_types()}
    # 308 = 305 baseline plus the Meta Lead Ads, LinkedIn Ads, and HubSpot
    # Developer App credential types.
    assert len(types) == 308
    assert types == _visible_credential_types()
    assert types.isdisjoint(HIDDEN_CREDENTIAL_TYPE_IDS)
    assert types.isdisjoint(_REMOVED_PLACEHOLDERS)
    assert "n8n" not in {t.casefold() for t in types}


def test_credential_catalog_entries_are_available():
    for entry in list_types():
        assert entry["implemented"] is True
        assert entry["status"] == "available"
        assert entry["parameters_schema"].get("properties") is not None


def test_predefined_picker_only_exposes_generic_auth_presets():
    ids = {entry["id"] for entry in PREDEFINED_CREDENTIALS}
    assert ids == _EXPECTED_GENERIC_PRESETS
    for entry in PREDEFINED_CREDENTIALS:
        assert entry["credentialType"] == entry["id"]
        assert entry["implemented"] is True
