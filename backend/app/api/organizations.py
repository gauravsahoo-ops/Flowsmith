"""Organization CRUD API endpoints.

Provides list, create, get, update, delete for organizations.
Members can be added/removed from organizations.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.api.common import ok
from app.audit import log_event
from app.config import get_settings
from app.db import get_db
from app.models import (
    BrandingSetting,
    Environment,
    FileRecord,
    Organization,
    OrganizationMember,
    RagCollection,
    User,
    WebAuthnCredential,
    WorkflowRecord,
    Workspace,
    WorkspaceMember,
)
from app.services.tenants import (
    STAFF_ROLE,
    TENANT_ADMIN_ROLE,
    is_superadmin,
    require_superadmin,
    require_tenant_admin,
    tenant_for_user,
    tenant_id_for,
    tenant_role,
)

router = APIRouter()

ORG_CREATED = "organization.created"
ORG_UPDATED = "organization.updated"
ORG_DELETED = "organization.deleted"
ORG_MEMBER_ADDED = "organization.member_added"
ORG_MEMBER_REMOVED = "organization.member_removed"


class OrganizationCreate(BaseModel):
    name: str
    description: str = ""


class OrganizationUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    is_public: bool | None = None
    require_mfa: bool | None = None


class MemberAdd(BaseModel):
    user_id: int
    role: str = "member"
    permission: str = "view"


class MemberUpdate(BaseModel):
    role: str | None = None
    permission: str | None = None


def _require_org_owner(db: Session, org_id: str, user: User) -> Organization:
    """Return the tenant if the caller is its admin, or the platform superadmin."""
    org = db.get(Organization, org_id)
    if org is None or org.is_personal:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tenant not found.")
    if is_superadmin(user):
        return org
    if tenant_id_for(db, user) != org.id or tenant_role(db, user, org) != TENANT_ADMIN_ROLE:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Tenant administrator access is required.",
        )
    return org


@router.get("/api/organizations")
def list_organizations(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    """List the caller's tenant (superadmins see all tenants)."""
    if is_superadmin(user):
        orgs = db.scalars(
            select(Organization)
            .where(Organization.is_personal.is_(False))
            .order_by(Organization.created_at.desc())
        ).all()
    else:
        tenant = tenant_for_user(db, user)
        orgs = [tenant] if tenant is not None else []
    return ok([{
        "id": o.id,
        "name": o.name,
        "short_code": o.short_code,
        "description": o.description,
        "founder_id": o.founder_id,
        "is_public": o.is_public,
        "is_active": bool(o.is_active),
        "require_mfa": bool(o.require_mfa),
        "created_at": str(o.created_at),
    } for o in orgs])


@router.post("/api/organizations")
def create_organization(payload: OrganizationCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    """Direct organization creation is disabled outside the test harness.

    Superadmins create tenants through /api/tenants so the admin account and
    default workspace are provisioned atomically.
    """
    from app.services.tenants import generate_short_code

    if not get_settings().allow_self_service_registration:
        require_superadmin(user)
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Create tenants through POST /api/tenants so the admin account and "
            "default workspace are provisioned atomically.",
        )
    # Legacy/test path: the fixture user creates an organization directly.
    existing = db.execute(
        select(Organization).where(Organization.name == payload.name)
    ).scalar_one_or_none()
    if existing:
        raise HTTPException(status.HTTP_409_CONFLICT, "Organization name already taken.")
    org_id = f"org_{uuid.uuid4().hex[:12]}"
    org = Organization(
        id=org_id,
        name=payload.name,
        description=payload.description,
        short_code=generate_short_code(db, payload.name),
        founder_id=user.id,
        is_public=False,
        is_active=True,
        is_personal=False,
    )
    db.add(org)
    db.flush()
    db.add(
        OrganizationMember(
            organization_id=org_id,
            user_id=user.id,
            role="admin",
            permission="admin",
        )
    )
    if user.organization_id in (None, f"org_personal_{user.id}"):
        user.organization_id = org_id
    db.commit()
    log_event(db, ORG_CREATED, target_type="organization", target_id=org_id, user_id=user.id)
    return ok({"id": org_id, "name": org.name, "short_code": org.short_code})


