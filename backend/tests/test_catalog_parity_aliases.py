"""Truthfulness tests for catalog aliases and parity scope accounting."""

from __future__ import annotations

from collections import Counter

import pytest

from app.connectors import get_registry, register_builtin_connectors
from app.connectors.naming import (
    CATALOG_ALIAS_TARGETS,
    DEPRECATED_CONNECTOR_KEYS,
    HIDDEN_CATALOG_KEYS,
    INTERNAL_CONNECTOR_KEYS,
    is_hidden_in_catalog,
)
from app.connectors.parity_connectors import ParityConnector
from app.nodes.registry import NODE_REGISTRY
from scripts.connector_status import catalog_scope


@pytest.fixture(autouse=True)
def _connectors_ready():
    register_builtin_connectors()


def test_every_alias_target_is_a_native_implementation():
    """An alias may only shadow a real native node or native connector."""
    registry = get_registry()
    for alias, target in CATALOG_ALIAS_TARGETS.items():
        node = NODE_REGISTRY.get(target)
        if node is not None:
            # A first-class workflow node is the genuine native equivalent.
            assert getattr(node, "node_type", ""), f"{alias} -> {target} has no node type"
            continue

        connector = registry.get(target)
        assert connector is not None, f"{alias} -> {target} is not registered"
        assert not isinstance(connector, ParityConnector), (
            f"{alias} aliases {target}, but that connector is catalog-only"
        )


def test_alias_and_internal_keys_stay_hidden():
    """Compatibility keys must remain resolvable but absent from discovery."""
    assert HIDDEN_CATALOG_KEYS == frozenset(
        INTERNAL_CONNECTOR_KEYS
        | set(CATALOG_ALIAS_TARGETS)
        | set(DEPRECATED_CONNECTOR_KEYS)
    )
    for key in CATALOG_ALIAS_TARGETS:
        assert is_hidden_in_catalog(key), f"alias {key} leaked into the catalog"
    for key in INTERNAL_CONNECTOR_KEYS:
        assert is_hidden_in_catalog(key), f"internal key {key} leaked into the catalog"
    for key in DEPRECATED_CONNECTOR_KEYS:
        assert is_hidden_in_catalog(key), f"deprecated key {key} leaked into the catalog"


def test_vendor_scope_excludes_internal_and_alias_keys():
    """Vendor candidates are only unclassified catalog-only connectors."""
    registry = get_registry()
    scopes: Counter[str] = Counter()
    vendor_keys: set[str] = set()

    for definition in registry.list_definitions():
        if not isinstance(registry.get(definition.connector_key), ParityConnector):
            continue
        scope = catalog_scope(definition)
        scopes[scope] += 1
        if scope == "vendor":
            vendor_keys.add(definition.connector_key)

    assert not vendor_keys & set(CATALOG_ALIAS_TARGETS)
    assert not vendor_keys & set(INTERNAL_CONNECTOR_KEYS)

    # Node shadows and trigger aliases keep their original meaning; hidden
    # compatibility keys get their own buckets instead of inflating vendor.
    assert catalog_scope(registry.get_definition("ftp")) == "node_shadow"
    assert catalog_scope(registry.get_definition("schedule_trigger")) == "trigger_alias"
    assert catalog_scope(registry.get_definition("amqp")) == "alias"
    assert catalog_scope(registry.get_definition("e2e_test")) == "internal"

    assert scopes == {
        "internal": 1,
        "deprecated": 5,
    }
