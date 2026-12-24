"""Tests for the native trigger alias audit (Phase 39, workstream 17).

The reference inventory contains 94 trigger keys.  Four have a native alias
runtime (three schedule aliases and one internal HTTP-polling fixture), 88 are
backed by external native runtimes, none remain catalog-only, and the two
retired trigger keys live in the connector-status deprecated bucket.  These
tests prevent a generic webhook or endpoint adapter from being relabelled as a
vendor trigger.
"""

from __future__ import annotations

import json

import pytest

from app.connectors import ConnectorDefinitionV1, ConnectorSDK
from app.connectors.native_triggers import (
    DEPRECATED_TRIGGER_ALIAS_KEYS,
    EXTERNALLY_NATIVE_TRIGGER_KEYS,
    NATIVE_TRIGGER_ALIAS_KEYS,
    UNSUPPORTED_TRIGGER_ALIAS_KEYS,
    build_native_trigger_aliases,
)
from app.connectors.naming import DEPRECATED_CONNECTOR_KEYS
from app.connectors.parity_connectors import ParityConnector
from app.connectors.registry import ConnectorRegistry, validate_definition
from app.engine.node_base import BaseNode
from app.nodes.http_poll_trigger import HttpPollTriggerNode
from app.nodes.provider_triggers import PROVIDER_SIGNATURE_DEFAULTS
from app.nodes.registry import NODE_REGISTRY
from app.nodes.schedule import ScheduleTriggerNode
from app.triggers.registry import TRIGGER_NODE_TYPES

_EXPECTED_NATIVE_KEYS = frozenset({
    "cron",
    "e2e_test_polling_trigger",
    "interval",
    "schedule_trigger",
})

_EXPECTED_RUNTIME = {
    "cron": ("schedule", "scheduled", ScheduleTriggerNode),
    "interval": ("schedule", "scheduled", ScheduleTriggerNode),
    "schedule_trigger": ("schedule", "scheduled", ScheduleTriggerNode),
    "e2e_test_polling_trigger": ("http_poll_trigger", "polling", HttpPollTriggerNode),
}


@pytest.fixture(scope="module")
def aliases() -> dict[str, tuple[ConnectorSDK, ConnectorDefinitionV1]]:
    built = build_native_trigger_aliases()
    return {definition.connector_key: (connector, definition) for connector, definition in built}


def test_audited_partition_is_exact():
    """Native aliases, external native triggers, and unsupported keys."""
    all_keys = (
        NATIVE_TRIGGER_ALIAS_KEYS
        | EXTERNALLY_NATIVE_TRIGGER_KEYS
        | set(UNSUPPORTED_TRIGGER_ALIAS_KEYS)
    )

    assert NATIVE_TRIGGER_ALIAS_KEYS == _EXPECTED_NATIVE_KEYS
    assert len(EXTERNALLY_NATIVE_TRIGGER_KEYS) == 89
    assert len(all_keys) == 93
    assert len(UNSUPPORTED_TRIGGER_ALIAS_KEYS) == 0
    assert not NATIVE_TRIGGER_ALIAS_KEYS & set(UNSUPPORTED_TRIGGER_ALIAS_KEYS)
    assert not EXTERNALLY_NATIVE_TRIGGER_KEYS & set(UNSUPPORTED_TRIGGER_ALIAS_KEYS)

    # Two retired keys sit outside the active partition: 93 + 2 = 95.
    assert len(all_keys | DEPRECATED_TRIGGER_ALIAS_KEYS) == 95

    # Retired trigger keys are hidden from discovery and live only in the
    # connector-status deprecated bucket; they are not native or unsupported
    # entries in this audit.
    assert DEPRECATED_TRIGGER_ALIAS_KEYS == {
        "flow_trigger",
        "workflow_trigger",
    }
    assert DEPRECATED_TRIGGER_ALIAS_KEYS <= set(DEPRECATED_CONNECTOR_KEYS)
    assert not DEPRECATED_TRIGGER_ALIAS_KEYS & all_keys

    # Phase 43: the broker/database stream triggers have a real runtime.
    assert {
        "amqp_trigger",
        "kafka_trigger",
        "mqtt_trigger",
        "postgres_trigger",
        "rabbit_m_q_trigger",
        "redis_trigger",
    } <= EXTERNALLY_NATIVE_TRIGGER_KEYS

    # Representative keys from each remaining category must stay classified.
    for key in (
        "github_trigger",  # node shadow, not one of the audited keys
        "microsoft_teams_trigger",
    ):
        if key == "github_trigger":
            assert key not in all_keys
        else:
            assert key in EXTERNALLY_NATIVE_TRIGGER_KEYS

    # Phase 48/50: the secret-URL triggers and the Business Profile poller are
    # now backed by real native runtimes.
    assert {
        "affinity_trigger",
        "emelia_trigger",
        "eventbrite_trigger",
        "google_business_profile_trigger",
        "jot_form_trigger",
        "lone_scale_trigger",
        "pushcut_trigger",
        "the_hive_project_trigger",
        "the_hive_trigger",
    } <= EXTERNALLY_NATIVE_TRIGGER_KEYS


def test_partition_matches_live_catalog_inventory():
    """The static audit must match the actual trigger catalog population."""
    from pathlib import Path

    inventory_path = Path(__file__).resolve().parents[1] / "app" / "connectors" / "inventory.json"
    inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
    live_keys = {
        item["integration_id"]
        for item in inventory
        if item.get("trigger_or_action") == "trigger"
    }
    catalog_only_keys = (
        live_keys
        - set(NODE_REGISTRY)
        - set(NATIVE_TRIGGER_ALIAS_KEYS)
        - set(DEPRECATED_TRIGGER_ALIAS_KEYS)
    )
    assert len(live_keys) == 109
    assert len(catalog_only_keys) == 0
    assert catalog_only_keys == set(UNSUPPORTED_TRIGGER_ALIAS_KEYS)


