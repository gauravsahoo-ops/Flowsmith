"""Per-workspace connector installations, pins and update detection."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session, defer

from app.connectors.versioning.semver import compare_versions, is_valid_semver, latest_version
from app.models import (
    ConnectorInstallation,
    ConnectorRelease,
    ConnectorUpgradeRequest,
    ConnectorUserPreference,
    ConnectorWorkflowDependency,
    Organization,
    OrganizationMember,
    User,
    WorkflowRecord,
    Workspace,
    WorkspaceMember,
)
from app.models.connector_lifecycle import (
    INSTALLATION_STATUS_ACTIVE,
    RELEASE_STATUS_ACTIVE,
    RELEASE_STATUS_DEPRECATED,
    RELEASE_STATUS_EOL,
    RELEASE_STATUS_YANKED,
    UPGRADE_ACTIVE_STATUSES,
)
from app.services.connector_errors import (
    ConnectorInstallationNotFoundError,
    ConnectorNotFoundError,
    ConnectorPermissionError,
    ConnectorReleaseNotFoundError,
    ConnectorValidationError,
)
from app.services.connector_releases import (
    ensure_baseline_release,
    ensure_release_for_definition,
    get_release,
    latest_release,
    release_to_dict,
)
from app.services.workspace_access import (
    tenant_admin_org_id,
    tenant_for_user,
    workspace_can_view,
)
from app.services.tenants import ensure_tenant_workspace, is_superadmin

logger = logging.getLogger("connector_installations")


def utcnow() -> datetime:
    return datetime.now(UTC)


def workspace_can_edit_connector(db: Session, ws: Workspace, user: User) -> bool:
    if is_superadmin(user):
        return True
    if tenant_admin_org_id(db, user) == ws.organization_id:
        return True
    if ws.creator_id == user.id:
        return True
    member = db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == ws.id,
            WorkspaceMember.user_id == user.id,
        )
    )
    if member is not None and (
        (member.role or "") in ("owner", "admin", "editor")
        or (member.permission or "") in ("edit", "admin")
    ):
        return True
    if ws.is_private:
        return False
    org_member = db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == ws.organization_id,
            OrganizationMember.user_id == user.id,
        )
    )
    return bool(
        org_member is not None
        and (
            (org_member.role or "") in ("owner", "admin", "founder")
            or (org_member.permission or "") in ("edit", "admin")
        )
    )


def workspace_editability_map(
    db: Session, workspaces: list[Workspace], user: User
) -> dict[str, bool]:
    """Batch equivalent of ``workspace_can_edit_connector`` for list views."""
    if not workspaces:
        return {}
    if is_superadmin(user):
        return {ws.id: True for ws in workspaces}
    admin_org_id = tenant_admin_org_id(db, user)
    result: dict[str, bool] = {}
    pending: list[Workspace] = []
    for ws in workspaces:
        if admin_org_id == ws.organization_id or ws.creator_id == user.id:
            result[ws.id] = True
        else:
            pending.append(ws)
    if not pending:
        return result

    member_rows = db.execute(
        select(
            WorkspaceMember.workspace_id,
            WorkspaceMember.role,
            WorkspaceMember.permission,
        ).where(
            WorkspaceMember.workspace_id.in_([ws.id for ws in pending]),
            WorkspaceMember.user_id == user.id,
        )
    ).all()
    editable_member_ws = {
        row[0]
        for row in member_rows
        if (row[1] or "") in ("owner", "admin", "editor")
        or (row[2] or "") in ("edit", "admin")
    }
    remaining: list[Workspace] = []
    for ws in pending:
        if ws.id in editable_member_ws:
            result[ws.id] = True
        else:
            remaining.append(ws)
    if not remaining:
        return result

    public_org_ids = {ws.organization_id for ws in remaining if not ws.is_private}
    editable_org_ids: set[str] = set()
    if public_org_ids:
        org_rows = db.execute(
            select(
                OrganizationMember.organization_id,
                OrganizationMember.role,
                OrganizationMember.permission,
            ).where(
                OrganizationMember.organization_id.in_(public_org_ids),
                OrganizationMember.user_id == user.id,
            )
        ).all()
        editable_org_ids = {
            row[0]
            for row in org_rows
            if (row[1] or "") in ("owner", "admin", "founder")
            or (row[2] or "") in ("edit", "admin")
        }
    for ws in remaining:
        result[ws.id] = bool(not ws.is_private and ws.organization_id in editable_org_ids)
    return result


def ensure_personal_workspace(db: Session, user: User) -> Workspace:
    ws_id = f"ws_personal_{user.id}"
    workspace = db.get(Workspace, ws_id)
    if workspace is not None:
        return workspace
    org_id = f"org_personal_{user.id}"
    org = db.get(Organization, org_id)
    if org is None:
        org = Organization(
            id=org_id,
            name=f"Personal ({user.email or user.id})",
            founder_id=user.id,
            is_public=False,
            is_personal=True,
        )
        db.add(org)
        db.flush()
        db.add(
            OrganizationMember(
                organization_id=org.id, user_id=user.id, role="admin", permission="admin"
            )
        )
    workspace = Workspace(
        id=ws_id,
        name="Personal",
        description="Default personal workspace",
        organization_id=org.id,
        creator_id=user.id,
        is_private=True,
    )
    db.add(workspace)
    db.flush()
    db.add(
        WorkspaceMember(
            workspace_id=workspace.id, user_id=user.id, role="admin", permission="edit"
        )
    )
    if not user.organization_id:
        user.organization_id = org.id
    if not user.workspace_id:
        user.workspace_id = workspace.id
    return workspace


def resolve_workspace(
    db: Session,
    user: User,
    requested_workspace_id: str | None = None,
    *,
    require_edit: bool = False,
) -> Workspace:
    """Resolve the caller's workspace with tenant isolation + RBAC checks."""
    workspace: Workspace | None = None
    if requested_workspace_id:
        workspace = db.get(Workspace, str(requested_workspace_id))
        if workspace is None:
            raise ConnectorInstallationNotFoundError("Workspace not found.")
        if not is_superadmin(user):
            tenant = tenant_for_user(db, user)
            allowed_tenant = tenant.id if tenant is not None else None
            if allowed_tenant and workspace.organization_id != allowed_tenant and workspace.organization_id != user_organization_id_safe(db, user):
                raise ConnectorInstallationNotFoundError("Workspace not found.")
            if not workspace_can_view(db, workspace.id, user.id):
                raise ConnectorInstallationNotFoundError("Workspace not found.")
    else:
        tenant = tenant_for_user(db, user)
        if tenant is not None:
            # Match the workflow default workspace (_tenant_default_workspace_id)
            # so tenant staff always see/manage the installations where their
            # workflows actually live, even if user.workspace_id is stale.
            workspace = ensure_tenant_workspace(db, tenant, tenant.founder_id)
        else:
            if user.workspace_id:
                candidate = db.get(Workspace, user.workspace_id)
                if candidate is not None and workspace_can_view(db, candidate.id, user.id):
                    workspace = candidate
            if workspace is None:
                workspace = ensure_personal_workspace(db, user)
    if require_edit and not workspace_can_edit_connector(db, workspace, user):
        raise ConnectorPermissionError("Workspace edit access is required for this connector action.")
    return workspace


