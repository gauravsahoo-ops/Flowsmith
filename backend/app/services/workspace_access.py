"""Pure domain workspace and organization membership helpers.

Kept free of FastAPI / HTTPException dependencies so both HTTP routes
(``app.api``) and execution-layer nodes/services (``app.nodes``,
``app.services``) share one canonical access rule without upward imports.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    Organization,
    OrganizationMember,
    User,
    Workspace,
    WorkspaceMember,
)
from app.services.tenants import (
    TENANT_ADMIN_ROLE,
    is_superadmin,
    tenant_for_user,
)

ORG_ADMIN_ROLES = frozenset({"owner", "admin", "founder"})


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
    if org.is_personal and not get_settings().allow_self_service_registration:
        return False
    return bool(organization_roles(db, user) & ORG_ADMIN_ROLES)


def tenant_admin_org_id(db: Session, user: User) -> str | None:
    """Return the user's real tenant id when they are its administrator."""
    if is_superadmin(user):
        return None
    org_id = user_organization_id(db, user)
    if not org_id or not is_organization_admin(db, user):
        return None
    org = db.get(Organization, org_id)
    if org is None or org.is_personal:
        return None
    return org_id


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
    if actor is not None and tenant_admin_org_id(db, actor) == ws.organization_id:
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
