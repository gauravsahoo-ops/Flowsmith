"""Connector release catalog, installation and upgrade lifecycle APIs."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.api.common import ok
from app.audit import log_event
from app.connectors.versioning.diff import parse_definition
from app.connectors.versioning.semver import compare_versions, require_version
from app.db import get_db
from app.models import GeneratedConnector, User, Workspace
from app.models.connector_lifecycle import (
    RELEASE_STATUS_ACTIVE,
    ConnectorInstallation,
    ConnectorRelease,
    ConnectorUpgradeRequest,
)
from app.services.connector_errors import ConnectorLifecycleError, ConnectorValidationError
from app.services.connector_installations import (
    accessible_workspaces_for_user,
    ensure_installation,
    get_installation,
    installation_workflow_names,
    list_installations,
    list_installations_for_workspaces,
    record_user_deferral,
    resolve_workspace,
    serialize_installation,
    set_user_preferred_version,
    workspace_can_edit_connector,
    workspace_editability_map,
)
from app.services.connector_releases import (
    ReleaseConflictError,
    ReleaseError,
    ReleaseValidationError,
    get_release,
    list_releases,
    publish_release,
    release_to_dict,
    update_release_lifecycle,
)
from app.services.connector_upgrades import (
    cancel_upgrade_request,
    create_upgrade_request,
    get_upgrade_request,
    list_migration_history,
    list_rollback_history,
    list_upgrade_requests,
    preview_upgrade,
    public_preview,
    retry_upgrade_request,
    rollback_installation,
    upgrade_to_dict,
)
from app.services.tenants import is_superadmin
from app.services.workspace_access import workspace_can_view

logger = logging.getLogger("api.connector_versioning")

connectors_router = APIRouter(prefix="/api/connectors", tags=["connectors"])
installations_router = APIRouter(prefix="/api/connector-installations", tags=["connector-installations"])
upgrades_router = APIRouter(prefix="/api/connector-upgrades", tags=["connector-upgrades"])


def _http_error(exc: ConnectorLifecycleError) -> HTTPException:
    detail: dict[str, Any] = {"code": exc.code, "message": exc.message}
    if exc.detail:
        detail.update(exc.detail)
    return HTTPException(exc.status_code, detail)


def _hidden_connector_keys(db: Session, user: User) -> set[str]:
    return set(
        db.scalars(
            select(GeneratedConnector.connector_key).where(
                GeneratedConnector.user_id != user.id
            )
        ).all()
    )


def _require_visible_connector(db: Session, user: User, connector_key: str) -> None:
    if connector_key in _hidden_connector_keys(db, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Connector '{connector_key}' not found.")


# ---------------------------------------------------------------------------
# Release catalog endpoints (under /api/connectors)
# ---------------------------------------------------------------------------


class PublishReleaseBody(BaseModel):
    version: str | None = None
    definition: dict[str, Any] | None = None
    source: dict[str, Any] | None = None
    implementation: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    signature: str | None = None
    signing_key_id: str | None = None


class ReleaseLifecycleBody(BaseModel):
    status: str | None = None
    deprecated_at: str | None = None
    eol_at: str | None = None
    message: str | None = None
    policy: dict[str, Any] | None = None


@connectors_router.get("/{connector_key}/releases")
def list_connector_releases(
    connector_key: str,
    include_all: bool = True,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Full release history with changelogs, compatibility and deprecation data."""
    _require_visible_connector(db, user, connector_key)
    from app.connectors import ensure_builtin_connectors, get_registry

    ensure_builtin_connectors()
    registry = get_registry()
    rows = list_releases(db, connector_key, include_all=include_all)
    if not rows and registry.get_definition(connector_key) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector not found.")
    return ok(
        {
            "connector_key": connector_key,
            "releases": [release_to_dict(row) for row in rows],
            "latest_active_version": next(
                (row.version for row in rows if row.status == RELEASE_STATUS_ACTIVE), None
            ),
        }
    )


