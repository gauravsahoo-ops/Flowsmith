"""Workflow access control (security phase): ownership + sharing.

Rules:
- owner: full access (view, edit, delete, run, share)
- edit share: view + edit + run, no delete/share
- view share: view only
- anyone else: 404 (existence is hidden)
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    Organization,
    OrganizationMember,
    User,
    Workspace,
    WorkspaceMember,
    WorkflowRecord,
    WorkflowShare,
)
from app.services.tenants import (
    TENANT_ADMIN_ROLE,
    is_superadmin,
    tenant_for_user,
    tenant_user_ids,
)

PERMISSION_EDIT = "edit"
PERMISSION_VIEW = "view"
SHARE_PERMISSIONS = (PERMISSION_VIEW, PERMISSION_EDIT)
ORG_ADMIN_ROLES = frozenset({"owner", "admin", "founder"})


def _workflow_in_tenant(db: Session, rec: WorkflowRecord, org_id: str) -> bool:
    if rec.workspace_id:
        workspace = db.get(Workspace, rec.workspace_id)
        if workspace is not None and workspace.organization_id == org_id:
            return True
    owner_org = db.scalar(select(User.organization_id).where(User.id == rec.user_id))
    return owner_org == org_id


def _tenant_workflow_ids(db: Session, org_id: str) -> set[str]:
    """Workflow ids owned by users or workspaces of one tenant."""
    member_ids = tenant_user_ids(db, org_id)
    workspace_ids = select(Workspace.id).where(Workspace.organization_id == org_id)
    stmt = select(WorkflowRecord.id).where(
        WorkflowRecord.deleted_at.is_(None),
        (WorkflowRecord.workspace_id.in_(workspace_ids))
        | (WorkflowRecord.user_id.in_(member_ids or {-1})),
    )
    return set(db.scalars(stmt).all())


def user_organization_id(db: Session, user: User) -> str | None:
    """Primary tenant for account-scoped settings.

    Superadmins are platform-scoped (no tenant). Tenant users resolve their
    non-personal organization; legacy rows fall back to workspace/membership.
    """
    if is_superadmin(user):
        return None
    tenant = tenant_for_user(db, user)
    if tenant is not None:
        return tenant.id
    if user.organization_id:
        return user.organization_id
    if user.workspace_id:
        workspace = db.get(Workspace, user.workspace_id)
        if workspace is not None:
            return workspace.organization_id
    membership_org = db.scalar(
        select(OrganizationMember.organization_id)
        .where(OrganizationMember.user_id == user.id)
        .order_by(OrganizationMember.id)
    )
    return membership_org


def organization_roles(db: Session, user: User) -> set[str]:
    """Role and permission strings the user holds in their primary tenant."""
    if is_superadmin(user):
        return {"superadmin", "admin", "owner"}
    org_id = user_organization_id(db, user)
    if not org_id:
        return set()
    roles: set[str] = set()
    if (user.role or "").lower() == TENANT_ADMIN_ROLE:
        roles.add("admin")
    member = db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.user_id == user.id,
        )
    )
    if member is not None:
        roles.add((member.role or "").lower())
        roles.add((member.permission or "").lower())
    return {role for role in roles if role}


def is_organization_admin(db: Session, user: User) -> bool:
    if is_superadmin(user):
        return True
    org_id = user_organization_id(db, user)
    if not org_id:
        return False
    org = db.get(Organization, org_id)
    if org is None:
        return False
    # Personal organizations are not tenants and never grant tenant access.
    # In self-service installations they keep the legacy single-account admin
    # boundary so existing standalone accounts remain usable; production
    # disables self-service registration and blocks tenantless logins.
    if org.is_personal and not get_settings().allow_self_service_registration:
        return False
    return bool(organization_roles(db, user) & ORG_ADMIN_ROLES)


def _tenant_admin_org_id(db: Session, user: User) -> str | None:
    """Return the user's real tenant id when they are its administrator.

    Personal organizations are intentionally excluded: in self-service
    installations every account owns one, and it must not behave like a
    tenant-wide grant for shared workflows or workspaces.
    """
    if is_superadmin(user):
        return None
    org_id = user_organization_id(db, user)
    if not org_id or not is_organization_admin(db, user):
        return None
    org = db.get(Organization, org_id)
    if org is None or org.is_personal:
        return None
    return org_id


def require_organization_admin(db: Session, user: User) -> str:
    """Return the caller's tenant id or raise.

    Superadmins have no single tenant; callers that support them should use
    ``require_tenant_admin`` with an explicit tenant id instead.
    """
    if is_superadmin(user):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Choose a tenant first.",
        )
    org_id = user_organization_id(db, user)
    if not org_id:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "A tenant is required to change account settings.",
        )
    if not is_organization_admin(db, user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Tenant administrator access is required.",
        )
    return org_id


def organization_user_ids(db: Session, user: User) -> set[int]:
    """Ids visible in the caller's tenant scope.

    Superadmins see every account; a tenant admin/staff sees their tenant;
    a user with no tenant sees only their own account.
    """
    if is_superadmin(user):
        return set(db.scalars(select(User.id)).all())
    org_id = user_organization_id(db, user)
    if not org_id:
        return {user.id}
    return tenant_user_ids(db, org_id) or {user.id}


def validate_connector_ownership(
    db: Session, user_id: int, nodes: Any
) -> None:
    """Reject nodes that use a generated connector owned by another account."""
    from app.models import GeneratedConnector

    hidden = set(
        db.scalars(
            select(GeneratedConnector.connector_key).where(
                GeneratedConnector.user_id != user_id
            )
        ).all()
    )
    if not hidden:
        return
    for node in nodes or []:
        node_type = (
            node.get("type") if isinstance(node, dict) else getattr(node, "type", None)
        )
        if node_type in hidden:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "Workflow references a connector owned by another account.",
            )


def require_instance_admin(user: User) -> User:
    """Guard global infrastructure actions (packs, maintenance, registry)."""
    if not is_superadmin(user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Platform superadmin access is required.",
        )
    return user


def workspace_can_view(db: Session, ws_id: str, user_id: int) -> bool:
    """View access to a workspace.

    Superadmins see every workspace and tenant admins see every workspace in
    their tenant. Otherwise the creator and explicit members have access, and
    other members of the owning organization see non-private workspaces.
    """
    ws = db.get(Workspace, ws_id)
    if ws is None:
        return False
    actor = db.get(User, user_id)
    if actor is not None and is_superadmin(actor):
        return True
    if actor is not None and _tenant_admin_org_id(db, actor) == ws.organization_id:
        return True
    if ws.creator_id == user_id:
        return True
    member = db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == ws_id,
            WorkspaceMember.user_id == user_id,
        )
    )
    if member is not None:
        return True
    if ws.is_private:
        return False
    org_member = db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == ws.organization_id,
            OrganizationMember.user_id == user_id,
        )
    )
    return org_member is not None


def workspace_can_edit(db: Session, ws_id: str, user_id: int) -> bool:
    """Edit grant for a workspace.

    Superadmins and the workspace's tenant admin may edit anything in their
    scope. Otherwise the creator and explicit members with edit rights win;
    organization-level edit grants apply only to non-private workspaces.
    """
    ws = db.get(Workspace, ws_id)
    if ws is None:
        return False
    actor = db.get(User, user_id)
    if actor is not None and is_superadmin(actor):
        return True
    if actor is not None and _tenant_admin_org_id(db, actor) == ws.organization_id:
        return True
    if ws.creator_id == user_id:
        return True
    member = db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == ws_id,
            WorkspaceMember.user_id == user_id,
        )
    )
    if member is not None:
        return (member.role or "") in ("owner", "admin", "editor") or (member.permission or "") in ("edit", "admin")
    if ws.is_private:
        return False
    org_member = db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == ws.organization_id,
            OrganizationMember.user_id == user_id,
        )
    )
    if org_member is None:
        return False
    return (org_member.role or "") in ("owner", "admin", "founder") or (org_member.permission or "") in ("edit", "admin")


def permission_for_user_id(db: Session, workflow_id: str, user_id: int) -> str | None:
    """id-only mirror of ``get_permission`` (worker/tool contexts have no
    ``User`` object). Identical rules: owner, then explicit workflow share;
    soft-deleted workflows are invisible."""
    rec = db.get(WorkflowRecord, workflow_id)
    if rec is None or rec.deleted_at is not None:
        return None
    if rec.user_id == user_id:
        return "owner"
    share = db.scalar(
        select(WorkflowShare).where(
            WorkflowShare.workflow_id == workflow_id,
            WorkflowShare.user_id == user_id,
        )
    )
    return share.permission if share is not None else None


def get_permission(db: Session, workflow_id: str, user: User) -> str | None:
    """'owner' | 'edit' | 'view' | None (no access).

    Superadmins and the workflow's tenant admin get owner-level access.
    Deleted (soft-deleted) workflows are invisible: None, so every caller
    404s instead of seeing or mutating a dead workflow.
    """
    rec = db.get(WorkflowRecord, workflow_id)
    if rec is None or rec.deleted_at is not None:
        return None
    if is_superadmin(user):
        return "owner"
    org_id = _tenant_admin_org_id(db, user)
    if org_id and _workflow_in_tenant(db, rec, org_id):
        return "owner"
    if rec.user_id == user.id:
        return "owner"
    share = db.scalar(
        select(WorkflowShare).where(
            WorkflowShare.workflow_id == workflow_id,
            WorkflowShare.user_id == user.id,
        )
    )
    return share.permission if share is not None else None


def get_workflow(
    db: Session,
    workflow_id: str,
    user: User,
    *,
    require_edit: bool = False,
    for_update: bool = False,
) -> WorkflowRecord:
    """Fetch a workflow the user may access; 404 hides existence.

    ``for_update`` takes a row lock so a read-modify-write sequence
    (notably workflow save/version bumping) is serialized across workers.
    """
    permission = get_permission(db, workflow_id, user)
    if permission is None or (require_edit and permission == PERMISSION_VIEW):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow not found.")
    if for_update:
        rec = db.scalar(
            select(WorkflowRecord)
            .where(WorkflowRecord.id == workflow_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    else:
        rec = db.get(WorkflowRecord, workflow_id)
    if rec is None or rec.deleted_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow not found.")
    return rec


def is_owner(db: Session, workflow_id: str, user: User) -> bool:
    return get_permission(db, workflow_id, user) == "owner"


def owned_ids(db: Session, user: User) -> set[str]:
    """Ids of workflows the user owns (deleted excluded).

    Tenant admins own their tenant's workflows for management purposes;
    superadmins own the whole installation.
    """
    if is_superadmin(user):
        return set(
            db.scalars(
                select(WorkflowRecord.id).where(WorkflowRecord.deleted_at.is_(None))
            ).all()
        )
    org_id = _tenant_admin_org_id(db, user)
    if org_id:
        return _tenant_workflow_ids(db, org_id)
    return set(
        db.scalars(
            select(WorkflowRecord.id).where(
                WorkflowRecord.user_id == user.id,
                WorkflowRecord.deleted_at.is_(None),
            )
        ).all()
    )


def accessible_ids_select(db: Session, user: User) -> Any:
    """SQL source of workflow ids the user owns or can view.

    List endpoints use this directly in ``IN (subquery)`` so a tenant with
    tens of thousands of workflows never materializes every id in Python.
    """
    owned = select(WorkflowRecord.id).where(
        WorkflowRecord.user_id == user.id,
        WorkflowRecord.deleted_at.is_(None),
    )
    if is_superadmin(user):
        return select(WorkflowRecord.id).where(WorkflowRecord.deleted_at.is_(None))
    org_id = _tenant_admin_org_id(db, user)
    if org_id:
        member_ids = tenant_user_ids(db, org_id)
        workspace_ids = select(Workspace.id).where(
            Workspace.organization_id == org_id
        )
        return select(WorkflowRecord.id).where(
            WorkflowRecord.deleted_at.is_(None),
            (WorkflowRecord.workspace_id.in_(workspace_ids))
            | (WorkflowRecord.user_id.in_(member_ids or {-1})),
        )
    # Shared workflows: also check the parent workflow isn't soft-deleted.
    shared = (
        select(WorkflowShare.workflow_id)
        .join(WorkflowRecord, WorkflowShare.workflow_id == WorkflowRecord.id)
        .where(
            WorkflowShare.user_id == user.id,
            WorkflowRecord.deleted_at.is_(None),
        )
    )
    return owned.union(shared)


def accessible_ids(db: Session, user: User) -> set[str]:
    """Ids of all workflows the user owns or can view (deleted excluded)."""
    return set(db.scalars(accessible_ids_select(db, user)).all())


def editable_ids(db: Session, user: User) -> set[str]:
    """Ids the user may edit (owner or edit share, deleted excluded)."""
    if is_superadmin(user):
        return accessible_ids(db, user)
    if _tenant_admin_org_id(db, user):
        return accessible_ids(db, user)
    owned = set(
        db.scalars(
            select(WorkflowRecord.id).where(
                WorkflowRecord.user_id == user.id,
                WorkflowRecord.deleted_at.is_(None),
            )
        ).all()
    )
    shared = set(
        db.scalars(
            select(WorkflowShare.workflow_id)
            .join(WorkflowRecord, WorkflowShare.workflow_id == WorkflowRecord.id)
            .where(
                WorkflowShare.user_id == user.id,
                WorkflowShare.permission == PERMISSION_EDIT,
                WorkflowRecord.deleted_at.is_(None),
            )
        ).all()
    )
    return owned | shared


def batch_permissions(db: Session, workflow_ids: set[str], user: User) -> dict[str, str]:
    """Return {workflow_id: permission} for all given workflows in 2 queries
    instead of 2*N. Ownership is checked in Python (already in accessible_ids),
    shares are bulk-loaded."""
    if not workflow_ids:
        return {}
    if is_superadmin(user):
        return {workflow_id: "owner" for workflow_id in workflow_ids}
    org_id = _tenant_admin_org_id(db, user)
    tenant_ids: set[str] = set()
    if org_id:
        tenant_ids = _tenant_workflow_ids(db, org_id) & workflow_ids
    # Owned workflows
    owned = set(
        db.scalars(
            select(WorkflowRecord.id).where(
                WorkflowRecord.id.in_(workflow_ids),
                WorkflowRecord.user_id == user.id,
                WorkflowRecord.deleted_at.is_(None),
            )
        ).all()
    )
    # Shared workflows
    shares = db.execute(
        select(WorkflowShare.workflow_id, WorkflowShare.permission).where(
            WorkflowShare.workflow_id.in_(workflow_ids),
            WorkflowShare.user_id == user.id,
        )
    ).all()
    result: dict[str, str] = {}
    for wf_id in tenant_ids:
        result[wf_id] = "owner"
    for wf_id in owned:
        result[wf_id] = "owner"
    for wf_id, perm in shares:
        if wf_id not in result:  # owner takes precedence
            result[wf_id] = perm
    return result