def accessible_workspaces_for_user(db: Session, user: User) -> list[Workspace]:
    """Workspaces whose connector installations the caller may view."""
    if is_superadmin(user):
        return list(db.scalars(select(Workspace).order_by(Workspace.created_at)).all())
    tenant = tenant_for_user(db, user)
    if tenant is not None:
        if tenant_admin_org_id(db, user) == tenant.id:
            return list(
                db.scalars(
                    select(Workspace)
                    .where(Workspace.organization_id == tenant.id)
                    .order_by(Workspace.created_at)
                ).all()
            )
        member_ids = set(
            db.scalars(
                select(WorkspaceMember.workspace_id).where(
                    WorkspaceMember.user_id == user.id
                )
            ).all()
        )
        created_ids = set(
            db.scalars(
                select(Workspace.id).where(Workspace.creator_id == user.id)
            ).all()
        )
        public_ids = set(
            db.scalars(
                select(Workspace.id).where(
                    Workspace.organization_id == tenant.id,
                    Workspace.is_private.is_(False),
                )
            ).all()
        )
        allowed = member_ids | created_ids | public_ids
        if not allowed:
            return [ensure_tenant_workspace(db, tenant, tenant.founder_id)]
        return list(
            db.scalars(
                select(Workspace)
                .where(Workspace.id.in_(allowed), Workspace.organization_id == tenant.id)
                .order_by(Workspace.created_at)
            ).all()
        )
    # Personal / legacy accounts: creator, explicit member, or non-private org workspace.
    created_ids = set(db.scalars(select(Workspace.id).where(Workspace.creator_id == user.id)).all())
    member_ids = set(
        db.scalars(
            select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == user.id)
        ).all()
    )
    org_ids = set(
        db.scalars(
            select(OrganizationMember.organization_id).where(
                OrganizationMember.user_id == user.id
            )
        ).all()
    )
    public_ids = set()
    if org_ids:
        public_ids = set(
            db.scalars(
                select(Workspace.id).where(
                    Workspace.organization_id.in_(org_ids),
                    Workspace.is_private.is_(False),
                )
            ).all()
        )
    allowed = created_ids | member_ids | public_ids
    if user.workspace_id:
        allowed.add(user.workspace_id)
    if not allowed:
        workspace = ensure_personal_workspace(db, user)
        return [workspace]
    workspaces = list(
        db.scalars(
            select(Workspace).where(Workspace.id.in_(allowed)).order_by(Workspace.created_at)
        ).all()
    )
    if not workspaces:
        return [ensure_personal_workspace(db, user)]
    return workspaces


def user_organization_id_safe(db: Session, user: User) -> str | None:
    if user.organization_id:
        return user.organization_id
    if user.workspace_id:
        workspace = db.get(Workspace, user.workspace_id)
        if workspace is not None:
            return workspace.organization_id
    return None