@connectors_router.get("/{connector_key}/releases/{version}")
def get_connector_release(
    connector_key: str,
    version: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    _require_visible_connector(db, user, connector_key)
    row = get_release(db, connector_key, version)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector release not found.")
    payload = release_to_dict(row)
    try:
        definition = parse_definition(row.definition_json)
        payload["definition_summary"] = {
            "operations": sorted((definition.operations or {}).keys()),
            "triggers": sorted((definition.triggers or {}).keys()),
            "credential_types": sorted((definition.credential_types or {}).keys()),
        }
    except Exception:
        payload["definition_summary"] = None
    return ok(payload)


@connectors_router.post("/{connector_key}/releases", status_code=status.HTTP_201_CREATED)
def publish_connector_release(
    connector_key: str,
    body: PublishReleaseBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Publish an approved connector release (platform superadmin only).

    A code merge does not call this endpoint; the protected release pipeline
    or a platform administrator publishes validated releases explicitly.
    """
    if not is_superadmin(user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Platform superadmin access is required to publish connector releases.",
        )
    from app.connectors import ensure_builtin_connectors, get_registry

    ensure_builtin_connectors()
    registry = get_registry()
    definition_json = body.definition
    version = body.version
    if definition_json is None:
        active = registry.get_definition(connector_key)
        if active is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector not found.")
        definition_json = active.model_dump(mode="json")
        version = version or active.connector_version
    if version is None and isinstance(definition_json, dict):
        version = str(definition_json.get("connector_version") or "")
    try:
        version = require_version(version or "")
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    implementation = body.implementation
    source = body.source
    if implementation is None:
        if isinstance(source, dict) and source.get("format") == "flowsmith.builtin-bundle.v1":
            implementation = "builtin"
        elif source is not None:
            implementation = "generated"
        else:
            implementation = "builtin"
    try:
        existing = get_release(db, connector_key, version)
        row = publish_release(
            db,
            connector_key=connector_key,
            version=version,
            definition_json=definition_json,
            source_json=source,
            implementation=implementation,
            metadata=body.metadata,
            signature=body.signature,
            signing_key_id=body.signing_key_id,
            published_by=user.id,
        )
    except ReleaseConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except ReleaseValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except ReleaseError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    created = existing is None
    auto_update: dict[str, Any] | None = None
    if created:
        log_event(
            db,
            "connector.release_published",
            target_type="connector_release",
            target_id=f"{connector_key}@{version}",
            user_id=user.id,
            detail={
                "connector_key": connector_key,
                "version": version,
                "content_sha256": row.content_sha256,
                "implementation": row.implementation,
                "signed": bool(row.signature),
            },
        )
        try:
            from app.services.connector_auto_updates import propagate_release

            auto_update = propagate_release(
                db, connector_key, version, triggered_by=user.id
            )
        except Exception:
            logger.exception(
                "auto-update propagation failed for %s@%s", connector_key, version
            )
            db.rollback()
            auto_update = {"error": "auto_update_propagation_failed"}
    payload = release_to_dict(row)
    meta: dict[str, Any] = {"created": created}
    if auto_update is not None:
        meta["auto_update"] = auto_update
    return ok(payload, meta=meta)


@connectors_router.patch("/{connector_key}/releases/{version}/lifecycle")
def update_connector_release_lifecycle(
    connector_key: str,
    version: str,
    body: ReleaseLifecycleBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Deprecate, mark end-of-life, yank or reactivate a published release."""
    if not is_superadmin(user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Platform superadmin access is required to change release lifecycle.",
        )
    try:
        row = update_release_lifecycle(
            db,
            connector_key=connector_key,
            version=version,
            status=body.status,
            deprecated_at=body.deprecated_at,
            eol_at=body.eol_at,
            deprecation_message=body.message,
            policy=body.policy,
            actor_id=user.id,
        )
    except ReleaseValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    log_event(
        db,
        "connector.release_lifecycle_changed",
        target_type="connector_release",
        target_id=f"{connector_key}@{version}",
        user_id=user.id,
        detail={
            "status": row.status,
            "deprecated_at": row.deprecated_at.isoformat() if row.deprecated_at else None,
            "eol_at": row.eol_at.isoformat() if row.eol_at else None,
        },
    )
    return ok(release_to_dict(row))


# ---------------------------------------------------------------------------
# Installation endpoints
# ---------------------------------------------------------------------------


class InstallConnectorBody(BaseModel):
    connector_key: str = Field(min_length=1, max_length=128)
    version: str | None = None
    workspace_id: str | None = None


class UpgradePreviewBody(BaseModel):
    target_version: str | None = None
    migrate_workflows: bool = False
    workflow_ids: list[str] | None = None


class UpgradeRequestBody(BaseModel):
    target_version: str | None = None
    migrate_workflows: bool = False
    workflow_ids: list[str] | None = None
    acknowledge_breaking_changes: bool = False
    idempotency_key: str | None = Field(default=None, max_length=128)


class RemainBody(BaseModel):
    target_version: str | None = None
    note: str | None = Field(default=None, max_length=1000)


class PreferenceBody(BaseModel):
    version: str | None = Field(default=None, max_length=32)


class RollbackBody(BaseModel):
    target_version: str | None = None
    restore_snapshot: bool = True


def _latest_available_target(db: Session, installation: ConnectorInstallation) -> str:
    from app.services.connector_installations import latest_available_version

    version = latest_available_version(db, installation.connector_key)
    if not version or compare_versions(version, installation.active_version) <= 0:
        raise ConnectorValidationError("No newer active release is available for this connector.")
    return version


def _installation_or_404(
    db: Session, workspace_id: str, connector_key: str
) -> ConnectorInstallation:
    installation = get_installation(db, workspace_id, connector_key)
    if installation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector is not installed in this workspace.")
    return installation


def _workspace_brief(
    db: Session, user: User, workspace: Any, can_edit: bool | None = None
) -> dict[str, Any]:
    return {
        "id": workspace.id,
        "name": workspace.name,
        "organization_id": workspace.organization_id,
        "can_edit": (
            workspace_can_edit_connector(db, workspace, user)
            if can_edit is None
            else can_edit
        ),
    }


def _decorate_item(item: dict[str, Any], workspace: Any, can_edit: bool) -> dict[str, Any]:
    item["workspace_name"] = workspace.name
    item["workspace_can_edit"] = can_edit
    item["can_edit"] = can_edit
    return item


@installations_router.get("")
def list_connector_installations(
    workspace_id: str | None = Query(default=None),
    updates_only: bool = Query(default=False),
    all_workspaces: bool = Query(default=False),
    compact: bool = Query(default=False),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    if all_workspaces:
        workspaces = accessible_workspaces_for_user(db, user)
        editability = workspace_editability_map(db, workspaces, user)
        workspace_by_id = {workspace.id: workspace for workspace in workspaces}
        workspace_payload = [
            _workspace_brief(db, user, workspace, editability.get(workspace.id, False))
            for workspace in workspaces
        ]
        items = [
            _decorate_item(
                item,
                workspace_by_id[item["workspace_id"]],
                editability.get(item["workspace_id"], False),
            )
            for item in list_installations_for_workspaces(
                db,
                [workspace.id for workspace in workspaces],
                updates_only=updates_only,
                user_id=user.id,
                compact=compact,
            )
            if item["workspace_id"] in workspace_by_id
        ]
        items.sort(key=lambda item: (item.get("workspace_name") or "", item["connector_key"]))
        default_workspace = resolve_workspace(db, user, workspace_id) if workspace_id else resolve_workspace(db, user, None)
        return ok(
            {
                "scope": "all",
                "workspace_id": default_workspace.id,
                "workspace_name": default_workspace.name,
                "workspaces": workspace_payload,
                "installation_count": len(items),
                "update_count": sum(
                    1
                    for item in items
                    if item["user_update_available"] and not item["update_deferred"]
                ),
                "items": items,
            }
        )
    workspace = resolve_workspace(db, user, workspace_id)
    workspaces = accessible_workspaces_for_user(db, user)
    editability = workspace_editability_map(db, workspaces, user)
    can_edit = editability.get(workspace.id)
    if can_edit is None:
        can_edit = workspace_can_edit_connector(db, workspace, user)
    items = [
        _decorate_item(item, workspace, can_edit)
        for item in list_installations(
            db,
            workspace.id,
            updates_only=updates_only,
            user_id=user.id,
            compact=compact,
        )
    ]
    return ok(
        {
            "scope": "workspace",
            "workspace_id": workspace.id,
            "workspace_name": workspace.name,
            "can_edit": can_edit,
            "workspaces": [
                _workspace_brief(db, user, ws, editability.get(ws.id, False))
                for ws in workspaces
            ],
            "installation_count": len(items),
            "update_count": sum(
                1
                for item in items
                if item["user_update_available"] and not item["update_deferred"]
            ),
            "items": items,
        }
    )


@installations_router.post("", status_code=status.HTTP_201_CREATED)
def install_connector(
    body: InstallConnectorBody,
    response: Response,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        _require_visible_connector(db, user, body.connector_key)
        workspace = resolve_workspace(db, user, body.workspace_id, require_edit=True)
        existing = get_installation(db, workspace.id, body.connector_key)
        if existing is not None:
            if body.version and body.version != existing.active_version:
                raise ConnectorValidationError(
                    f"Connector is already installed at version {existing.active_version}; "
                    "use the upgrade or rollback workflow to change versions."
                )
            response.status_code = status.HTTP_200_OK
            return ok(
                _decorate_item(
                    serialize_installation(db, existing, user_id=user.id),
                    workspace,
                    True,
                ),
                meta={"created": False},
            )
        if body.version:
            from app.services.connector_releases import get_release

            release = get_release(db, body.connector_key, body.version)
            if release is None:
                from app.services.connector_releases import ensure_release_for_definition

                release = ensure_release_for_definition(db, body.connector_key, body.version)
            if release is None:
                raise ConnectorValidationError("Requested connector version does not exist.")
            if release.status == "yanked":
                raise ConnectorValidationError("Yanked connector releases cannot be installed.")
        installation = ensure_installation(
            db,
            workspace,
            body.connector_key,
            version=body.version,
            user_id=user.id,
            commit=True,
        )
        log_event(
            db,
            "connector.installation_created",
            target_type="connector_installation",
            target_id=installation.id,
            user_id=user.id,
            detail={
                "connector_key": body.connector_key,
                "version": installation.active_version,
                "workspace_id": workspace.id,
            },
        )
        return ok(
            _decorate_item(
                serialize_installation(db, installation, user_id=user.id), workspace, True
            ),
            meta={"created": True},
        )
    except ConnectorLifecycleError as exc:
        raise _http_error(exc)


class BulkUpgradeBody(BaseModel):
    workspace_id: str | None = None
    migrate_workflows: bool = True
    acknowledge_breaking_changes: bool = False


@installations_router.get("/bulk-update/preview")
def preview_bulk_connector_update(
    workspace_id: str | None = Query(default=None),
    migrate_workflows: bool = Query(default=True),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        from app.services.connector_bulk_updates import build_bulk_preview

        return ok(
            build_bulk_preview(
                db,
                user,
                workspace_id=workspace_id,
                migrate_workflows=migrate_workflows,
            )
        )
    except ConnectorLifecycleError as exc:
        raise _http_error(exc)


@installations_router.post("/bulk-update", status_code=status.HTTP_202_ACCEPTED)
def start_bulk_connector_update(
    body: BulkUpgradeBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        from app.services.connector_bulk_updates import start_bulk_update

        return ok(
            start_bulk_update(
                db,
                user,
                workspace_id=body.workspace_id,
                migrate_workflows=body.migrate_workflows,
                acknowledge_breaking_changes=body.acknowledge_breaking_changes,
            )
        )
    except ConnectorLifecycleError as exc:
        raise _http_error(exc)


@installations_router.get("/bulk-update/{batch_id}")
def get_bulk_connector_update(
    batch_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        from app.services.connector_bulk_updates import get_bulk_update_status

        return ok(get_bulk_update_status(db, user, batch_id))
    except ConnectorLifecycleError as exc:
        raise _http_error(exc)


@installations_router.get("/catalog")
def get_connector_release_catalog(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Return every visible connector's latest published release.

    Connector releases are global platform artifacts. This catalog is readable
    by every authenticated user so accounts without a workspace installation
    can still see available connector versions and release notes; workspace
    installation and update actions remain scoped to that user's workspaces.
    """
    from sqlalchemy.orm import defer

    from app.api.connectors import _visible_definitions
    from app.connectors import ensure_builtin_connectors, get_registry

    ensure_builtin_connectors()
    definitions = _visible_definitions(
        get_registry(), _hidden_connector_keys(db, user), False
    )
    release_rows = list(
        db.scalars(
            select(ConnectorRelease).options(
                defer(ConnectorRelease.definition_json),
                defer(ConnectorRelease.source_json),
            )
        ).all()
    )
    releases_by_key: dict[str, list[ConnectorRelease]] = {}
    for row in release_rows:
        releases_by_key.setdefault(row.connector_key, []).append(row)

    connectors: list[dict[str, Any]] = []
    for definition in definitions:
        rows = releases_by_key.get(definition.connector_key) or []
        active_rows = [row for row in rows if row.status == RELEASE_STATUS_ACTIVE]
        candidates = active_rows or [row for row in rows if row.status != "yanked"]
        latest: ConnectorRelease | None = None
        for row in candidates:
            if latest is None or compare_versions(row.version, latest.version) > 0:
                latest = row
        connectors.append(
            {
                "connector_key": definition.connector_key,
                "display_name": definition.display_name,
                "description": definition.description,
                "category": definition.category,
                "code_version": definition.connector_version,
                "latest_version": latest.version if latest else definition.connector_version,
                "latest_release": release_to_dict(latest) if latest else None,
                "release_count": sum(1 for row in rows if row.status != "yanked"),
            }
        )
    connectors.sort(key=lambda item: (item["display_name"].lower(), item["connector_key"]))
    return ok({"count": len(connectors), "connectors": connectors})


@installations_router.get("/{connector_key}")
def get_connector_installation(
    connector_key: str,
    workspace_id: str | None = Query(default=None),
    brief: bool = Query(default=False),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    workspace = resolve_workspace(db, user, workspace_id)
    installation = get_installation(db, workspace.id, connector_key)
    if installation is None and workspace_id is None:
        # Deep links from aggregate views may omit workspace_id; find an
        # accessible workspace installation for this connector in one query.
        workspace_ids = [ws.id for ws in accessible_workspaces_for_user(db, user)]
        candidates: list[ConnectorInstallation] = []
        if workspace_ids:
            candidates = list(
                db.scalars(
                    select(ConnectorInstallation).where(
                        ConnectorInstallation.connector_key == connector_key,
                        ConnectorInstallation.workspace_id.in_(workspace_ids),
                    )
                ).all()
            )
        if candidates:
            preferred = None
            for candidate in candidates:
                summary = serialize_installation(db, candidate, user_id=user.id)
                if summary["user_update_available"] and not summary["update_deferred"]:
                    preferred = candidate
                    break
            installation = preferred or candidates[0]
            workspace = db.get(Workspace, installation.workspace_id)
    if installation is None or workspace is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector is not installed in this workspace.")
    can_edit = workspace_can_edit_connector(db, workspace, user)
    payload = serialize_installation(
        db,
        installation,
        user_id=user.id,
        include_impacts=not brief,
        compact=brief,
    )
    payload["workspace_name"] = workspace.name
    payload["can_edit"] = can_edit
    payload["workspace_can_edit"] = can_edit
    if brief:
        # Node editor/header affordance only needs version + notification flags.
        return ok(payload)
    workflow_ids = sorted({dep["workflow_id"] for dep in payload.get("dependencies", [])})
    names = installation_workflow_names(db, workflow_ids)
    payload["workflows"] = [
        {"id": flow_id, "name": names.get(flow_id, flow_id)} for flow_id in workflow_ids
    ]
    payload["releases"] = [release_to_dict(row) for row in list_releases(db, connector_key)]
    payload["upgrades"] = [
        upgrade_to_dict(db, request)
        for request in list_upgrade_requests(db, installation.id, limit=10)
    ]
    payload["migrations"] = list_migration_history(db, installation.id, limit=20)
    payload["rollbacks"] = list_rollback_history(db, installation.id, limit=20)
    payload["latest_rollback"] = payload["rollbacks"][0] if payload["rollbacks"] else None
    return ok(payload)


@installations_router.post("/{connector_key}/upgrade/preview")
def preview_connector_upgrade(
    connector_key: str,
    body: UpgradePreviewBody,
    workspace_id: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        workspace = resolve_workspace(db, user, workspace_id)
        installation = _installation_or_404(db, workspace.id, connector_key)
        target_version = body.target_version or _latest_available_target(db, installation)
        preview = preview_upgrade(
            db,
            installation,
            target_version=target_version,
            migrate_workflows=body.migrate_workflows,
            workflow_ids=body.workflow_ids,
            actor_user_id=user.id,
        )
        return ok(public_preview(preview))
    except ConnectorLifecycleError as exc:
        raise _http_error(exc)


@installations_router.post("/{connector_key}/upgrade", status_code=status.HTTP_202_ACCEPTED)
def start_connector_upgrade(
    connector_key: str,
    body: UpgradeRequestBody,
    response: Response,
    workspace_id: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        workspace = resolve_workspace(db, user, workspace_id, require_edit=True)
        installation = _installation_or_404(db, workspace.id, connector_key)
        target_version = body.target_version or _latest_available_target(db, installation)
        request, created = create_upgrade_request(
            db,
            installation,
            target_version=target_version,
            migrate_workflows=body.migrate_workflows,
            workflow_ids=body.workflow_ids,
            acknowledge_breaking_changes=body.acknowledge_breaking_changes,
            requested_by=user.id,
            idempotency_key=body.idempotency_key,
        )
        response.status_code = status.HTTP_202_ACCEPTED if created else status.HTTP_200_OK
        return ok(upgrade_to_dict(db, request), meta={"created": created})
    except ConnectorLifecycleError as exc:
        raise _http_error(exc)


@installations_router.post("/{connector_key}/remain")
def remain_on_connector_version(
    connector_key: str,
    body: RemainBody,
    workspace_id: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Defer update notifications for the calling user (any workspace member)."""
    try:
        from app.services.connector_releases import latest_release

        workspace = resolve_workspace(db, user, workspace_id)
        installation = _installation_or_404(db, workspace.id, connector_key)
        target_version = body.target_version
        if target_version is None:
            latest = latest_release(
                db, connector_key, statuses=(RELEASE_STATUS_ACTIVE,)
            )
            if latest is None:
                raise ConnectorValidationError("No newer active release is available for this connector.")
            target_version = latest.version
        preference = record_user_deferral(
            db,
            installation,
            target_version=target_version,
            user_id=user.id,
            note=body.note,
        )
        log_event(
            db,
            "connector.update_deferred",
            target_type="connector_installation",
            target_id=installation.id,
            user_id=user.id,
            detail={
                "connector_key": connector_key,
                "workspace_id": workspace.id,
                "current_version": installation.active_version,
                "target_version": target_version,
            },
        )
        return ok(
            {
                "installation": _decorate_item(
                    serialize_installation(db, installation, user_id=user.id),
                    workspace,
                    workspace_can_edit_connector(db, workspace, user),
                ),
                "decision": {
                    "target_version": preference.deferred_target_version,
                    "decision": "remain",
                    "note": preference.deferred_note,
                    "decided_by": user.id,
                    "decided_at": (
                        preference.updated_at.isoformat() if preference.updated_at else None
                    ),
                },
            }
        )
    except ConnectorLifecycleError as exc:
        raise _http_error(exc)


@installations_router.put("/{connector_key}/preference")
def update_connector_user_preference(
    connector_key: str,
    body: PreferenceBody,
    workspace_id: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Choose the default version for the caller's new workflow nodes.

    Any workspace member can use this without changing the shared workspace
    installation or other users' defaults. ``version: null`` follows the
    workspace installation again.
    """
    try:
        workspace = resolve_workspace(db, user, workspace_id)
        installation = _installation_or_404(db, workspace.id, connector_key)
        preference = set_user_preferred_version(
            db,
            installation,
            user_id=user.id,
            preferred_version=body.version,
        )
        log_event(
            db,
            "connector.user_preference_updated",
            target_type="connector_installation",
            target_id=installation.id,
            user_id=user.id,
            detail={
                "connector_key": connector_key,
                "workspace_id": workspace.id,
                "preferred_version": preference.preferred_version,
            },
        )
        return ok(
            {
                "installation": _decorate_item(
                    serialize_installation(db, installation, user_id=user.id),
                    workspace,
                    workspace_can_edit_connector(db, workspace, user),
                ),
                "preference": {
                    "preferred_version": preference.preferred_version,
                    "deferred_target_version": preference.deferred_target_version,
                    "deferred_note": preference.deferred_note,
                    "updated_at": (
                        preference.updated_at.isoformat() if preference.updated_at else None
                    ),
                },
            }
        )
    except ConnectorLifecycleError as exc:
        raise _http_error(exc)


@installations_router.post("/{connector_key}/rollback")
def rollback_connector_installation(
    connector_key: str,
    body: RollbackBody,
    workspace_id: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        workspace = resolve_workspace(db, user, workspace_id, require_edit=True)
        installation = _installation_or_404(db, workspace.id, connector_key)
        history = rollback_installation(
            db,
            installation,
            target_version=body.target_version,
            reason="manual",
            automatic=False,
            actor_id=user.id,
            restore_snapshot=body.restore_snapshot,
        )
        payload = {
            "installation": _decorate_item(
                serialize_installation(db, installation, user_id=user.id),
                workspace,
                True,
            ),
            "rollback": {
                "id": history.id,
                "from_version": history.from_version,
                "to_version": history.to_version,
                "reason": history.reason,
                "automatic": bool(history.automatic),
                "restored_configuration": bool(history.restored_configuration),
                "restored_workflows": list(history.restored_workflows_json or []),
                "irreversible_actions": list(history.irreversible_actions_json or []),
                "external_side_effects": list(history.external_side_effects_json or []),
                "created_at": history.created_at.isoformat() if history.created_at else None,
            },
        }
        return ok(payload)
    except ConnectorLifecycleError as exc:
        raise _http_error(exc)


@installations_router.get("/{connector_key}/upgrades")
def list_connector_upgrades(
    connector_key: str,
    workspace_id: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    workspace = resolve_workspace(db, user, workspace_id)
    installation = _installation_or_404(db, workspace.id, connector_key)
    return ok(
        [upgrade_to_dict(db, request) for request in list_upgrade_requests(db, installation.id)]
    )


@installations_router.get("/{connector_key}/history")
def connector_installation_history(
    connector_key: str,
    workspace_id: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    workspace = resolve_workspace(db, user, workspace_id)
    installation = _installation_or_404(db, workspace.id, connector_key)
    return ok(
        {
            "migrations": list_migration_history(db, installation.id),
            "rollbacks": list_rollback_history(db, installation.id),
        }
    )


@installations_router.get("/{connector_key}/rollbacks")
def list_connector_rollbacks(
    connector_key: str,
    workspace_id: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    workspace = resolve_workspace(db, user, workspace_id)
    installation = _installation_or_404(db, workspace.id, connector_key)
    return ok(list_rollback_history(db, installation.id))


# ---------------------------------------------------------------------------
# Upgrade request status / retry / cancel endpoints
# ---------------------------------------------------------------------------


def _request_with_access(
    db: Session, user: User, upgrade_id: str, *, require_edit: bool = False
) -> ConnectorUpgradeRequest:
    request = get_upgrade_request(db, upgrade_id)
    if not workspace_can_view(db, request.workspace_id, user.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector upgrade request not found.")
    if require_edit:
        workspace = resolve_workspace(db, user, request.workspace_id, require_edit=True)
        _ = workspace
    return request


@upgrades_router.get("/{upgrade_id}")
def get_connector_upgrade(
    upgrade_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    request = _request_with_access(db, user, upgrade_id)
    return ok(upgrade_to_dict(db, request))


@upgrades_router.post("/{upgrade_id}/retry")
def retry_connector_upgrade(
    upgrade_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        request = _request_with_access(db, user, upgrade_id, require_edit=True)
        request = retry_upgrade_request(db, request, actor_id=user.id)
        return ok(upgrade_to_dict(db, request))
    except ConnectorLifecycleError as exc:
        raise _http_error(exc)


@upgrades_router.post("/{upgrade_id}/cancel")
def cancel_connector_upgrade(
    upgrade_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        request = _request_with_access(db, user, upgrade_id, require_edit=True)
        request = cancel_upgrade_request(db, request, actor_id=user.id)
        return ok(upgrade_to_dict(db, request))
    except ConnectorLifecycleError as exc:
        raise _http_error(exc)
