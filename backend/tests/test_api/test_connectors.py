"""Connector discovery + catalog tests: node catalog merges connector-only
node types, discovery endpoints return populated definitions (audit fix)."""

from __future__ import annotations

from app.api.nodes import _connector_catalog_entries
from app.connectors import get_registry, register_builtin_connectors
from tests.test_api.conftest import auth_headers, register


def _setup(client):
    registry = get_registry()
    registry.initialize()
    register_builtin_connectors()
    return auth_headers(register(client)["token"])


def test_catalog_includes_connector_only_node_types():
    registry = get_registry()
    registry.initialize()
    register_builtin_connectors()
    entries = {e["type"]: e for e in _connector_catalog_entries()}
    assert "salesforce" in entries
    sf = entries["salesforce"]
    assert sf["display_name"] == "Salesforce"
    assert sf["credential_types"] == ["salesforce"]
    assert sf["icon"] == "connector"
    assert "operation" in sf["parameters_schema"]["properties"]
    # The catalog enum is derived from the registered definition's
    # operation set. Compare against the definition rather than a frozen
    # list so adding a real operation cannot leave the catalog stale.
    definition = registry.get_definition("salesforce")
    assert definition is not None
    assert sf["parameters_schema"]["properties"]["operation"]["enum"] == list(
        definition.operations.keys()
    )
    assert "org_limits" in sf["parameters_schema"]["properties"]["operation"]["enum"]
    # Phase 9: per-operation idempotency/retryable metadata is exposed.
    assert sf["operations"]["create"]["idempotency"] == "non_idempotent"
    assert sf["operations"]["upsert"]["retryable"] is True


def test_salesforce_field_normalizer_unwraps_output_and_picklist_values():
    from app.api.connectors import _normalize_field_rows
    from app.connectors.salesforce_definition import get_resource_operation_matrix

    assert "org_limits" in get_resource_operation_matrix()["Search"]
    rows = _normalize_field_rows(
        "salesforce",
        {
            "output": {
                "fields": [
                    {
                        "name": "Industry",
                        "label": "Industry",
                        "type": "picklist",
                        "createable": True,
                        "updateable": True,
                        "required": False,
                        "picklist_values": ["Banking", "Technology"],
                    }
                ]
            }
        },
    )
    assert len(rows) == 1
    assert rows[0]["name"] == "Industry"
    assert rows[0]["options"] == [
        {"label": "Banking", "value": "Banking"},
        {"label": "Technology", "value": "Technology"},
    ]


def test_catalog_does_not_shadow_node_classes():
    """Node classes always win: http_request is a node class, so the
    HTTP connector's node type must NOT appear as a connector entry."""
    registry = get_registry()
    registry.initialize()
    register_builtin_connectors()
    entries = {e["type"]: e for e in _connector_catalog_entries()}
    assert "http_request" not in entries