# ---------------------------------------------------------------------------
# Connector/node resolution helpers
# ---------------------------------------------------------------------------


def _node_type_map() -> dict[str, str]:
    from app.connectors import ensure_builtin_connectors, get_registry

    ensure_builtin_connectors()
    registry = get_registry()
    mapping: dict[str, str] = {}
    for info in registry.list_all():
        mapping[info.connector_id] = info.connector_id
        for node_type in info.node_types:
            mapping.setdefault(node_type, info.connector_id)
    for definition in registry.list_definitions():
        for operation in definition.operations.values():
            for node_type in getattr(operation, "node_types", None) or []:
                mapping.setdefault(node_type, definition.connector_key)
        for trigger in definition.triggers.values():
            for node_type in getattr(trigger, "node_types", None) or []:
                mapping.setdefault(node_type, definition.connector_key)
    return mapping


def _builtin_node_type(node_type: str) -> bool:
    try:
        from app.nodes.registry import get as get_node_cls

        return get_node_cls(node_type) is not None
    except Exception:
        return False


def node_type_map() -> dict[str, str]:
    return _node_type_map()


def connector_key_for_node_type(node_type: str, version: str | None = None) -> str | None:
    mapping = _node_type_map()
    if node_type in mapping:
        return mapping[node_type]
    from app.connectors import get_registry

    return get_registry().find_connector_key_for_node_type(node_type, version)


def latest_available_version(db: Session, connector_key: str) -> str | None:
    row = latest_release(db, connector_key, statuses=(RELEASE_STATUS_ACTIVE,))
    if row is None:
        row = latest_release(
            db,
            connector_key,
            statuses=(RELEASE_STATUS_ACTIVE, RELEASE_STATUS_DEPRECATED),
        )
    return row.version if row is not None else None


def ensure_known_connector(db: Session, connector_key: str) -> None:
    from app.connectors import ensure_builtin_connectors, get_registry

    ensure_builtin_connectors()
    registry = get_registry()
    if registry.get_definition(connector_key) is not None:
        return
    has_release = db.scalar(
        select(ConnectorRelease.id).where(ConnectorRelease.connector_key == connector_key).limit(1)
    )
    if has_release is None:
        raise ConnectorNotFoundError(f"Connector '{connector_key}' not found.")


def resolve_default_version(
    db: Session,
    connector_key: str,
    workspace: Workspace | None = None,
    *,
    user_id: int | None = None,
    ensure_release: bool = True,
) -> str | None:
    """Default version for a new workflow node.

    A user's explicit preferred version (if valid and published) wins over the
    workspace installation default. Without a user preference, an existing
    workspace installation's active version wins. Otherwise the latest
    published active release is used; legacy databases bootstrap the baseline
    only when the connector has no release history.
    """
    if workspace is not None and user_id is not None:
        preference = get_user_preference(db, workspace.id, user_id, connector_key)
        preferred = preference.preferred_version if preference is not None else None
        if preferred and is_valid_semver(preferred):
            release = get_release(db, connector_key, preferred)
            if release is not None and release.status != RELEASE_STATUS_YANKED:
                return release.version
    if workspace is not None:
        installation = get_installation(db, workspace.id, connector_key)
        if installation is not None:
            return installation.active_version
    row = latest_release(db, connector_key, statuses=(RELEASE_STATUS_ACTIVE,))
    if row is None:
        row = latest_release(
            db, connector_key, statuses=(RELEASE_STATUS_ACTIVE, RELEASE_STATUS_DEPRECATED)
        )
    if row is not None:
        return row.version
    if ensure_release:
        release = ensure_baseline_release(db, connector_key)
        if release is not None:
            return release.version
        from app.connectors import ensure_builtin_connectors, get_registry

        ensure_builtin_connectors()
        definition = get_registry().get_definition(connector_key)
        if definition is not None:
            legacy = ensure_release_for_definition(db, connector_key, definition.connector_version)
            if legacy is not None:
                return legacy.version
    return None


def get_installation(db: Session, workspace_id: str, connector_key: str) -> ConnectorInstallation | None:
    return db.scalar(
        select(ConnectorInstallation).where(
            ConnectorInstallation.workspace_id == workspace_id,
            ConnectorInstallation.connector_key == connector_key,
        )
    )


