"""Connector versioning and lifecycle management test suite.

Covers release immutability, opt-in update detection, workspace installations,
workflow pin protection, asynchronous 12-step upgrades, breaking-change
review, configuration migrations, rollback/recovery, concurrency/idempotency,
RBAC/tenant isolation, credential preservation and execution version
resolution.
"""

from __future__ import annotations

import asyncio
import copy
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.db import get_session
from app.models import (
    ConnectorInstallation,
    ConnectorMigrationHistory,
    ConnectorRelease,
    ConnectorRollbackHistory,
    ConnectorUpgradeRequest,
    ConnectorWorkflowDependency,
    Credential,
    GeneratedConnector,
    Job,
    Organization,
    User,
    WorkflowRecord,
    WorkflowVersionRecord,
    Workspace,
    WorkspaceMember,
)
from tests.test_api.conftest import auth_headers, register


def _db_user(user_id: int) -> User:
    db = get_session()
    try:
        return db.get(User, user_id)
    finally:
        db.close()


def _promote_superadmin(user_id: int) -> None:
    db = get_session()
    try:
        user = db.get(User, user_id)
        user.role = "superadmin"
        user.organization_id = None
        user.workspace_id = None
        db.commit()
    finally:
        db.close()


def _user_workspace_id(user_id: int) -> str:
    db = get_session()
    try:
        user = db.get(User, user_id)
        if user.workspace_id:
            return user.workspace_id
        workspace = db.get(Workspace, f"ws_personal_{user_id}")
        assert workspace is not None
        return workspace.id
    finally:
        db.close()


def _workflow_payload(workflow_id: str, node_overrides: dict | None = None, extra_nodes: list | None = None) -> dict:
    node = {
        "id": "hubspot_node",
        "type": "hubspot",
        "parameters": {
            "operation": "list",
            "object_type": "contacts",
            "limit": 5,
        },
        "credentials": {},
    }
    if node_overrides:
        node.update(node_overrides)
    nodes = [
        {"id": "trigger", "type": "manual_trigger", "parameters": {}},
        node,
    ]
    if extra_nodes:
        nodes.extend(extra_nodes)
    return {
        "id": workflow_id,
        "name": "Connector version test",
        "nodes": nodes,
        "connections": [{"source": "trigger", "target": "hubspot_node"}],
        "settings": {},
    }


def _create_hubspot_workflow(client, token: str, workflow_id: str | None = None) -> tuple[dict, dict]:
    workflow_id = workflow_id or f"wf_ver_{uuid.uuid4().hex[:8]}"
    resp = client.post(
        "/api/workflows",
        json=_workflow_payload(workflow_id),
        headers=auth_headers(token),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["data"], resp.json()


def _definition_for_version(version: str, *, remove_operations: list[str] | None = None, breaking_metadata: bool = False) -> dict:
    from app.connectors import ensure_builtin_connectors, get_registry

    ensure_builtin_connectors()
    registry = get_registry()
    definition = registry.get_definition("hubspot")
    assert definition is not None
    data = definition.model_dump(mode="json")
    data["connector_version"] = version
    for op in (data.get("operations") or {}).values():
        op["connector_version"] = version
    for trigger in (data.get("triggers") or {}).values():
        trigger["connector_version"] = version
    if remove_operations:
        for op_key in remove_operations:
            data["operations"].pop(op_key, None)
    return data


def _publish(
    client,
    token: str,
    version: str,
    *,
    definition: dict | None = None,
    metadata: dict | None = None,
    source: dict | None = None,
    implementation: str | None = None,
) -> dict:
    body: dict = {
        "version": version,
        "definition": definition if definition is not None else _definition_for_version(version),
        "metadata": metadata or {},
    }
    if source is not None:
        body["source"] = source
    if implementation is not None:
        body["implementation"] = implementation
    resp = client.post(
        "/api/connectors/hubspot/releases",
        json=body,
        headers=auth_headers(token),
    )
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["data"]


def _process_upgrade(upgrade_id: str) -> str:
    from app.services.connector_upgrades import run_upgrade_request

    return asyncio.run(run_upgrade_request(upgrade_id))


def _release_metadata(version: str, **overrides) -> dict:
    data = {
        "summary": f"Release {version}",
        "changelog": f"Changes in {version}.",
        "features": ["New capability"],
        "bug_fixes": ["Fixed a bug"],
        "security_fixes": [],
        "breaking_changes": [],
        "compatibility": {"backward_compatible": True, "minimum_platform_version": "1.6.0"},
        "migrations": [],
        "release_date": datetime.now(UTC).isoformat(),
    }
    data.update(overrides)
    return data


def _setup_user_and_workflow(client) -> tuple[dict, dict]:
    user = register(client)
    headers = auth_headers(user["token"])
    workflow, _ = _create_hubspot_workflow(client, user["token"])
    return user, headers


def _disable_auto_updates(monkeypatch) -> None:
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "connector_auto_update_enabled", False)


# ---------------------------------------------------------------------------
# Release catalog
# ---------------------------------------------------------------------------


def test_release_publish_is_superadmin_only_immutable_and_semver_validated(client):
    user = register(client)
    headers = auth_headers(user["token"])
    # Non-superadmin cannot publish.
    resp = client.post(
        "/api/connectors/hubspot/releases",
        json={"version": "9.9.9", "definition": _definition_for_version("9.9.9")},
        headers=headers,
    )
    assert resp.status_code == 403

    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    admin_headers = auth_headers(admin["token"])

    # Invalid semver rejected.
    bad = client.post(
        "/api/connectors/hubspot/releases",
        json={"version": "1.1", "definition": _definition_for_version("1.1.0")},
        headers=admin_headers,
    )
    assert bad.status_code == 422

    first = _publish(client, admin["token"], "1.1.0", metadata=_release_metadata("1.1.0"))
    assert first["version"] == "1.1.0"
    assert first["status"] == "active"
    assert first["summary"] == "Release 1.1.0"
    assert first["features"] == ["New capability"]
    assert first["content_sha256"]

    # Republishing identical immutable content is idempotent.
    same = client.post(
        "/api/connectors/hubspot/releases",
        json={
            "version": "1.1.0",
            "definition": _definition_for_version("1.1.0"),
            "metadata": _release_metadata("1.1.0"),
        },
        headers=admin_headers,
    )
    assert same.status_code in (200, 201)
    assert same.json()["data"]["content_sha256"] == first["content_sha256"]

    # Same version with different content is rejected (immutable).
    changed = _definition_for_version("1.1.0")
    changed["description"] = "Silently changed"
    conflict = client.post(
        "/api/connectors/hubspot/releases",
        json={
            "version": "1.1.0",
            "definition": changed,
            "metadata": _release_metadata("1.1.0"),
        },
        headers=admin_headers,
    )
    assert conflict.status_code == 409

    # Release history is readable by any authenticated user.
    history = client.get(
        "/api/connectors/hubspot/releases", headers=headers
    ).json()["data"]["releases"]
    assert any(row["version"] == "1.1.0" for row in history)