def test_salesforce_definition_discoverable_via_api(client):
    """Phase 6: the explicit definition is what discovery returns."""
    headers = _setup(client)
    resp = client.get("/api/connectors/salesforce", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["data"]["connector_version"] == "1.3.0"

    ops = client.get("/api/connectors/salesforce/operations", headers=headers).json()["data"]["operations"]
    definition = get_registry().get_definition("salesforce")
    assert definition is not None
    assert set(ops.keys()) == set(definition.operations.keys())
    assert "org_limits" in ops
    assert ops["search"]["display_name"] == "Search/Get Record"
    assert ops["search"]["credential_require"] == "salesforce"
    assert ops["create"]["idempotency"] == "non_idempotent"
    assert ops["create"]["retryable"] is False

    creds = client.get("/api/connectors/salesforce/credential-types", headers=headers).json()["data"]["credential_types"]
    assert "salesforce" in creds
    assert creds["salesforce"]["secret_fields"] == ["client_secret", "password", "refresh_token", "private_key"]


def test_node_catalog_endpoint_includes_connector_types(client):
    headers = _setup(client)
    resp = client.get("/api/nodes", headers=headers)
    assert resp.status_code == 200
    types = {n["type"] for n in resp.json()["data"]}
    assert "salesforce" in types

    schema = client.get("/api/nodes/salesforce/schema", headers=headers)
    assert schema.status_code == 200
    assert "operation" in schema.json()["data"]["properties"]


def test_discovery_hides_internal_and_duplicate_alias_connectors(client):
    headers = _setup(client)
    body = client.get("/api/connectors", headers=headers).json()["data"]
    keys = {c["connector_key"] for c in body}
    assert "activecampaign" in keys
    assert "active_campaign" not in keys
    assert "e2e_test" not in keys
    assert "e2e_test_polling_trigger" not in keys
    names = [c["display_name"] for c in body]
    assert len(names) == len(set(names))


def test_node_catalog_hides_internal_entries_and_uses_canonical_names(client):
    headers = _setup(client)
    catalog = client.get("/api/nodes", headers=headers).json()["data"]
    by_type = {entry["type"]: entry for entry in catalog}
    assert "e2e_test" not in by_type
    assert by_type["slack_api"]["display_name"] == "Slack API"
    assert by_type["split"]["display_name"] == "Split Out (Legacy)"
    assert by_type["split_out"]["display_name"] == "Split Out"
    names = [entry["display_name"] for entry in catalog]
    assert len(names) == len(set(names))


def test_discovery_can_include_compatibility_aliases(client):
    headers = _setup(client)
    default = client.get("/api/connectors", headers=headers).json()["data"]
    with_aliases = client.get(
        "/api/connectors?include_aliases=true", headers=headers
    ).json()["data"]

    assert len(with_aliases) > len(default)
    assert all(
        c["metadata"].get("implementation") not in ("native_alias", "native_trigger")
        for c in default
    )
    alias_entries = [
        c for c in with_aliases
        if c["metadata"].get("implementation") in ("native_alias", "native_trigger")
    ]
    assert alias_entries
    # Deprecated/internal entries stay hidden even with aliases included.
    assert all(c["connector_key"] != "e2e_test" for c in with_aliases)


def test_node_stats_are_lightweight(client):
    headers = _setup(client)
    resp = client.get("/api/nodes/stats", headers=headers)
    assert resp.status_code == 200
    stats = resp.json()["data"]
    assert stats["built_in"] > 0
    assert stats["total"] >= stats["built_in"]
    assert stats["total"] == len(client.get("/api/nodes", headers=headers).json()["data"])


def test_node_catalog_compact_omits_per_node_editor_metadata(client):
    headers = _setup(client)
    full = client.get("/api/nodes", headers=headers).json()["data"]
    compact = client.get("/api/nodes?compact=true", headers=headers).json()["data"]

    assert len(compact) == len(full)
    assert all("parameters_schema" in node for node in compact)
    assert all("fields" not in node and "operations" not in node for node in compact)

    params = client.get(
        "/api/nodes/http_request/parameters", headers=headers
    ).json()["data"]
    assert "fields" in params
    assert "operations" in params


def test_connector_options_and_stats_are_lightweight(client):
    headers = _setup(client)
    full = client.get("/api/connectors", headers=headers).json()["data"]
    options = client.get("/api/connectors/options", headers=headers).json()["data"]
    stats = client.get("/api/connectors/stats", headers=headers).json()["data"]

    assert len(options) == len(full)
    assert len(options[0]) == 4
    assert "operations" not in options[0]
    assert stats["total"] == len(full)
    assert (
        stats["native"]
        + stats["nativeAliases"]
        + stats["generated"]
        + stats["catalogOnly"]
    ) == stats["total"]

    alias_stats = client.get(
        "/api/connectors/stats?include_aliases=true", headers=headers
    ).json()["data"]
    alias_options = client.get(
        "/api/connectors/options?include_aliases=true", headers=headers
    ).json()["data"]
    assert alias_stats["total"] == len(alias_options)
    assert alias_stats["nativeAliases"] > stats["nativeAliases"]


def test_discovery_returns_populated_connectors(client):
    headers = _setup(client)
    resp = client.get("/api/connectors", headers=headers)
    assert resp.status_code == 200
    by_key = {c["connector_key"]: c for c in resp.json()["data"]}
    assert "salesforce" in by_key
    sf = by_key["salesforce"]
    assert sf["operations"]  # non-empty
    assert sf["credential_types"] == ["salesforce"]

    detail = client.get("/api/connectors/salesforce/operations", headers=headers)
    assert detail.status_code == 200
    assert "query" in detail.json()["data"]["operations"]


def test_trigger_discovery_endpoints(client):
    headers = _setup(client)
    schedule = client.get("/api/connectors/schedule/triggers", headers=headers)
    assert schedule.status_code == 200
    triggers = schedule.json()["data"]["triggers"]
    assert "cron" in triggers
    assert triggers["cron"]["trigger_type"] == "scheduled"
    assert triggers["cron"]["trigger_version"] == "1.0.0"

    webhook = client.get("/api/connectors/webhook/triggers", headers=headers)
    assert webhook.status_code == 200
    assert "receive" in webhook.json()["data"]["triggers"]

    # Connector without triggers -> empty map, not an error.
    http = client.get("/api/connectors/http/triggers", headers=headers)
    assert http.status_code == 200
    assert http.json()["data"]["triggers"] == {}


def test_credential_type_discovery_endpoints(client):
    headers = _setup(client)
    resp = client.get("/api/connectors/salesforce/credential-types", headers=headers)
    assert resp.status_code == 200
    creds = resp.json()["data"]["credential_types"]
    assert "salesforce" in creds
    assert creds["salesforce"]["type_key"] == "salesforce"
    assert "client_secret" in creds["salesforce"]["secret_fields"]
    assert creds["salesforce"]["encryption_required"] is True

    # Connector without credential types -> empty map.
    none = client.get("/api/connectors/schedule/credential-types", headers=headers)
    assert none.status_code == 200
    assert none.json()["data"]["credential_types"] == {}


def test_connector_discovery_404s(client):
    headers = _setup(client)
    assert client.get("/api/connectors/nonexistent_ghost", headers=headers).status_code == 404
    assert client.get("/api/connectors/nonexistent_ghost/operations", headers=headers).status_code == 404
    assert client.get("/api/connectors/nonexistent_ghost/triggers", headers=headers).status_code == 404
    assert client.get("/api/connectors/nonexistent_ghost/credential-types", headers=headers).status_code == 404


def test_connector_detail_has_version_fields(client):
    headers = _setup(client)
    detail = client.get("/api/connectors/salesforce", headers=headers).json()["data"]
    assert detail["connector_version"] == "1.3.0"
    assert detail["lifecycle_status"] == "stable"
    assert detail["operations"]["query"]["operation_version"] == "1.1.0"
    # Phase 10 + later release: Outbound Message and Record Events triggers
    # are discoverable.
    assert set(detail["triggers"].keys()) == {"outbound_message", "record_events"}
    assert detail["triggers"]["outbound_message"]["trigger_type"] == "webhook"
    assert detail["credential_types"]["salesforce"]["type_key"] == "salesforce"


# ----------------------------------------------------------------------
# Authorization
# ----------------------------------------------------------------------

DISCOVERY_PATHS = [
    "/api/connectors",
    "/api/connectors/salesforce",
    "/api/connectors/salesforce/operations",
    "/api/connectors/schedule/triggers",
    "/api/connectors/salesforce/credential-types",
]


def test_discovery_requires_auth(client):
    """Every discovery endpoint rejects unauthenticated requests."""
    for path in DISCOVERY_PATHS:
        resp = client.get(path)
        assert resp.status_code == 401, f"{path} -> {resp.status_code}"


def test_discovery_rejects_invalid_token(client):
    headers = {"Authorization": "Bearer not-a-jwt"}
    for path in DISCOVERY_PATHS:
        resp = client.get(path, headers=headers)
        assert resp.status_code == 401, f"{path} -> {resp.status_code}"


def test_discovery_allows_any_authenticated_user(client):
    """Discovery is read-only: any valid user, not just admins/owners, may list."""
    headers = _setup(client)
    resp = client.get("/api/connectors", headers=headers)
    assert resp.status_code == 200


# ----------------------------------------------------------------------
# Invalid connector keys
# ----------------------------------------------------------------------


def test_invalid_connector_keys_404(client):
    headers = _setup(client)
    for key in ("nonexistent_ghost", "NONEXISTENT_GHOST", "salesforce-v2", "123"):
        for suffix in ("", "/operations", "/triggers", "/credential-types"):
            path = f"/api/connectors/{key}{suffix}"
            assert client.get(path, headers=headers).status_code == 404, path


# ----------------------------------------------------------------------
# Empty registry
# ----------------------------------------------------------------------


def test_empty_registry_returns_empty_list(client):
    """An initialized-but-empty registry yields an empty discovery list,
    not an error."""
    from unittest.mock import patch
    registry = get_registry()
    registry.initialize()  # reset without registering builtins
    headers = auth_headers(register(client)["token"])
    try:
        with patch("app.api.connectors.ensure_builtin_connectors"):
            resp = client.get("/api/connectors", headers=headers)
            assert resp.status_code == 200
            assert resp.json()["data"] == []
    finally:
        register_builtin_connectors()  # restore for other tests


def test_empty_registry_keyed_endpoints_404(client):
    """With no connectors registered, keyed discovery endpoints 404."""
    from unittest.mock import patch
    registry = get_registry()
    registry.initialize()
    headers = auth_headers(register(client)["token"])
    try:
        with patch("app.api.connectors.ensure_builtin_connectors"):
            assert client.get("/api/connectors/salesforce", headers=headers).status_code == 404
            assert client.get("/api/connectors/salesforce/operations", headers=headers).status_code == 404
            assert client.get("/api/connectors/schedule/triggers", headers=headers).status_code == 404
            assert client.get("/api/connectors/salesforce/credential-types", headers=headers).status_code == 404
    finally:
        register_builtin_connectors()
