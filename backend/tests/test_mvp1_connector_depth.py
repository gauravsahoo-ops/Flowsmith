"""MVP1 connector depth pack: high-value operations are present."""

from __future__ import annotations

from app.connectors import ensure_builtin_connectors, get_registry


def test_mvp1_depth_operations_are_registered():
    ensure_builtin_connectors()
    registry = get_registry()

    expected = {
        "google_sheets": {"batch_update", "add_sheet", "delete_sheet"},
        "hubspot": {"list_owners"},
        "dynamics_crm": {"describe_entity"},
        "wordpress": {"list_categories", "create_category", "list_tags", "create_tag"},
        "meta_ads": {"get_page", "list_page_posts"},
        "mailchimp": {"list_campaigns"},
    }
    for connector_key, operations in expected.items():
        definition = registry.get_definition(connector_key)
        assert definition is not None, connector_key
        assert operations.issubset(set(definition.operations)), (
            connector_key,
            operations - set(definition.operations),
        )


def test_read_only_connectors_remain_read_only():
    ensure_builtin_connectors()
    registry = get_registry()
    for key in ("google_ads", "linkedin_ads", "google_analytics", "meta_ads"):
        definition = registry.get_definition(key)
        assert definition is not None
        for operation in definition.operations.values():
            assert not operation.operation_key.startswith(("create_", "update_", "delete_")), (
                key,
                operation.operation_key,
            )
