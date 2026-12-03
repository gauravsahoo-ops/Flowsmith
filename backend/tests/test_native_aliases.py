"""Tests for native alias connectors (phase 38 workstream 16)."""

from __future__ import annotations

import asyncio
import json

import pytest

from app.connectors import (
    ConnectorError,
    ConnectorErrorCode,
    get_registry,
    register_builtin_connectors,
)
from app.connectors.naming import CATALOG_ALIAS_TARGETS, INTERNAL_CONNECTOR_KEYS
from app.connectors.native_aliases import (
    NATIVE_ALIAS_KEYS,
    NativeAliasConnector,
    build_native_alias_connectors,
    native_alias_target,
    register_native_alias_connectors,
)
from app.connectors.parity_connectors import ParityConnector
from app.connectors.registry import ConnectorRegistry
from app.nodes.registry import NODE_REGISTRY
from scripts.connector_status import catalog_scope


# These are pure registry/unit tests: override the shared PostgreSQL harness so
# the focused command does not require a running database.
@pytest.fixture(scope="session", autouse=True)
def _pg_harness():
    yield {}


@pytest.fixture(autouse=True)
def _clean_db(_pg_harness):
    yield


@pytest.fixture(scope="module", autouse=True)
def _connectors_ready():
    register_builtin_connectors()


@pytest.fixture(scope="module")
def alias_pairs():
    pairs = build_native_alias_connectors(get_registry())
    local = ConnectorRegistry()
    local.initialize()
    for connector, definition in pairs:
        local.register(
            connector,
            definition.model_copy(deep=True),
            allow_idempotent=True,
        )
    return get_registry(), local, pairs


def _expected_alias_keys() -> set[str]:
    registry = get_registry()
    node_shadows = {
        definition.connector_key
        for definition in registry.list_definitions()
        if isinstance(registry.get(definition.connector_key), ParityConnector)
        and catalog_scope(definition) == "node_shadow"
    }
    return (node_shadows | set(CATALOG_ALIAS_TARGETS)) - set(INTERNAL_CONNECTOR_KEYS)


def _resolved_target(registry, key: str):
    node = NODE_REGISTRY.get(key)
    if node is not None:
        return "node", node
    connector = registry.get(key)
    definition = registry.get_definition(key)
    if connector is not None and definition is not None:
        return "connector", (connector, definition)
    return None, None


def test_native_alias_keys_cover_every_catalog_only_shadow_and_alias():
    assert len(NATIVE_ALIAS_KEYS) >= 120
    assert "aggregate" in NATIVE_ALIAS_KEYS
    assert "email_send" in NATIVE_ALIAS_KEYS
    assert not set(NATIVE_ALIAS_KEYS) & set(INTERNAL_CONNECTOR_KEYS)


def test_every_alias_target_is_a_native_node_or_native_connector(alias_pairs):
    registry = get_registry()
    for alias, target in CATALOG_ALIAS_TARGETS.items():
        kind, native = _resolved_target(registry, target)
        assert kind in {"node", "connector"}, f"{alias} -> {target} has no native target"
        if kind == "connector":
            connector, _definition = native
            assert not isinstance(connector, ParityConnector), (
                f"{alias} -> {target} resolves to a catalog-only connector"
            )
        assert native_alias_target(alias) == target


def test_every_alias_key_gets_a_real_native_alias_not_a_parity_connector(alias_pairs):
    _registry, local, pairs = alias_pairs
    assert {definition.connector_key for _connector, definition in pairs} == set(
        NATIVE_ALIAS_KEYS
    )
    for connector, definition in pairs:
        assert isinstance(connector, NativeAliasConnector)
        assert not isinstance(connector, ParityConnector)
        assert connector.implementation_kind == "native_alias"
        assert definition.metadata["implementation"] == "native_alias"
        assert definition.metadata["implementation_kind"] == "native_alias"
        assert definition.metadata["native_target"] == native_alias_target(
            definition.connector_key
        )
        assert definition.metadata["native_target_kind"] in {"node", "connector"}
        assert definition.metadata["delegates_to"] == definition.metadata["native_target"]
        assert local.get(definition.connector_key) is connector
        assert (
            local.get_definition(definition.connector_key).connector_key
            == definition.connector_key
        )