def test_builds_four_valid_native_trigger_aliases(aliases):
    assert len(aliases) == 4
    assert set(aliases) == NATIVE_TRIGGER_ALIAS_KEYS

    for key, (connector, definition) in aliases.items():
        assert isinstance(connector, ConnectorSDK)
        assert not isinstance(connector, ParityConnector)
        assert connector.connector_id == key
        assert connector.version == definition.connector_version == "1.0.2"
        assert definition.connector_key == key
        validate_definition(definition)


def test_each_alias_resolves_to_the_real_runtime_node(aliases):
    for key, (connector, definition) in aliases.items():
        expected_node_type, expected_trigger_type, expected_cls = _EXPECTED_RUNTIME[key]
        assert len(definition.triggers) == 1
        trigger = next(iter(definition.triggers.values()))

        assert trigger.connector_key == key
        assert trigger.trigger_type == expected_trigger_type
        assert trigger.node_types == [expected_node_type]
        assert connector.node_types == [expected_node_type]
        assert definition.metadata["runtime_node_type"] == expected_node_type

        assert expected_node_type in TRIGGER_NODE_TYPES
        node_cls = NODE_REGISTRY.get(expected_node_type)
        assert node_cls is expected_cls
        assert issubclass(node_cls, BaseNode)

        properties = trigger.configuration_schema.get("properties", {})
        if expected_node_type == "schedule":
            assert {"rules", "cron", "timezone"} <= set(properties)
        else:
            assert {"url", "method", "items_path", "dedupe_field"} <= set(properties)


def test_native_aliases_do_not_require_endpoint_url(aliases):
    for _, definition in aliases.values():
        assert definition.metadata["implementation"] == "native_trigger"
        assert definition.metadata["requires_endpoint"] is False
        assert definition.metadata["trigger_only"] is True
        assert definition.operations == {}

        for trigger in definition.triggers.values():
            schema = trigger.configuration_schema
            assert "endpoint_url" not in schema.get("properties", {})
            assert "endpoint_url" not in schema.get("required", [])

        dumped = json.dumps(definition.model_dump())
        assert "endpoint_url" not in dumped
        assert "requires_endpoint\": true" not in dumped.lower()


def test_unsupported_reasons_are_specific_and_complete():
    assert len(UNSUPPORTED_TRIGGER_ALIAS_KEYS) == 0
    assert len(set(UNSUPPORTED_TRIGGER_ALIAS_KEYS.values())) == 0

    for key, reason in UNSUPPORTED_TRIGGER_ALIAS_KEYS.items():
        assert isinstance(reason, str)
        assert key in reason
        assert "no native trigger runtime is implemented" in reason
        assert "explicit-endpoint adapter" in reason
        assert len(reason) >= 100
        assert reason.endswith(".")


def test_no_fake_signature_or_registration_claims(aliases):
    """No native alias may claim a vendor signature or registration runtime."""
    assert NATIVE_TRIGGER_ALIAS_KEYS.isdisjoint(PROVIDER_SIGNATURE_DEFAULTS)

    for _, definition in aliases.values():
        metadata = definition.metadata
        assert metadata["signature_verification"] is False
        assert metadata["token_verification"] is False
        assert metadata["signature_defaults"] == {}
        assert metadata["webhook_registration"] == "not_applicable"
        assert metadata["webhook_registration_supported"] is False

        schema = next(iter(definition.triggers.values())).configuration_schema
        properties = schema.get("properties", {})
        assert "signature_header" not in properties
        assert "signature_algorithm" not in properties
        assert "token_header" not in properties


def test_aliases_register_and_index_their_runtime(aliases):
    registry = ConnectorRegistry()
    for connector, definition in aliases.values():
        registry.register(connector, definition)

    for key, (_, definition) in aliases.items():
        stored = registry.get_definition(key)
        assert stored is not None
        assert stored.connector_version == "1.0.2"
        assert stored.metadata["implementation"] == "native_trigger"

    assert {
        connector.connector_id for connector in registry.get_by_node_type("schedule")
    } == {"cron", "interval", "schedule_trigger"}
    assert {
        connector.connector_id for connector in registry.get_by_node_type("http_poll_trigger")
    } == {"e2e_test_polling_trigger"}


def test_alias_version_upgrades_catalog_only_definition():
    """Version 1.0.2 must be a legal upgrade of the parity 1.0.0 definition."""
    registry = ConnectorRegistry()
    for connector, definition in build_native_trigger_aliases():
        key = definition.connector_key
        old_definition = ConnectorDefinitionV1(
            connector_key=key,
            display_name=definition.display_name,
            description="Catalog-only placeholder.",
            category=definition.category,
            connector_version="1.0.0",
            lifecycle_status="stable",
            operations={},
            triggers={},
            credential_types={},
            metadata={"implementation": "catalog_only", "requires_endpoint": True},
        )
        old_connector = ParityConnector(
            connector_id=key,
            display_name=definition.display_name,
            category=definition.category,
        )
        registry.register(old_connector, old_definition)
        registry.register(connector, definition)

        assert registry.get_definition(key).connector_version == "1.0.2"
        assert registry.get(key) is connector
        assert not isinstance(registry.get(key), ParityConnector)