def test_release_catalog_is_visible_to_every_authenticated_user(client):
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    _publish(client, admin["token"], "9.0.0", metadata=_release_metadata("9.0.0"))

    user = register(client)
    headers = auth_headers(user["token"])

    denied = client.get("/api/connector-installations/catalog")
    assert denied.status_code == 401

    resp = client.get("/api/connector-installations/catalog", headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["count"] == len(data["connectors"])
    assert data["count"] >= 300
    by_key = {row["connector_key"]: row for row in data["connectors"]}
    assert "salesforce" in by_key and "hubspot" in by_key
    hubspot = by_key["hubspot"]
    assert hubspot["latest_version"] == "9.0.0"
    assert hubspot["latest_release"] is not None
    assert hubspot["latest_release"]["version"] == "9.0.0"
    assert hubspot["latest_release"]["summary"] == "Release 9.0.0"
    assert hubspot["release_count"] >= 1
    assert by_key["salesforce"]["latest_version"] == "1.2.1"


def test_release_integrity_tampering_is_detected_and_refused(client):
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    _publish(client, admin["token"], "1.1.0", metadata=_release_metadata("1.1.0"))
    db = get_session()
    try:
        row = db.query(ConnectorRelease).filter_by(connector_key="hubspot", version="1.1.0").one()
        row.definition_json = {**row.definition_json, "description": "tampered"}
        db.commit()
    finally:
        db.close()
    from app.services.connector_releases import load_release_instance, release_integrity_ok

    db = get_session()
    try:
        row = db.query(ConnectorRelease).filter_by(connector_key="hubspot", version="1.1.0").one()
        assert release_integrity_ok(row) is False
        assert load_release_instance(db, "hubspot", "1.1.0") is False
    finally:
        db.close()


def test_release_lifecycle_deprecation_eol_and_yank(client, monkeypatch):
    _disable_auto_updates(monkeypatch)
    user, headers = _setup_user_and_workflow(client)
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    _publish(client, admin["token"], "1.1.0", metadata=_release_metadata("1.1.0"))

    # Deprecate and mark EOL on 1.1.0.
    resp = client.patch(
        "/api/connectors/hubspot/releases/1.1.0/lifecycle",
        json={
            "status": "eol",
            "deprecated_at": (datetime.now(UTC) - timedelta(days=2)).isoformat(),
            "eol_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
            "message": "Upgrade to a supported version.",
        },
        headers=auth_headers(admin["token"]),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["is_end_of_life"] is True
    assert data["deprecation_message"] == "Upgrade to a supported version."

    # Non-active target cannot be selected for upgrade.
    installation = client.get(
        "/api/connector-installations/hubspot", headers=headers
    ).json()["data"]
    upgrade = client.post(
        "/api/connector-installations/hubspot/upgrade",
        json={"target_version": "1.1.0"},
        headers=headers,
    )
    assert upgrade.status_code == 422
    assert installation["current_version"] == "1.0.2"

    # Reactivating restores eligibility.
    react = client.patch(
        "/api/connectors/hubspot/releases/1.1.0/lifecycle",
        json={"status": "active"},
        headers=auth_headers(admin["token"]),
    )
    assert react.status_code == 200
    assert react.json()["data"]["status"] == "active"


# ---------------------------------------------------------------------------
# Opt-in update detection and workflow pinning
# ---------------------------------------------------------------------------


def test_publish_release_auto_upgrades_safe_installations_and_workflows(client):
    from app.models import AuditEvent

    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user, headers = _setup_user_and_workflow(client)

    listing = client.get("/api/connector-installations", headers=headers).json()["data"]
    assert listing["workspace_id"] == _user_workspace_id(user["user"]["id"])
    assert listing["update_count"] == 0
    item = next(row for row in listing["items"] if row["connector_key"] == "hubspot")
    assert item["current_version"] == "1.0.2"
    assert item["update_available"] is False
    assert item["workflow_count"] == 1

    # A personal default pinned to the old version must be advanced once the
    # shared installation is automatically upgraded.
    pref = client.put(
        "/api/connector-installations/hubspot/preference",
        json={"version": "1.0.2"},
        headers=headers,
    )
    assert pref.status_code == 200, pref.text

    publish_payload = {
        "version": "1.1.0",
        "definition": _definition_for_version("1.1.0"),
        "metadata": _release_metadata("1.1.0"),
    }
    published = client.post(
        "/api/connectors/hubspot/releases",
        json=publish_payload,
        headers=auth_headers(admin["token"]),
    )
    assert published.status_code == 201, published.text
    meta = published.json()["meta"]
    assert meta["created"] is True
    assert meta["auto_update"]["queued"] == 1

    listing = client.get("/api/connector-installations", headers=headers).json()["data"]
    assert listing["update_count"] == 1
    item = next(row for row in listing["items"] if row["connector_key"] == "hubspot")
    assert item["current_version"] == "1.0.2"
    assert item["latest_version"] == "1.1.0"
    assert item["active_upgrade"] is not None
    assert item["active_upgrade"]["status"] == "queued"
    upgrade_id = item["active_upgrade"]["id"]

    db = get_session()
    try:
        request = db.get(ConnectorUpgradeRequest, upgrade_id)
        assert request.requested_by is None
        assert request.migrate_workflows is True
        assert request.to_version == "1.1.0"
        assert request.idempotency_key == f"auto:hubspot:1.1.0:{item['id']}"
    finally:
        db.close()

    # Replaying the identical immutable publish must not duplicate work.
    replay = client.post(
        "/api/connectors/hubspot/releases",
        json=publish_payload,
        headers=auth_headers(admin["token"]),
    )
    assert replay.status_code in (200, 201), replay.text
    assert replay.json()["meta"]["created"] is False
    db = get_session()
    try:
        assert (
            db.query(ConnectorUpgradeRequest)
            .filter_by(installation_id=item["id"])
            .count()
            == 1
        )
    finally:
        db.close()

    # While the queued upgrade is pending, workflow pins remain on the old
    # version. A user's "remain" preference does not cancel the already
    # queued automatic update, and is cleared after successful activation.
    workflow_id = item["affected_workflow_ids"][0]
    wf = client.get(f"/api/workflows/{workflow_id}", headers=headers).json()["data"]
    hs_node = next(node for node in wf["nodes"] if node["type"] == "hubspot")
    assert hs_node["connector_version"] == "1.0.2"
    assert wf["version"] == 1
    remain = client.post(
        "/api/connector-installations/hubspot/remain",
        json={"target_version": "1.1.0", "note": "Wait for Q1 change window."},
        headers=headers,
    )
    assert remain.status_code == 200, remain.text

    assert _process_upgrade(upgrade_id) == "success"
    installation = client.get(
        "/api/connector-installations/hubspot", headers=headers
    ).json()["data"]
    assert installation["current_version"] == "1.1.0"
    assert installation["previous_version"] == "1.0.2"
    assert installation["update_available"] is False
    assert installation["user_update_available"] is False
    assert installation["user_preferred_version"] == "1.1.0"
    assert installation["update_deferred"] is False
    assert installation["decision"] is None
    assert installation["migrations"][0]["from_version"] == "1.0.2"
    assert installation["migrations"][0]["to_version"] == "1.1.0"
    auth_step = next(step for step in installation["upgrades"][0]["steps"] if step["key"] == "authorize")
    assert auth_step["detail"]["authorized_system"] is True
    assert auth_step["detail"]["authorized_user"] is None

    wf = client.get(f"/api/workflows/{workflow_id}", headers=headers).json()["data"]
    hs_node = next(node for node in wf["nodes"] if node["type"] == "hubspot")
    assert hs_node["connector_version"] == "1.1.0"
    assert wf["version"] == 2
    updates = client.get(
        "/api/connector-installations?updates_only=true", headers=headers
    ).json()["data"]
    assert updates["update_count"] == 0

    db = get_session()
    try:
        actions = {
            row.action
            for row in db.query(AuditEvent)
            .filter(AuditEvent.action.like("connector.%"))
            .all()
        }
        assert "connector.auto_update_propagated" in actions
        assert "connector.upgrade_requested" in actions
        assert "connector.upgrade_completed" in actions
    finally:
        db.close()

    # Re-running propagation after completion is a no-op.
    from app.services.connector_auto_updates import propagate_release

    db = get_session()
    try:
        stats = propagate_release(db, "hubspot", "1.1.0")
    finally:
        db.close()
    assert stats["queued"] == 0
    assert stats["already_current"] == 1


def test_release_published_while_upgrade_is_active_propagates_after_completion(client):
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user = register(client)
    headers = auth_headers(user["token"])
    workflow, _ = _create_hubspot_workflow(client, user["token"])
    workflow_id = workflow["id"]

    first = client.post(
        "/api/connectors/hubspot/releases",
        json={
            "version": "1.1.0",
            "definition": _definition_for_version("1.1.0"),
            "metadata": _release_metadata("1.1.0"),
        },
        headers=auth_headers(admin["token"]),
    )
    assert first.status_code == 201, first.text
    assert first.json()["meta"]["auto_update"]["queued"] == 1

    # Publishing another release while the first upgrade is queued must not
    # create a second active upgrade request for the same installation.
    second = client.post(
        "/api/connectors/hubspot/releases",
        json={
            "version": "1.2.0",
            "definition": _definition_for_version("1.2.0"),
            "metadata": _release_metadata("1.2.0"),
        },
        headers=auth_headers(admin["token"]),
    )
    assert second.status_code == 201, second.text
    second_auto = second.json()["meta"]["auto_update"]
    assert second_auto["queued"] == 0
    assert second_auto["in_progress"] == 1

    installation = client.get(
        "/api/connector-installations/hubspot", headers=headers
    ).json()["data"]
    first_upgrade_id = installation["active_upgrade"]["id"]
    assert installation["active_upgrade"]["to_version"] == "1.1.0"

    assert _process_upgrade(first_upgrade_id) == "success"
    installation = client.get(
        "/api/connector-installations/hubspot", headers=headers
    ).json()["data"]
    assert installation["current_version"] == "1.1.0"
    assert installation["active_upgrade"] is not None
    assert installation["active_upgrade"]["to_version"] == "1.2.0"
    second_upgrade_id = installation["active_upgrade"]["id"]
    assert second_upgrade_id != first_upgrade_id

    assert _process_upgrade(second_upgrade_id) == "success"
    installation = client.get(
        "/api/connector-installations/hubspot", headers=headers
    ).json()["data"]
    assert installation["current_version"] == "1.2.0"
    assert installation["update_available"] is False
    assert installation["active_upgrade"] is None
    wf = client.get(f"/api/workflows/{workflow_id}", headers=headers).json()["data"]
    hs_node = next(node for node in wf["nodes"] if node["type"] == "hubspot")
    assert hs_node["connector_version"] == "1.2.0"


def test_auto_update_skips_breaking_release_and_keeps_manual_notification(client):
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user, headers = _setup_user_and_workflow(client)
    breaking_definition = _definition_for_version("2.0.0", remove_operations=["list"])
    breaking_metadata = _release_metadata(
        "2.0.0",
        breaking_changes=[{"title": "Removed list", "description": "Use search."}],
        compatibility={"backward_compatible": False},
    )
    resp = client.post(
        "/api/connectors/hubspot/releases",
        json={
            "version": "2.0.0",
            "definition": breaking_definition,
            "metadata": breaking_metadata,
        },
        headers=auth_headers(admin["token"]),
    )
    assert resp.status_code == 201, resp.text
    auto = resp.json()["meta"]["auto_update"]
    assert auto["queued"] == 0
    assert auto["blocked"] == 1
    assert auto["blocked_reasons"] == {"breaking_change_requires_review": 1}

    listing = client.get("/api/connector-installations", headers=headers).json()["data"]
    assert listing["update_count"] == 1
    item = next(row for row in listing["items"] if row["connector_key"] == "hubspot")
    assert item["current_version"] == "1.0.2"
    assert item["active_upgrade"] is None
    assert item["update_available"] is True

    # The skipped automatic update remains deferrable until a newer target
    # appears, which must surface a fresh manual notification.
    remain = client.post(
        "/api/connector-installations/hubspot/remain",
        json={"target_version": "2.0.0", "note": "Needs manual migration review."},
        headers=headers,
    )
    assert remain.status_code == 200, remain.text
    assert remain.json()["data"]["installation"]["update_deferred"] is True
    assert (
        client.get(
            "/api/connector-installations?updates_only=true", headers=headers
        ).json()["data"]["update_count"]
        == 0
    )
    newer = client.post(
        "/api/connectors/hubspot/releases",
        json={
            "version": "2.0.1",
            "definition": _definition_for_version("2.0.1", remove_operations=["list"]),
            "metadata": {
                **_release_metadata(
                    "2.0.1",
                    breaking_changes=[{"title": "Removed list", "description": "Use search."}],
                ),
                "compatibility": {"backward_compatible": False},
            },
        },
        headers=auth_headers(admin["token"]),
    )
    assert newer.status_code == 201, newer.text
    assert newer.json()["meta"]["auto_update"]["blocked"] == 1
    updates = client.get(
        "/api/connector-installations?updates_only=true", headers=headers
    ).json()["data"]
    assert updates["update_count"] == 1
    assert updates["items"][0]["latest_version"] == "2.0.1"
    assert updates["items"][0]["current_version"] == "1.0.2"
    assert updates["items"][0]["active_upgrade"] is None


def test_auto_update_skips_incompatible_workflow_migration(client):
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user, headers = _setup_user_and_workflow(client)
    target_definition = _definition_for_version("1.1.0")
    list_schema = target_definition["operations"]["list"].setdefault(
        "input_schema", {"type": "object", "properties": {}}
    )
    list_schema.setdefault("properties", {})["safe_optional_note"] = {
        "type": "string",
        "title": "Optional note",
    }
    resp = client.post(
        "/api/connectors/hubspot/releases",
        json={
            "version": "1.1.0",
            "definition": target_definition,
            "metadata": _release_metadata(
                "1.1.0",
                migrations=[
                    {
                        "id": "broken_operation_rename",
                        "description": "Intentionally incompatible test migration",
                        "rules": [
                            {
                                "type": "rename_operation",
                                "from": "list",
                                "to": "missing_operation",
                            }
                        ],
                    }
                ],
            ),
        },
        headers=auth_headers(admin["token"]),
    )
    assert resp.status_code == 201, resp.text
    auto = resp.json()["meta"]["auto_update"]
    assert auto["queued"] == 0
    assert auto["blocked"] == 1
    assert auto["blocked_reasons"] == {"workflow_incompatible": 1}
    listing = client.get("/api/connector-installations", headers=headers).json()["data"]
    item = next(row for row in listing["items"] if row["connector_key"] == "hubspot")
    assert item["current_version"] == "1.0.2"
    assert item["active_upgrade"] is None
    assert item["update_available"] is True


def test_auto_update_skips_workflow_with_missing_credential(client):
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user = register(client)
    headers = auth_headers(user["token"])
    workflow, _ = _create_hubspot_workflow(client, user["token"])
    db = get_session()
    try:
        record = db.get(WorkflowRecord, workflow["id"])
        data = copy.deepcopy(record.data)
        for node in data["nodes"]:
            if node.get("type") == "hubspot":
                node["credentials"] = {"hubspot": "cred_missing_auto_update"}
        record.data = data
        db.commit()
    finally:
        db.close()
    resp = client.post(
        "/api/connectors/hubspot/releases",
        json={
            "version": "1.1.0",
            "definition": _definition_for_version("1.1.0"),
            "metadata": _release_metadata("1.1.0"),
        },
        headers=auth_headers(admin["token"]),
    )
    assert resp.status_code == 201, resp.text
    auto = resp.json()["meta"]["auto_update"]
    assert auto["queued"] == 0
    assert auto["blocked"] == 1
    assert auto["blocked_reasons"] == {"credential_validation_failed": 1}
    listing = client.get("/api/connector-installations", headers=headers).json()["data"]
    item = next(row for row in listing["items"] if row["connector_key"] == "hubspot")
    assert item["current_version"] == "1.0.2"
    assert item["active_upgrade"] is None
    assert item["update_available"] is True


def test_publish_pipeline_propagates_new_release_to_installations(client, tmp_path, monkeypatch):
    from app.connectors.versioning.diff import parse_definition
    from app.scripts import publish_releases

    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user, headers = _setup_user_and_workflow(client)
    metadata_dir = tmp_path / "connectors"
    (metadata_dir / "hubspot").mkdir(parents=True)
    (metadata_dir / "hubspot" / "1.1.0.json").write_text(
        json.dumps(
            {
                "connector_key": "hubspot",
                "version": "1.1.0",
                **_release_metadata("1.1.0"),
            }
        ),
        encoding="utf-8",
    )
    parsed = parse_definition(_definition_for_version("1.1.0"))

    class _FakeRegistry:
        def list_definitions(self):
            return [parsed]

        def get(self, connector_key):
            return None

    monkeypatch.setattr(publish_releases, "ensure_builtin_connectors", lambda: None)
    monkeypatch.setattr(publish_releases, "get_registry", lambda: _FakeRegistry())
    db = get_session()
    try:
        stats = publish_releases.publish_pending(
            db,
            metadata_dir=metadata_dir,
            keys={"hubspot"},
            require_metadata=True,
        )
    finally:
        db.close()
    assert stats == {
        "published": 1,
        "unchanged": 0,
        "baselines": 0,
        "skipped": 0,
        "errors": 0,
    }
    listing = client.get("/api/connector-installations", headers=headers).json()["data"]
    item = next(row for row in listing["items"] if row["connector_key"] == "hubspot")
    assert item["current_version"] == "1.0.2"
    assert item["active_upgrade"] is not None
    assert item["active_upgrade"]["status"] == "queued"
    db = get_session()
    try:
        request = db.get(ConnectorUpgradeRequest, item["active_upgrade"]["id"])
        assert request.requested_by is None
        assert request.from_version == "1.0.2"
        assert request.to_version == "1.1.0"
        assert request.migrate_workflows is True
    finally:
        db.close()


def test_auto_upgrade_system_actor_still_enforces_active_organization(client):
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user, headers = _setup_user_and_workflow(client)
    _publish(client, admin["token"], "1.1.0", metadata=_release_metadata("1.1.0"))
    installation = client.get(
        "/api/connector-installations/hubspot", headers=headers
    ).json()["data"]
    upgrade_id = installation["active_upgrade"]["id"]
    db = get_session()
    try:
        org = db.get(Organization, installation["organization_id"])
        org.is_active = False
        db.commit()
    finally:
        db.close()
    assert _process_upgrade(upgrade_id) == "failed"
    detail = client.get(f"/api/connector-upgrades/{upgrade_id}", headers=headers).json()["data"]
    assert detail["status"] == "failed"
    assert detail["error"]["code"] == "AUTHORIZATION_FAILED"
    installation = client.get(
        "/api/connector-installations/hubspot", headers=headers
    ).json()["data"]
    assert installation["current_version"] == "1.0.2"


def test_unrelated_connectors_are_unaffected_by_a_release(client):
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user = register(client)
    headers = auth_headers(user["token"])
    workflow = {
        "id": f"wf_github_{uuid.uuid4().hex[:8]}",
        "name": "GitHub flow",
        "nodes": [
            {"id": "trigger", "type": "manual_trigger", "parameters": {}},
            {
                "id": "github_node",
                "type": "github",
                "parameters": {"operation": "get_repo", "owner": "acme", "repo": "demo"},
                "credentials": {},
            },
        ],
        "connections": [{"source": "trigger", "target": "github_node"}],
        "settings": {},
    }
    resp = client.post("/api/workflows", json=workflow, headers=headers)
    assert resp.status_code == 201, resp.text
    _publish(client, admin["token"], "1.1.0", metadata=_release_metadata("1.1.0"))
    listing = client.get("/api/connector-installations", headers=headers).json()["data"]
    github = next(row for row in listing["items"] if row["connector_key"] == "github")
    assert github["current_version"] == "1.0.0"
    assert github["update_available"] is False
    assert listing["update_count"] == 0


# ---------------------------------------------------------------------------
# Upgrade lifecycle
# ---------------------------------------------------------------------------


def test_user_approved_upgrade_is_idempotent_async_and_rollbackable(client, monkeypatch):
    from app.queue.db_queue import DbJobQueue
    from app.queue.worker import QueueWorker

    _disable_auto_updates(monkeypatch)
    queue = DbJobQueue()
    monkeypatch.setattr("app.queue.get_queue", lambda: queue)
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user, headers = _setup_user_and_workflow(client)
    _publish(client, admin["token"], "1.1.0", metadata=_release_metadata("1.1.0"))

    preview = client.post(
        "/api/connector-installations/hubspot/upgrade/preview",
        json={"target_version": "1.1.0", "migrate_workflows": False},
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    pdata = preview.json()["data"]
    assert pdata["migratable"] is True
    assert pdata["requires_acknowledgement"] is False
    assert pdata["summary"]["affected_workflow_count"] == 1
    assert pdata["target_release"]["features"] == ["New capability"]

    upgrade_body = {
        "target_version": "1.1.0",
        "migrate_workflows": False,
        "idempotency_key": "upgrade-hubspot-1.1.0",
    }
    resp = client.post(
        "/api/connector-installations/hubspot/upgrade",
        json=upgrade_body,
        headers=headers,
    )
    assert resp.status_code == 202, resp.text
    created = resp.json()["data"]
    upgrade_id = created["id"]
    assert created["status"] == "queued"
    assert created["active"] is True

    # Idempotent replay returns the same request.
    replay = client.post(
        "/api/connector-installations/hubspot/upgrade",
        json=upgrade_body,
        headers=headers,
    )
    assert replay.status_code == 200
    assert replay.json()["data"]["id"] == upgrade_id

    # Duplicate concurrent request with a different key is rejected.
    duplicate = client.post(
        "/api/connector-installations/hubspot/upgrade",
        json={"target_version": "1.1.0", "idempotency_key": "another-key"},
        headers=headers,
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "CONNECTOR_UPGRADE_IN_PROGRESS"

    # The durable job was enqueued in the jobs table and carries the job type.
    db = get_session()
    try:
        job = db.query(Job).filter(Job.execution_id.like(f"connector-upgrade:{upgrade_id}%")).one()
        assert job.payload["_job_type"] == "connector_upgrade"
        assert job.payload["upgrade_id"] == upgrade_id
    finally:
        db.close()

    worker = QueueWorker(queue=queue, event_sink=lambda event: None)
    assert asyncio.run(worker.consume_once()) is True

    status = client.get(f"/api/connector-upgrades/{upgrade_id}", headers=headers)
    assert status.status_code == 200, status.text
    sdata = status.json()["data"]
    assert sdata["status"] == "completed"
    assert sdata["progress"] == 100
    assert len(sdata["steps"]) == 12
    assert all(step["status"] == "completed" for step in sdata["steps"])
    assert [step["key"] for step in sdata["steps"]] == [
        "initialize",
        "authorize",
        "dependencies",
        "workflow_impact",
        "configuration",
        "credentials",
        "snapshot",
        "migrate",
        "health",
        "activate",
        "verify",
        "notify",
    ]

    installation = client.get(
        "/api/connector-installations/hubspot", headers=headers
    ).json()["data"]
    assert installation["current_version"] == "1.1.0"
    assert installation["previous_version"] == "1.0.2"
    assert installation["update_available"] is False
    assert installation["migrations"], "migration history should be recorded"
    assert installation["migrations"][0]["from_version"] == "1.0.2"
    assert installation["migrations"][0]["to_version"] == "1.1.0"

    # Workflow pins are untouched when migrate_workflows is false.
    workflow_id = installation["workflows"][0]["id"]
    wf = client.get(f"/api/workflows/{workflow_id}", headers=headers).json()["data"]
    hs_node = next(node for node in wf["nodes"] if node["type"] == "hubspot")
    assert hs_node["connector_version"] == "1.0.2"
    assert wf["version"] == 1

    # Manual rollback to the previous compatible version.
    rollback = client.post(
        "/api/connector-installations/hubspot/rollback",
        json={"target_version": "1.0.2", "restore_snapshot": True},
        headers=headers,
    )
    assert rollback.status_code == 200, rollback.text
    rb = rollback.json()["data"]
    assert rb["installation"]["current_version"] == "1.0.2"
    assert rb["installation"]["previous_version"] == "1.1.0"
    assert rb["rollback"]["to_version"] == "1.0.2"
    assert rb["rollback"]["automatic"] is False
    rollbacks = client.get(
        "/api/connector-installations/hubspot/rollbacks", headers=headers
    ).json()["data"]
    assert any(row["id"] == rb["rollback"]["id"] for row in rollbacks)


def test_selective_workflow_migration_leaves_incompatible_workflow_pinned(client):
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user, headers = _setup_user_and_workflow(client)
    # Second workflow uses an operation that remains compatible in 2.0.0.
    compatible_payload = _workflow_payload(
        f"wf_search_{uuid.uuid4().hex[:8]}",
        node_overrides={"parameters": {"operation": "search", "object_type": "contacts", "limit": 5}},
    )
    compatible_payload["nodes"][1]["id"] = "hubspot_search"
    compatible_payload["connections"] = [{"source": "trigger", "target": "hubspot_search"}]
    compat_resp = client.post("/api/workflows", json=compatible_payload, headers=headers)
    assert compat_resp.status_code == 201, compat_resp.text
    compat_id = compat_resp.json()["data"]["id"]

    installation_before = client.get(
        "/api/connector-installations/hubspot", headers=headers
    ).json()["data"]
    assert installation_before["workflow_count"] == 2
    list_workflow = next(
        wf for wf in installation_before["workflows"] if wf["id"] != compat_id
    )

    _publish(
        client,
        admin["token"],
        "2.0.0",
        definition=_definition_for_version("2.0.0", remove_operations=["list"]),
        metadata=_release_metadata(
            "2.0.0",
            breaking_changes=[{"title": "Removed list", "description": "Use search."}],
            compatibility={"backward_compatible": False},
        ),
    )
    preview = client.post(
        "/api/connector-installations/hubspot/upgrade/preview",
        json={
            "target_version": "2.0.0",
            "migrate_workflows": True,
            "workflow_ids": [compat_id],
        },
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    pdata = preview.json()["data"]
    assert pdata["migratable"] is True
    assert pdata["selected_blocked_workflow_count"] == 0
    assert pdata["summary"]["workflow_count"] == 2
    assert pdata["summary"]["blocked_workflow_count"] == 1
    assert {impact["workflow_id"] for impact in pdata["workflow_impacts"]} == {
        compat_id,
        list_workflow["id"],
    }

    started = client.post(
        "/api/connector-installations/hubspot/upgrade",
        json={
            "target_version": "2.0.0",
            "migrate_workflows": True,
            "workflow_ids": [compat_id],
            "acknowledge_breaking_changes": True,
        },
        headers=headers,
    )
    assert started.status_code == 202, started.text
    upgrade_id = started.json()["data"]["id"]
    assert _process_upgrade(upgrade_id) == "success"
    installation = client.get(
        "/api/connector-installations/hubspot", headers=headers
    ).json()["data"]
    assert installation["current_version"] == "2.0.0"

    compat_wf = client.get(f"/api/workflows/{compat_id}", headers=headers).json()["data"]
    compat_node = next(n for n in compat_wf["nodes"] if n["type"] == "hubspot")
    assert compat_node["connector_version"] == "2.0.0"
    assert compat_wf["version"] == 2

    blocked_wf = client.get(
        f"/api/workflows/{list_workflow['id']}", headers=headers
    ).json()["data"]
    blocked_node = next(n for n in blocked_wf["nodes"] if n["type"] == "hubspot")
    assert blocked_node["connector_version"] == "1.0.2"
    assert blocked_node["parameters"]["operation"] == "list"
    assert blocked_wf["version"] == 1


def test_breaking_change_requires_explicit_review_and_blocks_incompatible_migration(client):
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user, headers = _setup_user_and_workflow(client)
    # Release removes the 'list' operation and declares a breaking change.
    _publish(
        client,
        admin["token"],
        "2.0.0",
        definition=_definition_for_version("2.0.0", remove_operations=["list"]),
        metadata=_release_metadata(
            "2.0.0",
            breaking_changes=[{"title": "Removed list", "description": "Use search instead."}],
            compatibility={"backward_compatible": False},
        ),
    )

    preview = client.post(
        "/api/connector-installations/hubspot/upgrade/preview",
        json={"target_version": "2.0.0", "migrate_workflows": True},
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    pdata = preview.json()["data"]
    assert pdata["requires_acknowledgement"] is True
    assert pdata["migratable"] is False
    assert pdata["removed_operations"] == ["list"]
    assert pdata["workflow_impacts"][0]["status"] == "blocked"
    issue_codes = {
        issue["code"]
        for node in pdata["workflow_impacts"][0]["node_impacts"]
        for issue in node["issues"]
    }
    assert "operation_removed" in issue_codes

    # Without acknowledgement the upgrade is rejected.
    no_ack = client.post(
        "/api/connector-installations/hubspot/upgrade",
        json={"target_version": "2.0.0", "acknowledge_breaking_changes": False},
        headers=headers,
    )
    assert no_ack.status_code == 409
    assert no_ack.json()["detail"]["code"] == "CONNECTOR_BREAKING_CHANGE_REVIEW_REQUIRED"

    # Incompatible workflow migration is rejected even with acknowledgement.
    bad_migration = client.post(
        "/api/connector-installations/hubspot/upgrade",
        json={
            "target_version": "2.0.0",
            "migrate_workflows": True,
            "acknowledge_breaking_changes": True,
        },
        headers=headers,
    )
    assert bad_migration.status_code == 422

    # Installation-only upgrade with explicit acknowledgement succeeds while
    # the existing workflow remains pinned to the old version.
    started = client.post(
        "/api/connector-installations/hubspot/upgrade",
        json={"target_version": "2.0.0", "acknowledge_breaking_changes": True},
        headers=headers,
    )
    assert started.status_code == 202, started.text
    upgrade_id = started.json()["data"]["id"]
    assert _process_upgrade(upgrade_id) == "success"
    installation = client.get(
        "/api/connector-installations/hubspot", headers=headers
    ).json()["data"]
    assert installation["current_version"] == "2.0.0"
    wf_id = installation["workflows"][0]["id"]
    wf = client.get(f"/api/workflows/{wf_id}", headers=headers).json()["data"]
    node = next(n for n in wf["nodes"] if n["type"] == "hubspot")
    assert node["connector_version"] == "1.0.2"


def test_version_specific_migration_updates_workflows_atomically_and_rollback_restores(client):
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user, headers = _setup_user_and_workflow(client)
    definition = _definition_for_version("1.1.0")
    # Move a parameter name in the new operation schema (limit -> page_size)
    # and provide a declarative migration rule for it.
    ops = definition["operations"]
    list_op = ops["list"]
    props = list_op["input_schema"]["properties"]
    if "limit" in props:
        props["page_size"] = props.pop("limit")
    list_op["input_schema"]["properties"] = props
    if "limit" in (list_op["input_schema"].get("required") or []):
        list_op["input_schema"]["required"] = [
            "page_size" if item == "limit" else item
            for item in list_op["input_schema"]["required"]
        ]
    metadata = _release_metadata(
        "1.1.0",
        migrations=[
            {
                "id": "limit_to_page_size",
                "description": "Rename limit to page_size",
                "reversible": True,
                "external_side_effects": False,
                "rules": [
                    {
                        "type": "rename_parameter",
                        "from": "limit",
                        "to": "page_size",
                        "operation": "list",
                    }
                ],
            }
        ],
    )
    _publish(client, admin["token"], "1.1.0", definition=definition, metadata=metadata)
    preview = client.post(
        "/api/connector-installations/hubspot/upgrade/preview",
        json={"target_version": "1.1.0", "migrate_workflows": True},
        headers=headers,
    ).json()["data"]
    assert preview["migratable"] is True
    node_impact = preview["workflow_impacts"][0]["node_impacts"][0]
    assert "limit_to_page_size" in node_impact["migrations_applied"]
    assert node_impact["changes"] is True

    started = client.post(
        "/api/connector-installations/hubspot/upgrade",
        json={
            "target_version": "1.1.0",
            "migrate_workflows": True,
            "acknowledge_breaking_changes": True,
        },
        headers=headers,
    )
    assert started.status_code == 202, started.text
    upgrade_id = started.json()["data"]["id"]
    assert _process_upgrade(upgrade_id) == "success"
    installation = client.get(
        "/api/connector-installations/hubspot", headers=headers
    ).json()["data"]
    assert installation["current_version"] == "1.1.0"
    wf_id = installation["workflows"][0]["id"]
    wf = client.get(f"/api/workflows/{wf_id}", headers=headers).json()["data"]
    node = next(n for n in wf["nodes"] if n["type"] == "hubspot")
    assert node["connector_version"] == "1.1.0"
    assert node["parameters"]["page_size"] == 5
    assert "limit" not in node["parameters"]
    assert wf["version"] == 2

    upgrade = client.get(f"/api/connector-upgrades/{upgrade_id}", headers=headers).json()["data"]
    assert upgrade["snapshot_summary"]["workflow_count"] == 1
    assert "snapshot_json" not in upgrade

    rollback = client.post(
        "/api/connector-installations/hubspot/rollback",
        json={"target_version": "1.0.2", "restore_snapshot": True},
        headers=headers,
    )
    assert rollback.status_code == 200, rollback.text
    restored = rollback.json()["data"]
    assert restored["rollback"]["restored_configuration"] is True
    assert wf_id in restored["rollback"]["restored_workflows"]
    wf_restored = client.get(f"/api/workflows/{wf_id}", headers=headers).json()["data"]
    node_restored = next(n for n in wf_restored["nodes"] if n["type"] == "hubspot")
    assert node_restored["connector_version"] == "1.0.2"
    assert node_restored["parameters"]["limit"] == 5
    assert "page_size" not in node_restored["parameters"]
    # Restoring uses a new immutable workflow version rather than rewriting history.
    assert wf_restored["version"] == 3


def test_failed_upgrade_keeps_old_version_records_diagnostics_and_can_retry(client, monkeypatch):
    from app.services import connector_upgrades as upgrades_mod

    _disable_auto_updates(monkeypatch)
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user, headers = _setup_user_and_workflow(client)
    _publish(client, admin["token"], "1.1.0", metadata=_release_metadata("1.1.0"))
    original_health = upgrades_mod._check_connector_health

    async def _failing_health(*args, **kwargs):
        raise upgrades_mod.UpgradeFailure(
            "TRANSIENT_HEALTH_FAILURE",
            "Simulated health validation failure.",
            retryable=False,
        )

    monkeypatch.setattr(upgrades_mod, "_check_connector_health", _failing_health)
    started = client.post(
        "/api/connector-installations/hubspot/upgrade",
        json={"target_version": "1.1.0"},
        headers=headers,
    )
    assert started.status_code == 202, started.text
    upgrade_id = started.json()["data"]["id"]
    assert _process_upgrade(upgrade_id) == "failed"
    detail = client.get(f"/api/connector-upgrades/{upgrade_id}", headers=headers).json()["data"]
    assert detail["status"] == "failed"
    assert detail["error"]["code"] == "TRANSIENT_HEALTH_FAILURE"
    assert detail["can_retry"] is True
    failed_step = next(step for step in detail["steps"] if step["key"] == "health")
    assert failed_step["status"] == "failed"
    installation = client.get(
        "/api/connector-installations/hubspot", headers=headers
    ).json()["data"]
    assert installation["current_version"] == "1.0.2"
    assert installation["status"] == "active"
    rollbacks = client.get(
        "/api/connector-installations/hubspot/rollbacks", headers=headers
    ).json()["data"]
    assert any(rb["automatic"] and rb["reason"] == "automatic_recovery" for rb in rollbacks)

    # Restore the real health check (the failure was transient) and retry.
    monkeypatch.setattr(upgrades_mod, "_check_connector_health", original_health)
    retry = client.post(f"/api/connector-upgrades/{upgrade_id}/retry", headers=headers)
    assert retry.status_code == 200, retry.text
    assert retry.json()["data"]["status"] == "queued"
    assert _process_upgrade(upgrade_id) == "success"
    installation = client.get(
        "/api/connector-installations/hubspot", headers=headers
    ).json()["data"]
    assert installation["current_version"] == "1.1.0"


def test_post_activation_verification_failure_triggers_automatic_rollback(client, monkeypatch):
    _disable_auto_updates(monkeypatch)
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user, headers = _setup_user_and_workflow(client)
    _publish(client, admin["token"], "1.1.0", metadata=_release_metadata("1.1.0"))
    started = client.post(
        "/api/connector-installations/hubspot/upgrade",
        json={"target_version": "1.1.0", "migrate_workflows": True},
        headers=headers,
    )
    assert started.status_code == 202, started.text
    upgrade_id = started.json()["data"]["id"]

    original_verify = None
    from app.services import connector_upgrades as upgrades_mod

    original_verify = upgrades_mod._verify_activated_state

    def _failing_verify(db, request, installation):
        # Fail only the post-activation verification, not crash recovery.
        if request.status == "running":
            return {"ok": False, "message": "Simulated post-upgrade verification failure."}
        return original_verify(db, request, installation)

    monkeypatch.setattr(upgrades_mod, "_verify_activated_state", _failing_verify)
    assert _process_upgrade(upgrade_id) == "rolled_back"
    detail = client.get(f"/api/connector-upgrades/{upgrade_id}", headers=headers).json()["data"]
    assert detail["status"] == "rolled_back"
    assert detail["error"]["code"] == "POST_UPGRADE_VERIFICATION_FAILED"
    installation = client.get(
        "/api/connector-installations/hubspot", headers=headers
    ).json()["data"]
    assert installation["current_version"] == "1.0.2"
    rollbacks = client.get(
        "/api/connector-installations/hubspot/rollbacks", headers=headers
    ).json()["data"]
    assert rollbacks[0]["automatic"] is True
    assert rollbacks[0]["reason"] == "post_upgrade_verification_failed"
    assert rollbacks[0]["status"] == "completed"
    rollback_rows = None
    db = get_session()
    try:
        rollback_rows = db.query(ConnectorRollbackHistory).all()
        assert len(rollback_rows) == 1
    finally:
        db.close()


def test_irreversible_migration_external_side_effects_are_recorded(client, monkeypatch):
    _disable_auto_updates(monkeypatch)
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user, headers = _setup_user_and_workflow(client)
    metadata = _release_metadata(
        "1.1.0",
        migrations=[
            {
                "id": "rewrite_remote_ids",
                "description": "Rewrite external ids",
                "reversible": False,
                "external_side_effects": True,
                "rules": [],
            }
        ],
    )
    _publish(client, admin["token"], "1.1.0", metadata=metadata)
    preview = client.post(
        "/api/connector-installations/hubspot/upgrade/preview",
        json={"target_version": "1.1.0", "migrate_workflows": True},
        headers=headers,
    ).json()["data"]
    assert preview["irreversible_actions"][0]["id"] == "rewrite_remote_ids"
    assert preview["external_side_effects"][0]["id"] == "rewrite_remote_ids"
    started = client.post(
        "/api/connector-installations/hubspot/upgrade",
        json={"target_version": "1.1.0", "migrate_workflows": True},
        headers=headers,
    )
    assert started.status_code == 202, started.text
    upgrade_id = started.json()["data"]["id"]
    assert _process_upgrade(upgrade_id) == "success"
    installation = client.get(
        "/api/connector-installations/hubspot", headers=headers
    ).json()["data"]
    history = installation["migrations"][0]
    assert history["irreversible_actions"][0]["id"] == "rewrite_remote_ids"
    assert history["external_side_effects"][0]["id"] == "rewrite_remote_ids"


def test_timeout_is_enforced_and_request_marked_failed(client, monkeypatch):
    _disable_auto_updates(monkeypatch)
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user, headers = _setup_user_and_workflow(client)
    _publish(client, admin["token"], "1.1.0", metadata=_release_metadata("1.1.0"))
    started = client.post(
        "/api/connector-installations/hubspot/upgrade",
        json={"target_version": "1.1.0"},
        headers=headers,
    )
    upgrade_id = started.json()["data"]["id"]
    db = get_session()
    try:
        row = db.get(ConnectorUpgradeRequest, upgrade_id)
        row.timeout_at = datetime.now(UTC) - timedelta(seconds=5)
        db.commit()
    finally:
        db.close()
    assert _process_upgrade(upgrade_id) == "failed"
    detail = client.get(f"/api/connector-upgrades/{upgrade_id}", headers=headers).json()["data"]
    assert detail["error"]["code"] == "UPGRADE_TIMEOUT"
    installation = client.get(
        "/api/connector-installations/hubspot", headers=headers
    ).json()["data"]
    assert installation["current_version"] == "1.0.2"


# ---------------------------------------------------------------------------
# Security, RBAC, tenant isolation, credential preservation
# ---------------------------------------------------------------------------


def test_per_user_default_versions_and_multi_workspace_aggregation(client, monkeypatch):
    _disable_auto_updates(monkeypatch)
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user_a = register(client)
    user_b = register(client)
    headers_a = auth_headers(user_a["token"])
    headers_b = auth_headers(user_b["token"])

    shared_ws_id = f"ws_shared_{uuid.uuid4().hex[:8]}"
    other_ws_id = f"ws_other_{uuid.uuid4().hex[:8]}"
    db = get_session()
    try:
        ua = db.get(User, user_a["user"]["id"])
        ub = db.get(User, user_b["user"]["id"])
        org_a = db.get(Organization, f"org_personal_{ua.id}")
        assert org_a is not None
        db.add(
            Workspace(
                id=shared_ws_id,
                name="Shared Delivery",
                organization_id=org_a.id,
                creator_id=ua.id,
                is_private=True,
            )
        )
        db.flush()
        db.add(
            WorkspaceMember(
                workspace_id=shared_ws_id, user_id=ua.id, role="admin", permission="edit"
            )
        )
        db.add(
            WorkspaceMember(
                workspace_id=shared_ws_id, user_id=ub.id, role="editor", permission="edit"
            )
        )
        org_b = db.get(Organization, f"org_personal_{ub.id}")
        assert org_b is not None
        db.add(
            Workspace(
                id=other_ws_id,
                name="B Personal Delivery",
                organization_id=org_b.id,
                creator_id=ub.id,
                is_private=True,
            )
        )
        db.commit()
    finally:
        db.close()

    # A creates the first workflow in the shared workspace at the baseline.
    wf_a1 = _workflow_payload(f"wf_a1_{uuid.uuid4().hex[:8]}")
    wf_a1["workspace_id"] = shared_ws_id
    resp = client.post("/api/workflows", json=wf_a1, headers=headers_a)
    assert resp.status_code == 201, resp.text
    assert resp.json()["data"]["nodes"][1]["connector_version"] == "1.0.2"

    _publish(client, admin["token"], "1.1.0", metadata=_release_metadata("1.1.0"))

    # B chooses 1.1.0 personally; workspace installation stays on 1.0.2.
    pref = client.put(
        "/api/connector-installations/hubspot/preference",
        json={"version": "1.1.0"},
        headers=headers_b,
        params={"workspace_id": shared_ws_id},
    )
    assert pref.status_code == 200, pref.text
    assert pref.json()["data"]["installation"]["current_version"] == "1.0.2"
    assert pref.json()["data"]["installation"]["user_preferred_version"] == "1.1.0"
    assert pref.json()["data"]["installation"]["effective_user_version"] == "1.1.0"

    wf_b1 = _workflow_payload(f"wf_b1_{uuid.uuid4().hex[:8]}")
    wf_b1["workspace_id"] = shared_ws_id
    resp_b = client.post("/api/workflows", json=wf_b1, headers=headers_b)
    assert resp_b.status_code == 201, resp_b.text
    assert resp_b.json()["data"]["nodes"][1]["connector_version"] == "1.1.0"

    wf_a2 = _workflow_payload(f"wf_a2_{uuid.uuid4().hex[:8]}")
    wf_a2["workspace_id"] = shared_ws_id
    resp_a2 = client.post("/api/workflows", json=wf_a2, headers=headers_a)
    assert resp_a2.status_code == 201, resp_a2.text
    assert resp_a2.json()["data"]["nodes"][1]["connector_version"] == "1.0.2"

    # Aggregate listing exposes accessible workspaces and per-user update state.
    all_b = client.get(
        "/api/connector-installations?all_workspaces=true&updates_only=true",
        headers=headers_b,
    ).json()["data"]
    assert all_b["scope"] == "all"
    assert {ws["id"] for ws in all_b["workspaces"]} >= {shared_ws_id, other_ws_id}
    assert all(item["workspace_id"] != shared_ws_id for item in all_b["items"])
    all_a = client.get(
        "/api/connector-installations?all_workspaces=true&updates_only=true",
        headers=headers_a,
    ).json()["data"]
    shared_item = next(
        item for item in all_a["items"] if item["workspace_id"] == shared_ws_id
    )
    assert shared_item["workspace_name"] == "Shared Delivery"
    assert shared_item["workspace_can_edit"] is True

    # B installs a second workspace; aggregate view returns both installations.
    wf_other = _workflow_payload(f"wf_other_{uuid.uuid4().hex[:8]}")
    wf_other["workspace_id"] = other_ws_id
    resp_other = client.post("/api/workflows", json=wf_other, headers=headers_b)
    assert resp_other.status_code == 201, resp_other.text
    all_b_all = client.get(
        "/api/connector-installations?all_workspaces=true",
        headers=headers_b,
    ).json()["data"]
    keys = {(item["workspace_id"], item["connector_key"]) for item in all_b_all["items"]}
    assert (shared_ws_id, "hubspot") in keys
    assert (other_ws_id, "hubspot") in keys

    # B (editor) upgrades the shared installation; A's existing workflows stay
    # pinned to 1.0.2, and B can still choose 1.0.2 for new workflows.
    upgrade = client.post(
        "/api/connector-installations/hubspot/upgrade",
        json={"target_version": "1.1.0", "idempotency_key": "shared-upgrade"},
        headers=headers_b,
        params={"workspace_id": shared_ws_id},
    )
    assert upgrade.status_code == 202, upgrade.text
    assert _process_upgrade(upgrade.json()["data"]["id"]) == "success"
    shared_inst = client.get(
        "/api/connector-installations/hubspot",
        headers=headers_a,
        params={"workspace_id": shared_ws_id},
    ).json()["data"]
    assert shared_inst["current_version"] == "1.1.0"

    back_to_old = client.put(
        "/api/connector-installations/hubspot/preference",
        json={"version": "1.0.2"},
        headers=headers_b,
        params={"workspace_id": shared_ws_id},
    )
    assert back_to_old.status_code == 200, back_to_old.text
    wf_b2 = _workflow_payload(f"wf_b2_{uuid.uuid4().hex[:8]}")
    wf_b2["workspace_id"] = shared_ws_id
    resp_b2 = client.post("/api/workflows", json=wf_b2, headers=headers_b)
    assert resp_b2.status_code == 201, resp_b2.text
    assert resp_b2.json()["data"]["nodes"][1]["connector_version"] == "1.0.2"

    wf_a1_id = wf_a1["id"]
    still_old = client.get(f"/api/workflows/{wf_a1_id}", headers=headers_a).json()["data"]
    assert still_old["nodes"][1]["connector_version"] == "1.0.2"
    cleared = client.put(
        "/api/connector-installations/hubspot/preference",
        json={"version": None},
        headers=headers_b,
        params={"workspace_id": shared_ws_id},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["data"]["installation"]["following_workspace_default"] is True


def test_authorization_and_tenant_isolation_for_installations_and_upgrades(client, monkeypatch):
    _disable_auto_updates(monkeypatch)
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    owner, owner_headers = _setup_user_and_workflow(client)
    _publish(client, admin["token"], "1.1.0", metadata=_release_metadata("1.1.0"))
    owner_ws = _user_workspace_id(owner["user"]["id"])

    # Another user cannot read the workspace's installations or upgrade state.
    other = register(client)
    other_headers = auth_headers(other["token"])
    denied = client.get(
        f"/api/connector-installations?workspace_id={owner_ws}", headers=other_headers
    )
    assert denied.status_code == 404

    started = client.post(
        "/api/connector-installations/hubspot/upgrade",
        json={"target_version": "1.1.0"},
        headers=owner_headers,
    )
    upgrade_id = started.json()["data"]["id"]
    assert client.get(f"/api/connector-upgrades/{upgrade_id}", headers=other_headers).status_code == 404
    assert client.post(f"/api/connector-upgrades/{upgrade_id}/cancel", headers=other_headers).status_code == 404

    # A read-only workspace member sees the installation but cannot upgrade it.
    db = get_session()
    try:
        db.add(
            WorkspaceMember(
                workspace_id=owner_ws,
                user_id=other["user"]["id"],
                role="member",
                permission="view",
            )
        )
        db.commit()
    finally:
        db.close()
    visible = client.get(
        f"/api/connector-installations?workspace_id={owner_ws}", headers=other_headers
    )
    assert visible.status_code == 200
    # A read-only member cannot change the shared installation, but every
    # member controls their own update notification deferral and personal
    # default version.
    personal_remain = client.post(
        "/api/connector-installations/hubspot/remain",
        json={"target_version": "1.1.0"},
        headers=other_headers,
        params={"workspace_id": owner_ws},
    )
    assert personal_remain.status_code == 200, personal_remain.text
    assert personal_remain.json()["data"]["installation"]["update_deferred"] is True
    # The owner's update notification is unaffected by the other member's deferral.
    owner_updates = client.get(
        f"/api/connector-installations?workspace_id={owner_ws}&updates_only=true",
        headers=owner_headers,
    ).json()["data"]
    assert owner_updates["update_count"] == 1
    personal_pref = client.put(
        "/api/connector-installations/hubspot/preference",
        json={"version": "1.1.0"},
        headers=other_headers,
        params={"workspace_id": owner_ws},
    )
    assert personal_pref.status_code == 200, personal_pref.text
    assert personal_pref.json()["data"]["installation"]["user_preferred_version"] == "1.1.0"
    assert personal_pref.json()["data"]["installation"]["can_edit"] is False
    forbidden_upgrade = client.post(
        "/api/connector-installations/hubspot/upgrade",
        json={"target_version": "1.1.0"},
        headers=other_headers,
        params={"workspace_id": owner_ws},
    )
    assert forbidden_upgrade.status_code == 403
    assert client.post(f"/api/connector-upgrades/{upgrade_id}/cancel", headers=owner_headers).status_code == 200


def test_credential_preservation_and_no_secret_exposure_during_upgrade(client, monkeypatch):
    from app.security.crypto import decrypt_text, encrypt_text
    from app.credentials.credential_store import get_credential_store

    _disable_auto_updates(monkeypatch)
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user = register(client)
    headers = auth_headers(user["token"])
    secret_value = "super-secret-hubspot-token-value"
    db = get_session()
    try:
        rec = Credential(
            id=f"cred_{uuid.uuid4().hex[:10]}",
            user_id=user["user"]["id"],
            name="HubSpot secret",
            type="hubspot",
            data=encrypt_text(
                '{"private_token":"super-secret-hubspot-token-value"}'
            ),
            owner_scope="user",
        )
        db.add(rec)
        db.commit()
        cred_id = rec.id
    finally:
        db.close()
    payload = _workflow_payload(f"wf_cred_{uuid.uuid4().hex[:8]}")
    payload["nodes"][1]["credentials"] = {"hubspot": cred_id}
    resp = client.post("/api/workflows", json=payload, headers=headers)
    assert resp.status_code == 201, resp.text
    _publish(client, admin["token"], "1.1.0", metadata=_release_metadata("1.1.0"))

    preview = client.post(
        "/api/connector-installations/hubspot/upgrade/preview",
        json={"target_version": "1.1.0", "migrate_workflows": True},
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    assert secret_value not in preview.text
    assert preview.json()["data"]["credential_checks"][0]["credential_id"] == cred_id
    assert preview.json()["data"]["credential_checks"][0]["status"] == "ok"

    started = client.post(
        "/api/connector-installations/hubspot/upgrade",
        json={"target_version": "1.1.0", "migrate_workflows": True},
        headers=headers,
    )
    assert started.status_code == 202, started.text
    upgrade_id = started.json()["data"]["id"]
    assert secret_value not in started.text
    assert _process_upgrade(upgrade_id) == "success"
    detail = client.get(f"/api/connector-upgrades/{upgrade_id}", headers=headers)
    assert secret_value not in detail.text
    installation = client.get(
        "/api/connector-installations/hubspot", headers=headers
    )
    assert secret_value not in installation.text

    db = get_session()
    try:
        rec = db.get(Credential, cred_id)
        assert rec is not None
        assert get_credential_store().decrypt(rec)["private_token"] == secret_value
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Execution engine: multiple versions coexist
# ---------------------------------------------------------------------------


def test_multiple_connector_versions_are_independent_and_executable(client):
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    from app.connectors import ensure_builtin_connectors, get_registry
    from app.services.connector_releases import (
        ensure_baseline_release,
        load_release_instance,
        publish_release,
    )

    ensure_builtin_connectors()
    registry = get_registry()
    db = get_session()
    try:
        baseline = ensure_baseline_release(db, "csv")
        assert baseline is not None
        base_definition = registry.get_definition("csv").model_dump(mode="json")
        v2 = copy.deepcopy(base_definition)
        v2["connector_version"] = "2.0.0"
        v2["description"] = "CSV v2"
        for op in (v2.get("operations") or {}).values():
            op["connector_version"] = "2.0.0"
        for trigger in (v2.get("triggers") or {}).values():
            trigger["connector_version"] = "2.0.0"
        v2_definition = copy.deepcopy(v2)
        publish_release(
            db,
            connector_key="csv",
            version="2.0.0",
            definition_json=v2_definition,
            metadata=_release_metadata("2.0.0"),
            published_by=admin["user"]["id"],
        )
        assert load_release_instance(db, "csv", "1.0.0") is True
        assert load_release_instance(db, "csv", "2.0.0") is True
        old_def = registry.get_definition("csv", "1.0.0")
        new_def = registry.get_definition("csv", "2.0.0")
        assert old_def.connector_version == "1.0.0"
        assert new_def.connector_version == "2.0.0"
        old_instance = registry.get_versioned("csv", "1.0.0")
        new_instance = registry.get_versioned("csv", "2.0.0")
        assert old_instance is not None and new_instance is not None
        assert old_instance.version == "1.0.0"
        assert new_instance.version == "2.0.0"
        csv_payload = {"operation": "parse", "csv_content": "a,b\n1,2\n"}
        old_result = asyncio.run(old_instance.op_execute("parse", csv_payload, {}))
        new_result = asyncio.run(new_instance.op_execute("parse", csv_payload, {}))
        assert old_result["output"]["rows"][0]["a"] == "1"
        assert old_result["output"]["rows"][0]["b"] == "2"
        assert new_result["output"]["rows"] == old_result["output"]["rows"]
    finally:
        db.close()


def test_generated_connector_release_materializes_and_executes_version(client):
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    from app.connectors.openapi_emit import emit_connector_files
    from app.connectors.openapi_import import parse_spec
    from app.connectors import ensure_builtin_connectors, get_registry
    from app.services.connector_releases import load_release_instance, publish_release

    ensure_builtin_connectors()
    key = f"gen_ver_test_{uuid.uuid4().hex[:6]}"
    spec = {
        "openapi": "3.0.0",
        "info": {"title": "Version Test", "version": "1"},
        "servers": [{"url": "https://example.test"}],
        "paths": {
            "/ping": {
                "get": {
                    "operationId": "ping",
                    "summary": "Ping",
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }
    files = emit_connector_files(key, "Version Test", parse_spec(spec))
    from app.connectors import ConnectorDefinitionV1, ConnectorLifecycle

    definition = ConnectorDefinitionV1(
        connector_key=key,
        display_name="Version Test",
        description="Test generated release",
        category="api",
        connector_version="1.0.0",
        lifecycle_status=ConnectorLifecycle.STABLE.value,
        operations={},
        triggers={},
        credential_types={},
    )
    db = get_session()
    try:
        publish_release(
            db,
            connector_key=key,
            version="1.0.0",
            definition_json=definition.model_dump(mode="json"),
            source_json=files,
            implementation="generated",
            metadata=_release_metadata("1.0.0"),
            published_by=admin["user"]["id"],
        )
        assert load_release_instance(db, key, "1.0.0") is True
        instance = get_registry().get_versioned(key, "1.0.0")
        assert instance is not None
        assert instance.connector_id == key
        assert get_registry().get_definition(key, "1.0.0") is not None
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Queue dispatch unit coverage
# ---------------------------------------------------------------------------


def test_queue_worker_dispatches_connector_upgrade_jobs_without_execution_sink(monkeypatch):
    from app.queue import QueueJob
    from app.queue.worker import QueueWorker

    calls = []

    class FakeQueue:
        name = "fake"

        def __init__(self):
            self.completed = []

        def claim(self):
            if calls:
                return None
            calls.append("claimed")
            return QueueJob(
                id="job_upgrade_1",
                execution_id="connector-upgrade:req1:0",
                payload={"_job_type": "connector_upgrade", "upgrade_id": "req1", "attempt": 0},
            )

        def heartbeat(self, job_id):
            pass

        def complete(self, job_id, status="done", error=None):
            self.completed.append((job_id, status, error))

    async def fake_runner(upgrade_id):
        calls.append(("ran", upgrade_id))
        return "success"

    monkeypatch.setattr("app.services.connector_upgrades.run_upgrade_request", fake_runner)
    queue = FakeQueue()
    worker = QueueWorker(queue=queue, event_sink=lambda event: None)
    assert asyncio.run(worker.consume_once()) is True
    assert ("ran", "req1") in calls
    assert queue.completed == [("job_upgrade_1", "done", None)]


def test_workflow_save_rejects_unavailable_or_integrity_failed_pin(client):
    user = register(client)
    headers = auth_headers(user["token"])
    bad = _workflow_payload(f"wf_bad_{uuid.uuid4().hex[:8]}", node_overrides={"connector_version": "9.9.9"})
    resp = client.post("/api/workflows", json=bad, headers=headers)
    assert resp.status_code == 422


def test_release_ed25519_signature_verification_and_tamper_rejection():
    import base64
    import json

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from app.connectors.versioning.integrity import (
        ReleaseIntegrityError,
        compute_content_sha256,
        verify_release_signature,
    )
    from app.services.connector_pack_signing import sign_manifest

    key = Ed25519PrivateKey.generate()
    public_raw = key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    trusted = json.dumps({"release-2026": base64.b64encode(public_raw).decode("ascii")})
    definition = _definition_for_version("1.1.0")
    source = {"kind": "test"}
    digest = compute_content_sha256(
        connector_key="hubspot",
        version="1.1.0",
        implementation="builtin",
        definition_json=definition,
        source_json=source,
    )
    manifest = {
        "connector_key": "hubspot",
        "version": "1.1.0",
        "implementation": "builtin",
        "definition_json": definition,
        "source_json": source,
        "content_sha256": digest,
    }
    signed = sign_manifest(manifest, key, "release-2026")
    verified = verify_release_signature(
        connector_key="hubspot",
        version="1.1.0",
        implementation="builtin",
        definition_json=definition,
        source_json=source,
        content_sha256=digest,
        signing_key_id=signed["signing_key_id"],
        signature=signed["signature"],
        trusted_keys_raw=trusted,
        required=True,
    )
    assert verified == "release-2026"

    tampered = _definition_for_version("1.1.0")
    tampered["description"] = "Tampered after signing"
    with pytest.raises(ReleaseIntegrityError):
        verify_release_signature(
            connector_key="hubspot",
            version="1.1.0",
            implementation="builtin",
            definition_json=tampered,
            source_json=source,
            content_sha256=digest,
            signing_key_id=signed["signing_key_id"],
            signature=signed["signature"],
            trusted_keys_raw=trusted,
            required=True,
        )


def test_release_metadata_validation_and_publish_script_immutability(tmp_path):
    from app.scripts import publish_releases, validate_connector_releases
    from app.services.connector_releases import ensure_baseline_release

    metadata_dir = tmp_path / "connectors"
    (metadata_dir / "hubspot").mkdir(parents=True)
    # Empty metadata directory passes because all current code versions are
    # recorded in the shipped baseline manifest.
    assert validate_connector_releases.validate(metadata_dir) == []

    # A malformed manifest is reported by the CI validation gate.
    (metadata_dir / "hubspot" / "1.1.0.json").write_text(
        json.dumps({"connector_key": "hubspot", "version": "1.1.0", "summary": "x"}),
        encoding="utf-8",
    )
    problems = validate_connector_releases.validate(metadata_dir)
    assert any("changelog" in problem for problem in problems)

    db = get_session()
    try:
        baseline = ensure_baseline_release(db, "hubspot")
        assert baseline is not None
        stats = publish_releases.publish_pending(
            db,
            metadata_dir=tmp_path / "empty",
            keys={"hubspot"},
            require_metadata=True,
        )
        assert stats == {"published": 0, "unchanged": 1, "baselines": 0, "skipped": 0, "errors": 0}

        # Changing the implementation/definition under an existing version
        # must be rejected instead of silently mutating a published release.
        row = db.query(ConnectorRelease).filter_by(connector_key="hubspot", version="1.0.2").one()
        row.content_sha256 = "0" * 64
        db.commit()
        conflict = publish_releases.publish_pending(
            db,
            metadata_dir=tmp_path / "empty",
            keys={"hubspot"},
            require_metadata=True,
        )
        assert conflict["errors"] == 1
        assert conflict["published"] == 0
    finally:
        db.close()

def test_aggregate_installation_listing_preloads_related_rows(client):
    from sqlalchemy import event

    from app.services.connector_installations import (
        accessible_workspaces_for_user,
        list_installations_for_workspaces,
        workspace_editability_map,
    )

    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user = register(client)
    headers = auth_headers(user["token"])
    db = get_session()
    try:
        actor = db.get(User, user["user"]["id"])
        org = db.get(Organization, f"org_personal_{actor.id}")
        assert org is not None
        workspace_ids: list[str] = []
        for index in range(8):
            ws_id = f"ws_batch_{uuid.uuid4().hex[:8]}"
            workspace_ids.append(ws_id)
            db.add(
                Workspace(
                    id=ws_id,
                    name=f"Batch Workspace {index}",
                    organization_id=org.id,
                    creator_id=actor.id,
                    is_private=True,
                )
            )
            db.flush()
            db.add(
                WorkspaceMember(
                    workspace_id=ws_id,
                    user_id=actor.id,
                    role="owner",
                    permission="admin",
                )
            )
        db.commit()
    finally:
        db.close()

    for ws_id in workspace_ids:
        payload = _workflow_payload(f"wf_batch_{uuid.uuid4().hex[:8]}")
        payload["workspace_id"] = ws_id
        resp = client.post("/api/workflows", json=payload, headers=headers)
        assert resp.status_code == 201, resp.text

    _publish(client, admin["token"], "1.1.0", metadata=_release_metadata("1.1.0"))

    db = get_session()
    try:
        actor = db.get(User, user["user"]["id"])
        statements: list[str] = []

        def _listener(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        engine = db.get_bind()
        event.listen(engine, "before_cursor_execute", _listener)
        try:
            workspaces = accessible_workspaces_for_user(db, actor)
            editability = workspace_editability_map(db, workspaces, actor)
            before_items = len(statements)
            items = list_installations_for_workspaces(
                db, [ws.id for ws in workspaces], user_id=actor.id
            )
            before_updates = len(statements)
            updates = list_installations_for_workspaces(
                db,
                [ws.id for ws in workspaces],
                updates_only=True,
                user_id=actor.id,
            )
            before_compact = len(statements)
            compact_updates = list_installations_for_workspaces(
                db,
                [ws.id for ws in workspaces],
                updates_only=True,
                user_id=actor.id,
                compact=True,
            )
            after_updates = len(statements)
        finally:
            event.remove(engine, "before_cursor_execute", _listener)

        assert set(workspace_ids) <= {ws.id for ws in workspaces}
        assert all(editability[ws_id] for ws_id in workspace_ids)
        assert {item["workspace_id"] for item in items} == set(workspace_ids)
        assert {item["workspace_id"] for item in updates} == set(workspace_ids)
        assert {item["workspace_id"] for item in compact_updates} == set(workspace_ids)
        assert all(
            item["user_update_available"] and not item["update_deferred"]
            for item in updates
        )
        assert all("latest_release" not in item for item in compact_updates)
        assert all("current_release" not in item for item in compact_updates)
        assert all("affected_workflow_ids" not in item for item in compact_updates)
        assert all(item["current_version"] == "1.0.2" for item in compact_updates)
        # Each batch listing uses a fixed query count independent of the
        # number of workspaces/installations (existing rows + 4 preloads).
        assert before_updates - before_items <= 6, before_updates - before_items
        assert before_compact - before_updates <= 6, before_compact - before_updates
        assert after_updates - before_compact <= 6, after_updates - before_compact
    finally:
        db.close()


def test_workflow_and_node_metadata_expose_version_affordance_context(client):
    user, headers = _setup_user_and_workflow(client)
    workspace_id = _user_workspace_id(user["user"]["id"])
    workflow_id = f"wf_meta_{uuid.uuid4().hex[:8]}"
    payload = _workflow_payload(workflow_id)
    payload["workspace_id"] = workspace_id
    resp = client.post("/api/workflows", json=payload, headers=headers)
    assert resp.status_code == 201, resp.text
    created = resp.json()["data"]
    assert created["workspace_id"] == workspace_id

    listing = client.get("/api/workflows?summary=true", headers=headers).json()["data"]
    row = next(record for record in listing if record["id"] == workflow_id)
    assert row["workspace_id"] == created["workspace_id"]

    catalog = client.get("/api/nodes?compact=true", headers=headers).json()["data"]
    entry = next(node for node in catalog if node["type"] == "hubspot")
    assert entry["connector_key"] == "hubspot"
    detail = client.get("/api/nodes/hubspot/parameters", headers=headers).json()["data"]
    assert detail["connector_key"] == "hubspot"

def test_compact_installation_views_brief_detail_and_catalog_override(client):
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user, headers = _setup_user_and_workflow(client)
    _publish(client, admin["token"], "1.1.0", metadata=_release_metadata("1.1.0"))

    compact_listing = client.get(
        "/api/connector-installations?updates_only=true&compact=true",
        headers=headers,
    ).json()["data"]
    assert compact_listing["update_count"] == 1
    compact_item = compact_listing["items"][0]
    assert compact_item["connector_key"] == "hubspot"
    assert compact_item["current_version"] == "1.0.2"
    assert compact_item["latest_active_version"] == "1.1.0"
    assert compact_item["user_update_available"] is True
    assert "latest_release" not in compact_item
    assert "current_release" not in compact_item
    assert "affected_workflow_ids" not in compact_item

    full_listing = client.get(
        "/api/connector-installations?updates_only=true", headers=headers
    ).json()["data"]
    full_item = full_listing["items"][0]
    assert full_item["latest_release"]["version"] == "1.1.0"
    assert full_item["current_release"]["version"] == "1.0.2"

    brief = client.get(
        "/api/connector-installations/hubspot?brief=true", headers=headers
    ).json()["data"]
    assert brief["current_version"] == "1.0.2"
    assert brief["latest_active_version"] == "1.1.0"
    assert brief["user_update_available"] is True
    assert "latest_release" not in brief
    assert "releases" not in brief
    assert "upgrades" not in brief
    assert "workflows" not in brief

    detail = client.get(
        "/api/connector-installations/hubspot", headers=headers
    ).json()["data"]
    assert detail["latest_release"]["version"] == "1.1.0"
    assert any(row["version"] == "1.1.0" for row in detail["releases"])

    # Published release definitions override the shipped code definition in
    # both aggregate and single-connector discovery responses.
    connectors = client.get("/api/connectors", headers=headers).json()["data"]
    hubspot = next(row for row in connectors if row["connector_key"] == "hubspot")
    assert hubspot["connector_version"] == "1.1.0"
    single = client.get("/api/connectors/hubspot", headers=headers).json()["data"]
    assert single["connector_version"] == "1.1.0"


def test_backfill_indexes_only_missing_connector_dependencies(client):
    from sqlalchemy import delete

    from app.services.connector_installations import backfill_connector_dependencies

    user = register(client)
    headers = auth_headers(user["token"])
    workflow, _ = _create_hubspot_workflow(client, user["token"])
    builtin_only = {
        "id": f"wf_builtin_{uuid.uuid4().hex[:8]}",
        "name": "Builtin only",
        "nodes": [
            {"id": "trigger", "type": "manual_trigger", "parameters": {}},
            {"id": "transform", "type": "set_data", "parameters": {"fields": {"x": 1}}},
        ],
        "connections": [{"source": "trigger", "target": "transform"}],
        "settings": {},
    }
    resp = client.post("/api/workflows", json=builtin_only, headers=headers)
    assert resp.status_code == 201, resp.text

    db = get_session()
    try:
        before = db.execute(
            delete(ConnectorWorkflowDependency).where(
                ConnectorWorkflowDependency.workflow_id == workflow["id"]
            )
        ).rowcount
        db.commit()
        assert before >= 1
        assert backfill_connector_dependencies(db) == 1
        restored = db.query(ConnectorWorkflowDependency).filter_by(
            workflow_id=workflow["id"], connector_key="hubspot"
        ).one()
        assert restored.connector_version == "1.0.2"
        # Once indexed, a second startup backfill is a no-op.
        assert backfill_connector_dependencies(db) == 0
    finally:
        db.close()

def test_bulk_update_preview_progress_and_completion(client, monkeypatch):
    _disable_auto_updates(monkeypatch)
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user, headers = _setup_user_and_workflow(client)
    _publish(client, admin["token"], "1.1.0", metadata=_release_metadata("1.1.0"))

    preview = client.get(
        "/api/connector-installations/bulk-update/preview",
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    pdata = preview.json()["data"]
    assert pdata["total_installations"] == 1
    assert pdata["requires_acknowledgement"] is False
    assert pdata["workflow_count"] == 1
    assert pdata["workflows_to_update"] == 1
    group = next(g for g in pdata["groups"] if g["connector_key"] == "hubspot")
    assert group["to_version"] == "1.1.0"
    assert group["count"] == 1
    assert group["from_versions"] == [{"version": "1.0.2", "count": 1}]
    included = next(r for r in group["releases"] if r["version"] == "1.1.0")
    assert included["summary"] == "Release 1.1.0"
    assert "New capability" in included["features"]

    start = client.post(
        "/api/connector-installations/bulk-update",
        json={"migrate_workflows": True},
        headers=headers,
    )
    assert start.status_code == 202, start.text
    started = start.json()["data"]
    batch_id = started["batch_id"]
    assert batch_id.startswith("cbulk_")
    assert started["total"] == 1
    assert started["items"][0]["status"] == "queued"
    upgrade_id = started["items"][0]["upgrade_id"]
    assert _process_upgrade(upgrade_id) == "success"

    status = client.get(
        f"/api/connector-installations/bulk-update/{batch_id}",
        headers=headers,
    )
    assert status.status_code == 200, status.text
    sdata = status.json()["data"]
    assert sdata["status"] == "completed"
    assert sdata["progress"] == 100
    assert sdata["completed"] == 1
    assert sdata["failed"] == 0
    assert sdata["workflows_updated"] == 1
    assert sdata["items"][0]["status"] == "completed"
    assert sdata["groups"][0]["releases"][0]["version"] == "1.1.0"

    installation = client.get(
        "/api/connector-installations/hubspot", headers=headers
    ).json()["data"]
    assert installation["current_version"] == "1.1.0"
    workflow_id = installation["workflows"][0]["id"]
    wf = client.get(f"/api/workflows/{workflow_id}", headers=headers).json()["data"]
    node = next(n for n in wf["nodes"] if n["type"] == "hubspot")
    assert node["connector_version"] == "1.1.0"

    # Completed bulk update leaves nothing pending and another user cannot read
    # another requester's batch status.
    after = client.get(
        "/api/connector-installations/bulk-update/preview", headers=headers
    ).json()["data"]
    assert after["total_installations"] == 0
    other = register(client)
    denied = client.get(
        f"/api/connector-installations/bulk-update/{batch_id}",
        headers=auth_headers(other["token"]),
    )
    assert denied.status_code == 404


def test_bulk_update_requires_acknowledgement_for_breaking_changes(client):
    admin = register(client)
    _promote_superadmin(admin["user"]["id"])
    user, headers = _setup_user_and_workflow(client)
    _publish(
        client,
        admin["token"],
        "2.0.0",
        definition=_definition_for_version("2.0.0", remove_operations=["list"]),
        metadata=_release_metadata(
            "2.0.0",
            breaking_changes=[{"title": "Removed list", "description": "Use search."}],
            compatibility={"backward_compatible": False},
        ),
    )
    preview = client.get(
        "/api/connector-installations/bulk-update/preview", headers=headers
    ).json()["data"]
    assert preview["requires_acknowledgement"] is True
    group = next(g for g in preview["groups"] if g["connector_key"] == "hubspot")
    assert group["breaking_changes"]
    rejected = client.post(
        "/api/connector-installations/bulk-update",
        json={"migrate_workflows": False, "acknowledge_breaking_changes": False},
        headers=headers,
    )
    assert rejected.status_code == 409
    assert rejected.json()["detail"]["code"] == "CONNECTOR_BREAKING_CHANGE_REVIEW_REQUIRED"