def test_alias_definitions_mirror_target_name_category_and_credentials(alias_pairs):
    registry, _local, pairs = alias_pairs
    for _connector, definition in pairs:
        target = definition.metadata["native_target"]
        kind, native = _resolved_target(registry, target)
        if kind == "node":
            assert definition.display_name == (native.display_name or native.node_type)
            assert definition.category == (native.category or "Actions")
            assert set(definition.credential_types) == set(native.credential_types or [])
        else:
            _connector_target, target_definition = native
            assert definition.display_name == target_definition.display_name
            assert definition.category == target_definition.category
            assert set(definition.credential_types) == set(
                target_definition.credential_types
            )
            for type_key, credential in definition.credential_types.items():
                assert credential.secret_fields == (
                    target_definition.credential_types[type_key].secret_fields
                )


def test_alias_definitions_never_reference_endpoint_url(alias_pairs):
    _registry, _local, pairs = alias_pairs
    for connector, definition in pairs:
        serialized = json.dumps(definition.model_dump(), sort_keys=True)
        assert "endpoint_url" not in serialized, definition.connector_key
        assert definition.metadata["requires_endpoint"] is False
        assert connector.requires_endpoint is False
        for operation in definition.operations.values():
            assert "endpoint_url" not in json.dumps(operation.input_schema)
            assert operation.connector_key == definition.connector_key
            assert operation.connector_version == definition.connector_version


def test_internal_fixture_keys_are_excluded_entirely(alias_pairs):
    _registry, _local, pairs = alias_pairs
    built = {definition.connector_key for _connector, definition in pairs}
    for key in INTERNAL_CONNECTOR_KEYS:
        assert key not in NATIVE_ALIAS_KEYS
        assert native_alias_target(key) is None
        assert key not in built


def test_alias_execution_fails_cleanly_with_invalid_operation(alias_pairs):
    _registry, _local, pairs = alias_pairs
    by_key = {definition.connector_key: connector for connector, definition in pairs}
    for key in ("aggregate", "active_campaign", "ftp", "schedule_trigger"):
        connector = by_key[key]
        with pytest.raises(ConnectorError) as excinfo:
            asyncio.run(connector.op_execute("execute", {"anything": True}, None))
        assert excinfo.value.code == ConnectorErrorCode.INVALID_OPERATION.value
        assert excinfo.value.retryable is False
        assert connector.native_target in str(excinfo.value)
        assert "native" in str(excinfo.value).lower()


def test_alias_connection_is_configuration_free(alias_pairs):
    _registry, _local, pairs = alias_pairs
    connector = pairs[0][0]
    assert asyncio.run(connector.connect({})) is True
    result = asyncio.run(connector.test_connection({}))
    assert result["ok"] is True
    assert result["native_target"] == connector.native_target
    assert connector.node_types == [connector.connector_id]


def test_registration_replaces_catalog_and_duplicate_keys_without_touching_native_targets():
    global_registry = get_registry()
    local = ConnectorRegistry()
    local.initialize()
    for definition in global_registry.list_definitions():
        connector = global_registry.get(definition.connector_key)
        if connector is not None:
            local.register(
                connector,
                definition.model_copy(deep=True),
                allow_idempotent=True,
            )

    replaced = register_native_alias_connectors(local)
    protected = {
        key: id(local.get(key))
        for key in NATIVE_ALIAS_KEYS
        if local.get(key) is not None
        and not isinstance(local.get(key), ParityConnector)
    }
    assert replaced == len(set(NATIVE_ALIAS_KEYS) - set(protected))
    for key in set(NATIVE_ALIAS_KEYS) - set(protected):
        assert isinstance(local.get(key), NativeAliasConnector)
        assert not isinstance(local.get(key), ParityConnector)
    for key, before_id in protected.items():
        assert id(local.get(key)) == before_id

    for alias, target in CATALOG_ALIAS_TARGETS.items():
        assert local.get(alias) is not None
        if target in NODE_REGISTRY:
            continue
        assert local.get(target) is not None
        assert not isinstance(local.get(target), NativeAliasConnector)