@router.get("/api/organizations/{org_id}")
def get_organization(org_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    """Get tenant details for members of that tenant."""
    org = db.get(Organization, org_id)
    if org is None or org.is_personal:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tenant not found.")
    if not is_superadmin(user):
        if tenant_id_for(db, user) != org.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Tenant not found.")
    return ok({
        "id": org.id,
        "name": org.name,
        "short_code": org.short_code,
        "description": org.description,
        "founder_id": org.founder_id,
        "is_public": org.is_public,
        "is_active": bool(org.is_active),
        "require_mfa": bool(org.require_mfa),
        "created_at": str(org.created_at),
    })


@router.patch("/api/organizations/{org_id}")
def update_organization(org_id: str, payload: OrganizationUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    """Update organization settings (founder only)."""
    org = _require_org_owner(db, org_id, user)
    if payload.name is not None:
        org.name = payload.name
    if payload.description is not None:
        org.description = payload.description
    if payload.is_public is not None:
        org.is_public = payload.is_public
    if payload.require_mfa is not None:
        was_required = bool(org.require_mfa)
        org.require_mfa = payload.require_mfa
        if payload.require_mfa and not was_required:
            # Enabling the policy invalidates existing bearer tokens for the
            # organization's users so the next request forces a login and the
            # enrollment flow. Disabling the policy does not revoke sessions.
            member_ids = select(OrganizationMember.user_id).where(
                OrganizationMember.organization_id == org_id
            )
            db.execute(
                update(User)
                .where(
                    or_(User.organization_id == org_id, User.id.in_(member_ids)),
                    User.mfa_enabled.is_not(True),
                    ~User.id.in_(select(WebAuthnCredential.user_id)),
                )
                .values(tokens_valid_from=datetime.now(UTC))
            )
    db.commit()
    log_event(
        db,
        ORG_UPDATED,
        target_type="organization",
        target_id=org_id,
        user_id=user.id,
        detail={"require_mfa": bool(org.require_mfa)},
    )
    return ok({
        "id": org.id,
        "name": org.name,
        "require_mfa": bool(org.require_mfa),
    })


@router.delete("/api/organizations/{org_id}")
def delete_organization(org_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    """Delete an organization (platform superadmin only).

    Refuses to delete while its workspaces still contain workflows: those
    rows own credentials, versions, and execution history that must not be
    destroyed implicitly. Empty workspaces and memberships
    are cleaned up with the organization.
    """
    if not get_settings().allow_self_service_registration:
        require_superadmin(user)
    org = _require_org_owner(db, org_id, user)
    ws_ids = list(
        db.scalars(select(Workspace.id).where(Workspace.organization_id == org_id)).all()
    )
    if ws_ids:
        workflow_count = db.scalar(
            select(func.count())
            .select_from(WorkflowRecord)
            .where(WorkflowRecord.workspace_id.in_(ws_ids))
        ) or 0
        if workflow_count:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Delete or move the organization's workflows before deleting it.",
            )
        # Users may still point at a workspace/org directly (legacy fields).
        db.execute(
            update(User)
            .where(User.workspace_id.in_(ws_ids))
            .values(workspace_id=None)
        )
        db.execute(
            update(FileRecord)
            .where(FileRecord.workspace_id.in_(ws_ids))
            .values(workspace_id=None)
        )
        db.execute(
            update(RagCollection)
            .where(RagCollection.workspace_id.in_(ws_ids))
            .values(workspace_id=None)
        )
        db.execute(delete(Environment).where(Environment.workspace_id.in_(ws_ids)))
    db.execute(update(User).where(User.organization_id == org_id).values(organization_id=None))
    db.execute(delete(BrandingSetting).where(BrandingSetting.organization_id == org_id))
    db.execute(delete(WorkspaceMember).where(WorkspaceMember.workspace_id.in_(ws_ids)))
    db.execute(delete(Workspace).where(Workspace.organization_id == org_id))
    db.query(OrganizationMember).where(OrganizationMember.organization_id == org_id).delete()
    db.delete(org)
    db.commit()
    log_event(db, ORG_DELETED, target_type="organization", target_id=org_id, user_id=user.id)
    return ok({"deleted": True})


@router.get("/api/organizations/{org_id}/members")
def list_members(org_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    """List tenant members (tenant admin or platform superadmin)."""
    require_tenant_admin(db, user, org_id)
    members = db.execute(
        select(OrganizationMember).where(OrganizationMember.organization_id == org_id)
    ).scalars().all()
    return ok([{
        "user_id": m.user_id,
        "role": m.role,
        "permission": m.permission,
        "joined_at": str(m.joined_at),
    } for m in members])


@router.post("/api/organizations/{org_id}/members")
def add_member(org_id: str, payload: MemberAdd, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    """Add an existing user to the tenant (tenant admin is staff-only)."""
    org = require_tenant_admin(db, user, org_id)
    assert org is not None
    role = (payload.role or "staff").lower()
    if role == "member":
        role = "staff"
    if role not in {"admin", "staff"}:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "role must be 'admin' or 'staff'.")
    if not is_superadmin(user) and role != "staff":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Tenant admins can add staff accounts only.")
    target_user = db.get(User, payload.user_id)
    if target_user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found.")
    target_org = db.get(Organization, target_user.organization_id) if target_user.organization_id else None
    if (
        target_user.organization_id not in (None, org.id)
        and not (target_org is not None and target_org.is_personal)
    ):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This account already belongs to another tenant.",
        )
    existing = db.execute(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.user_id == payload.user_id,
        )
    ).scalar_one_or_none()
    if existing:
        raise HTTPException(status.HTTP_409_CONFLICT, "User is already a member.")
    member = OrganizationMember(
        organization_id=org_id,
        user_id=payload.user_id,
        role=role,
        permission="admin" if role == "admin" else "edit",
    )
    db.add(member)
    target_user.organization_id = org.id
    target_user.role = role
    db.commit()
    log_event(db, ORG_MEMBER_ADDED, target_type="organization", target_id=org_id, user_id=user.id,
              detail={"member_user_id": payload.user_id, "role": role})
    return ok({"user_id": payload.user_id, "role": role})


@router.delete("/api/organizations/{org_id}/members/{member_user_id}")
def remove_member(org_id: str, member_user_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    """Remove a member from the tenant (tenant admin is staff-only)."""
    org = require_tenant_admin(db, user, org_id)
    assert org is not None
    member = db.execute(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.user_id == member_user_id,
        )
    ).scalar_one_or_none()
    if member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found.")
    if member_user_id == user.id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "You cannot remove your own account.")
    target_user = db.get(User, member_user_id)
    if not is_superadmin(user) and target_user is not None and tenant_role(db, target_user, org) != STAFF_ROLE:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Tenant admins can remove staff accounts only.")
    db.delete(member)
    if target_user is not None and target_user.organization_id == org.id:
        target_user.organization_id = None
        target_user.workspace_id = None
    db.commit()
    log_event(db, ORG_MEMBER_REMOVED, target_type="organization", target_id=org_id, user_id=user.id,
              detail={"member_user_id": member_user_id})
    return ok({"deleted": True})