def ensure_installation(
    db: Session,
    workspace: Workspace,
    connector_key: str,
    *,
    version: str | None = None,
    user_id: int | None = None,
    commit: bool = False,
) -> ConnectorInstallation:
    existing = get_installation(db, workspace.id, connector_key)
    if existing is not None:
        return existing
    ensure_known_connector(db, connector_key)
    target_version = version
    if target_version is None:
        # Prefer the version already used by workflows in this workspace.
        pinned_versions = [
            str(v)
            for v in db.scalars(
                select(ConnectorWorkflowDependency.connector_version).where(
                    ConnectorWorkflowDependency.workspace_id == workspace.id,
                    ConnectorWorkflowDependency.connector_key == connector_key,
                )
            ).all()
            if is_valid_semver(str(v))
        ]
        target_version = latest_version(pinned_versions)
    if target_version is None:
        target_version = latest_available_version(db, connector_key)
    if target_version is None:
        target_version = resolve_default_version(db, connector_key, None)
    if target_version is None:
        raise ConnectorNotFoundError(f"Connector '{connector_key}' has no available release.")
    release = get_release(db, connector_key, target_version)
    if release is None:
        release = ensure_release_for_definition(db, connector_key, target_version)
    if release is None:
        raise ConnectorReleaseNotFoundError(
            f"Connector release {connector_key}@{target_version} was not found."
        )
    if release.status == RELEASE_STATUS_YANKED and version is None:
        raise ConnectorValidationError(
            f"Connector release {connector_key}@{target_version} is yanked and cannot be installed."
        )
    row = ConnectorInstallation(
        id=f"cinst_{uuid.uuid4().hex[:12]}",
        organization_id=workspace.organization_id,
        workspace_id=workspace.id,
        connector_key=connector_key,
        active_version=target_version,
        previous_version=None,
        status=INSTALLATION_STATUS_ACTIVE,
        installed_by=user_id,
        created_at=utcnow(),
        updated_at=utcnow(),
    )
    db.add(row)
    db.flush()
    if commit:
        db.commit()
        db.refresh(row)
    return row


# ---------------------------------------------------------------------------
# Workflow dependency indexing
# ---------------------------------------------------------------------------


def config_hash(parameters: dict[str, Any] | None) -> str:
    encoded = json.dumps(parameters or {}, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def sync_workflow_dependencies(
    db: Session,
    workflow_id: str,
    data: dict[str, Any] | None,
    workspace_id: str | None,
    *,
    node_type_mapping: dict[str, str] | None = None,
) -> int:
    """Replace the indexed connector pins for one workflow."""
    db.execute(
        delete(ConnectorWorkflowDependency).where(
            ConnectorWorkflowDependency.workflow_id == workflow_id
        )
    )
    effective_workspace_id = workspace_id
    if not effective_workspace_id:
        owner_workspace = db.scalar(
            select(User.workspace_id)
            .join(WorkflowRecord, WorkflowRecord.user_id == User.id)
            .where(WorkflowRecord.id == workflow_id)
        )
        effective_workspace_id = owner_workspace
    nodes = (data or {}).get("nodes") if isinstance(data, dict) else None
    if not isinstance(nodes, list) or not nodes:
        return 0
    mapping = node_type_mapping if node_type_mapping is not None else _node_type_map()
    default_versions: dict[str, str | None] = {}
    versions_by_connector: dict[str, list[str]] = {}
    count = 0
    now = utcnow()
    for node in nodes:
        if not isinstance(node, dict):
            continue
        node_type = str(node.get("type") or "")
        if not node_type:
            continue
        # Mirrors the engine: a registered node class always wins, so it is
        # not a connector dependency even when a catalog connector shares the
        # node type.
        if _builtin_node_type(node_type):
            continue
        connector_key = mapping.get(node_type)
        if connector_key is None:
            connector_key = connector_key_for_node_type(
                node_type, str(node.get("connector_version") or "") or None
            )
        if connector_key is None:
            continue
        version = str(node.get("connector_version") or "").strip()
        if not version:
            if connector_key not in default_versions:
                default_versions[connector_key] = resolve_default_version(
                    db, connector_key, None, ensure_release=False
                )
            version = default_versions[connector_key] or ""
        if not version:
            continue
        raw_parameters = node.get("parameters")
        parameters: dict[str, Any] = raw_parameters if isinstance(raw_parameters, dict) else {}
        operation = str(parameters.get("operation") or parameters.get("trigger") or "").strip() or None
        db.add(
            ConnectorWorkflowDependency(
                id=f"cwd_{uuid.uuid4().hex[:12]}",
                workflow_id=workflow_id,
                workspace_id=effective_workspace_id,
                connector_key=connector_key,
                node_id=str(node.get("id") or "")[:128],
                node_type=node_type[:128],
                connector_version=version,
                operation=operation[:128] if operation else None,
                config_hash=config_hash(parameters),
                created_at=now,
                updated_at=now,
            )
        )
        versions_by_connector.setdefault(connector_key, []).append(version)
        count += 1
    if effective_workspace_id and versions_by_connector:
        workspace = db.get(Workspace, effective_workspace_id)
        if workspace is not None:
            for connector_key, versions in versions_by_connector.items():
                if get_installation(db, workspace.id, connector_key) is not None:
                    continue
                chosen = latest_version(versions) or versions[0]
                try:
                    ensure_installation(
                        db,
                        workspace,
                        connector_key,
                        version=chosen,
                        user_id=None,
                        commit=False,
                    )
                except Exception:
                    logger.debug("installation auto-create skipped for %s", connector_key)
    return count


def remove_workflow_dependencies(db: Session, workflow_id: str) -> None:
    db.execute(
        delete(ConnectorWorkflowDependency).where(
            ConnectorWorkflowDependency.workflow_id == workflow_id
        )
    )


def backfill_connector_dependencies(
    db: Session, connector_key: str | None = None
) -> int:
    """Index pins only for workflows that lack dependency rows (safety net)."""
    mapping = _node_type_map()
    candidate_types = sorted(
        node_type
        for node_type, key in mapping.items()
        if not _builtin_node_type(node_type)
        and (connector_key is None or key == connector_key)
    )
    if not candidate_types:
        return 0

    if db.get_bind().dialect.name == "postgresql":
        dep_condition = "d.workflow_id = w.id"
        params: dict[str, Any] = {"types": candidate_types}
        if connector_key is not None:
            dep_condition += " AND d.connector_key = :connector_key"
            params["connector_key"] = connector_key
        candidate_ids = list(
            db.scalars(
                text(
                    f"""
                    SELECT w.id
                    FROM workflows w
                    WHERE w.deleted_at IS NULL
                      AND NOT EXISTS (
                          SELECT 1 FROM connector_workflow_dependencies d
                          WHERE {dep_condition}
                      )
                      AND EXISTS (
                          SELECT 1
                          FROM jsonb_array_elements(
                              COALESCE((w.data::jsonb)->'nodes', '[]'::jsonb)
                          ) AS node
                          WHERE node->>'type' = ANY(:types)
                      )
                    """
                ),
                params,
            ).all()
        )
        records = (
            list(
                db.scalars(
                    select(WorkflowRecord).where(WorkflowRecord.id.in_(candidate_ids))
                ).all()
            )
            if candidate_ids
            else []
        )
    else:
        dep_filter = [ConnectorWorkflowDependency.workflow_id == WorkflowRecord.id]
        if connector_key is not None:
            dep_filter.append(ConnectorWorkflowDependency.connector_key == connector_key)
        has_dependency = select(ConnectorWorkflowDependency.id).where(*dep_filter).exists()
        records = list(
            db.scalars(
                select(WorkflowRecord).where(
                    WorkflowRecord.deleted_at.is_(None),
                    ~has_dependency,
                )
            ).all()
        )
    if not records:
        return 0
    updated = 0
    for record in records:
        sync_workflow_dependencies(
            db,
            record.id,
            record.data or {},
            record.workspace_id,
            node_type_mapping=mapping,
        )
        updated += 1
    if updated:
        db.commit()
    return updated


def dependencies_for_workspace(
    db: Session, workspace_id: str, connector_key: str
) -> list[ConnectorWorkflowDependency]:
    return list(
        db.scalars(
            select(ConnectorWorkflowDependency).where(
                ConnectorWorkflowDependency.workspace_id == workspace_id,
                ConnectorWorkflowDependency.connector_key == connector_key,
            )
        ).all()
    )


def affected_workflow_ids(
    db: Session,
    workspace_id: str,
    connector_key: str,
    *,
    target_version: str | None = None,
) -> list[str]:
    query = select(ConnectorWorkflowDependency.workflow_id).where(
        ConnectorWorkflowDependency.workspace_id == workspace_id,
        ConnectorWorkflowDependency.connector_key == connector_key,
    )
    if target_version is not None:
        query = query.where(ConnectorWorkflowDependency.connector_version != target_version)
    return sorted(set(db.scalars(query).all()))


# ---------------------------------------------------------------------------
# Serialization / decisions
# ---------------------------------------------------------------------------


def active_upgrade_request(db: Session, installation_id: str) -> ConnectorUpgradeRequest | None:
    return db.scalar(
        select(ConnectorUpgradeRequest)
        .where(
            ConnectorUpgradeRequest.installation_id == installation_id,
            ConnectorUpgradeRequest.status.in_(list(UPGRADE_ACTIVE_STATUSES)),
        )
        .order_by(ConnectorUpgradeRequest.created_at.desc())
        .limit(1)
    )


def latest_upgrade_request(db: Session, installation_id: str) -> ConnectorUpgradeRequest | None:
    return db.scalar(
        select(ConnectorUpgradeRequest)
        .where(ConnectorUpgradeRequest.installation_id == installation_id)
        .order_by(ConnectorUpgradeRequest.created_at.desc())
        .limit(1)
    )


def get_user_preference(
    db: Session, workspace_id: str, user_id: int, connector_key: str
) -> ConnectorUserPreference | None:
    return db.scalar(
        select(ConnectorUserPreference).where(
            ConnectorUserPreference.workspace_id == workspace_id,
            ConnectorUserPreference.user_id == user_id,
            ConnectorUserPreference.connector_key == connector_key,
        )
    )


def _ensure_preference_row(
    db: Session, installation: ConnectorInstallation, user_id: int
) -> ConnectorUserPreference:
    row = get_user_preference(db, installation.workspace_id, user_id, installation.connector_key)
    if row is not None:
        return row
    now = utcnow()
    row = ConnectorUserPreference(
        id=f"cupref_{uuid.uuid4().hex[:12]}",
        organization_id=installation.organization_id,
        workspace_id=installation.workspace_id,
        user_id=user_id,
        connector_key=installation.connector_key,
        preferred_version=None,
        deferred_target_version=None,
        deferred_note=None,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    return row


def _effective_preferred_version(
    db: Session, installation: ConnectorInstallation, preference: ConnectorUserPreference | None
) -> str:
    preferred = preference.preferred_version if preference is not None else None
    if preferred and is_valid_semver(preferred):
        release = get_release(db, installation.connector_key, preferred)
        if release is not None and release.status != RELEASE_STATUS_YANKED:
            return release.version
    return installation.active_version


def set_user_preferred_version(
    db: Session,
    installation: ConnectorInstallation,
    *,
    user_id: int,
    preferred_version: str | None,
) -> ConnectorUserPreference:
    """Set (or clear) a user's personal default version for new workflow nodes."""
    row = _ensure_preference_row(db, installation, user_id)
    if preferred_version in (None, ""):
        row.preferred_version = None
        row.updated_at = utcnow()
        db.commit()
        db.refresh(row)
        return row
    version = str(preferred_version).strip()
    release = get_release(db, installation.connector_key, version)
    if release is None:
        raise ConnectorReleaseNotFoundError(
            f"Connector release {installation.connector_key}@{version} was not found."
        )
    if release.status == RELEASE_STATUS_YANKED:
        raise ConnectorValidationError("Yanked connector releases cannot be selected.")
    row.preferred_version = release.version
    if row.deferred_target_version and compare_versions(release.version, row.deferred_target_version) >= 0:
        row.deferred_target_version = None
        row.deferred_note = None
    row.updated_at = utcnow()
    db.commit()
    db.refresh(row)
    return row


def record_user_deferral(
    db: Session,
    installation: ConnectorInstallation,
    *,
    target_version: str,
    user_id: int,
    note: str | None = None,
) -> ConnectorUserPreference:
    """Defer update notifications for one user without affecting other members."""
    release = get_release(db, installation.connector_key, target_version)
    if release is None:
        raise ConnectorReleaseNotFoundError(
            f"Connector release {installation.connector_key}@{target_version} was not found."
        )
    preference = get_user_preference(db, installation.workspace_id, user_id, installation.connector_key)
    effective = _effective_preferred_version(db, installation, preference)
    if compare_versions(target_version, effective) <= 0:
        raise ConnectorValidationError(
            "target_version must be newer than your effective connector version."
        )
    row = _ensure_preference_row(db, installation, user_id)
    row.deferred_target_version = target_version
    row.deferred_note = note
    row.updated_at = utcnow()
    db.commit()
    db.refresh(row)
    return row


def _latest_release_row(
    rows: list[ConnectorRelease], *, statuses: tuple[str, ...] | None = None
) -> ConnectorRelease | None:
    best: ConnectorRelease | None = None
    for row in rows:
        if statuses is not None and row.status not in statuses:
            continue
        if best is None or compare_versions(row.version, best.version) > 0:
            best = row
    return best


class _InstallationBatchContext:
    """Preloaded lookup tables so listing installations avoids per-row N+1 queries."""

    def __init__(
        self,
        db: Session,
        installations: list[ConnectorInstallation],
        *,
        user_id: int | None,
        compact: bool = False,
    ) -> None:
        self.compact = compact
        connector_keys = {row.connector_key for row in installations}
        workspace_ids = {row.workspace_id for row in installations}
        installation_ids = {row.id for row in installations}

        self.releases_by_key: dict[str, list[ConnectorRelease]] = {
            key: [] for key in connector_keys
        }
        if connector_keys:
            for release in db.scalars(
                select(ConnectorRelease)
                .options(
                    defer(ConnectorRelease.definition_json),
                    defer(ConnectorRelease.source_json),
                )
                .where(ConnectorRelease.connector_key.in_(connector_keys))
            ).all():
                self.releases_by_key.setdefault(release.connector_key, []).append(release)
        self._release_lookup = {
            (release.connector_key, release.version): release
            for rows in self.releases_by_key.values()
            for release in rows
        }
        self._latest_active = {
            key: _latest_release_row(rows, statuses=(RELEASE_STATUS_ACTIVE,))
            for key, rows in self.releases_by_key.items()
        }
        self._latest_any = {
            key: _latest_release_row(rows, statuses=None)
            for key, rows in self.releases_by_key.items()
        }

        self.preferences: dict[tuple[str, str], ConnectorUserPreference] = {}
        if user_id is not None and workspace_ids and connector_keys:
            for preference in db.scalars(
                select(ConnectorUserPreference).where(
                    ConnectorUserPreference.user_id == user_id,
                    ConnectorUserPreference.workspace_id.in_(workspace_ids),
                    ConnectorUserPreference.connector_key.in_(connector_keys),
                )
            ).all():
                self.preferences[(preference.workspace_id, preference.connector_key)] = preference

        self.upgrades_by_installation: dict[str, list[ConnectorUpgradeRequest]] = {}
        if installation_ids:
            for request in db.scalars(
                select(ConnectorUpgradeRequest)
                .where(ConnectorUpgradeRequest.installation_id.in_(installation_ids))
                .order_by(ConnectorUpgradeRequest.created_at.desc())
            ).all():
                self.upgrades_by_installation.setdefault(request.installation_id, []).append(request)

        self.dependencies: dict[tuple[str, str], list[ConnectorWorkflowDependency]] = {}
        if not compact and workspace_ids and connector_keys:
            for dependency in db.scalars(
                select(ConnectorWorkflowDependency).where(
                    ConnectorWorkflowDependency.workspace_id.in_(workspace_ids),
                    ConnectorWorkflowDependency.connector_key.in_(connector_keys),
                )
            ).all():
                self.dependencies.setdefault(
                    (dependency.workspace_id or "", dependency.connector_key), []
                ).append(dependency)

    def _effective_preferred_version(
        self, installation: ConnectorInstallation, preference: ConnectorUserPreference | None
    ) -> str:
        preferred = preference.preferred_version if preference is not None else None
        if preferred and is_valid_semver(preferred):
            release = self._release_lookup.get((installation.connector_key, preferred))
            if release is not None and release.status != RELEASE_STATUS_YANKED:
                return release.version
        return installation.active_version

    def update_flags(self, installation: ConnectorInstallation) -> tuple[bool, bool]:
        latest_active = self._latest_active.get(installation.connector_key)
        preference = self.preferences.get((installation.workspace_id, installation.connector_key))
        effective_user_version = self._effective_preferred_version(installation, preference)
        user_update_available = bool(
            latest_active is not None
            and compare_versions(latest_active.version, effective_user_version) > 0
        )
        notification_target = (
            latest_active.version if user_update_available and latest_active else None
        )
        update_deferred = bool(
            preference is not None
            and notification_target is not None
            and preference.deferred_target_version == notification_target
        )
        return user_update_available, update_deferred

    def serialize(
        self,
        installation: ConnectorInstallation,
        *,
        include_impacts: bool = False,
    ) -> dict[str, Any]:
        current = self._release_lookup.get(
            (installation.connector_key, installation.active_version)
        )
        latest_active = self._latest_active.get(installation.connector_key)
        latest_any = self._latest_any.get(installation.connector_key)
        latest_display = latest_active or latest_any
        latest_for_update = latest_active or (
            latest_any if latest_any and latest_any.version != installation.active_version else None
        )
        update_available = bool(
            latest_for_update is not None
            and compare_versions(latest_for_update.version, installation.active_version) > 0
            and latest_for_update.status == RELEASE_STATUS_ACTIVE
        )
        update_release = latest_for_update if update_available else None
        preference = self.preferences.get((installation.workspace_id, installation.connector_key))
        user_preferred_version = preference.preferred_version if preference is not None else None
        effective_user_version = self._effective_preferred_version(installation, preference)
        user_update_available = bool(
            latest_active is not None
            and compare_versions(latest_active.version, effective_user_version) > 0
        )
        notification_target = latest_active.version if user_update_available and latest_active else None
        update_deferred = bool(
            preference is not None
            and notification_target is not None
            and preference.deferred_target_version == notification_target
        )
        requests = self.upgrades_by_installation.get(installation.id, [])
        active_request = next(
            (request for request in requests if request.status in UPGRADE_ACTIVE_STATUSES),
            None,
        )
        last_request = active_request or (requests[0] if requests else None)
        deprecated = bool(
            current is not None
            and (
                current.status in (RELEASE_STATUS_DEPRECATED, RELEASE_STATUS_EOL)
                or (current.deprecated_at is not None and current.deprecated_at <= utcnow())
                or (current.eol_at is not None and current.eol_at <= utcnow())
            )
        )
        eol = bool(
            current is not None
            and (
                current.status == RELEASE_STATUS_EOL
                or (current.eol_at is not None and current.eol_at <= utcnow())
            )
        )
        deps = self.dependencies.get(
            (installation.workspace_id, installation.connector_key), []
        )
        workflow_ids = sorted({dep.workflow_id for dep in deps})
        outdated_workflow_ids = sorted(
            {
                dep.workflow_id
                for dep in deps
                if latest_active is not None and dep.connector_version != latest_active.version
            }
        )
        payload: dict[str, Any] = {
            "id": installation.id,
            "organization_id": installation.organization_id,
            "workspace_id": installation.workspace_id,
            "connector_key": installation.connector_key,
            "current_version": installation.active_version,
            "installed_version": installation.active_version,
            "previous_version": installation.previous_version,
            "status": installation.status,
            "latest_version": latest_display.version if latest_display else installation.active_version,
            "latest_active_version": latest_active.version if latest_active else None,
            "update_available": update_available,
            "latest_release": (
                None
                if self.compact
                else (release_to_dict(update_release) if update_release else None)
            ),
            "current_release": (
                None if self.compact else (release_to_dict(current) if current else None)
            ),
            "release_date": current.release_date.isoformat() if current and current.release_date else None,
            "changelog": current.changelog if current else "",
            "deprecated": deprecated,
            "end_of_life": eol,
            "deprecation_message": (
                (current.deprecation_json or {}).get("message") if current else None
            )
            or "",
            "security_advisory": bool(current and (current.security_fixes_json or []))
            or bool(update_release and (update_release.security_fixes_json or [])),
            # Per-user view: effective default + personal notification state.
            "user_preferred_version": user_preferred_version,
            "effective_user_version": effective_user_version,
            "following_workspace_default": not bool(user_preferred_version),
            "user_update_available": user_update_available,
            "decision": "remain" if update_deferred else None,
            "update_deferred": update_deferred,
            "deferred_note": preference.deferred_note if preference is not None else None,
            "affected_workflow_ids": outdated_workflow_ids if latest_active is not None else [],
            "workflow_count": len(workflow_ids),
            "outdated_workflow_count": len(outdated_workflow_ids),
            "active_upgrade": {
                "id": active_request.id,
                "status": active_request.status,
                "current_step": active_request.current_step,
                "progress": active_request.progress,
                "to_version": active_request.to_version,
            }
            if active_request
            else None,
            "last_upgrade": {
                "id": last_request.id,
                "status": last_request.status,
                "from_version": last_request.from_version,
                "to_version": last_request.to_version,
                "completed_at": last_request.completed_at.isoformat() if last_request.completed_at else None,
            }
            if last_request
            else None,
            "installed_by": installation.installed_by,
            "created_at": installation.created_at.isoformat() if installation.created_at else None,
            "updated_at": installation.updated_at.isoformat() if installation.updated_at else None,
            "last_upgraded_at": installation.last_upgraded_at.isoformat() if installation.last_upgraded_at else None,
        }
        if include_impacts:
            payload["dependencies"] = [
                {
                    "workflow_id": dep.workflow_id,
                    "node_id": dep.node_id,
                    "node_type": dep.node_type,
                    "version": dep.connector_version,
                    "operation": dep.operation,
                }
                for dep in deps
            ]
        if self.compact:
            # Lightweight list/notification projection: omit release metadata
            # blobs and workflow impact arrays while keeping every decision
            # flag the summary UIs need.
            for key in (
                "latest_release",
                "current_release",
                "release_date",
                "changelog",
                "affected_workflow_ids",
                "workflow_count",
                "outdated_workflow_count",
            ):
                payload.pop(key, None)
        return payload


def serialize_installation(
    db: Session,
    installation: ConnectorInstallation,
    *,
    user_id: int | None = None,
    include_impacts: bool = False,
    compact: bool = False,
) -> dict[str, Any]:
    context = _InstallationBatchContext(
        db, [installation], user_id=user_id, compact=compact
    )
    return context.serialize(installation, include_impacts=include_impacts)


def serialize_installations(
    db: Session,
    installations: list[ConnectorInstallation],
    *,
    user_id: int | None = None,
    updates_only: bool = False,
    include_impacts: bool = False,
    compact: bool = False,
) -> list[dict[str, Any]]:
    if not installations:
        return []
    context = _InstallationBatchContext(
        db, installations, user_id=user_id, compact=compact
    )
    rows = installations
    if updates_only:
        filtered: list[ConnectorInstallation] = []
        for row in rows:
            user_update_available, update_deferred = context.update_flags(row)
            if user_update_available and not update_deferred:
                filtered.append(row)
        rows = filtered
    return [context.serialize(row, include_impacts=include_impacts) for row in rows]


def list_installations(
    db: Session,
    workspace_id: str,
    *,
    updates_only: bool = False,
    user_id: int | None = None,
    compact: bool = False,
) -> list[dict[str, Any]]:
    rows = list(
        db.scalars(
            select(ConnectorInstallation)
            .where(ConnectorInstallation.workspace_id == workspace_id)
            .order_by(ConnectorInstallation.connector_key)
        ).all()
    )
    return serialize_installations(
        db, rows, user_id=user_id, updates_only=updates_only, compact=compact
    )


def list_installations_for_workspaces(
    db: Session,
    workspace_ids: list[str],
    *,
    updates_only: bool = False,
    user_id: int | None = None,
    compact: bool = False,
) -> list[dict[str, Any]]:
    unique_ids = list(dict.fromkeys(workspace_ids))
    if not unique_ids:
        return []
    rows = list(
        db.scalars(
            select(ConnectorInstallation)
            .where(ConnectorInstallation.workspace_id.in_(unique_ids))
            .order_by(
                ConnectorInstallation.connector_key,
                ConnectorInstallation.workspace_id,
            )
        ).all()
    )
    return serialize_installations(
        db, rows, user_id=user_id, updates_only=updates_only, compact=compact
    )


def installation_workflow_names(db: Session, workflow_ids: list[str]) -> dict[str, str]:
    if not workflow_ids:
        return {}
    rows = db.execute(
        select(WorkflowRecord.id, WorkflowRecord.name).where(WorkflowRecord.id.in_(workflow_ids))
    ).all()
    return {str(row[0]): str(row[1]) for row in rows}
