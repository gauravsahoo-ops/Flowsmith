"""Tenant management API.

Superadmins create tenants (with their first tenant-admin account) and manage
all tenants. Tenant admins manage staff inside their own tenant only. Staff
never see tenant-management endpoints.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.api.common import ok
from app.audit import log_event
from app.config import get_settings
from app.db import get_db
from app.models import (
    AuthSession,
    Organization,
    OrganizationMember,
    User,
    WebAuthnCredential,
    WorkspaceMember,
)
from app.security.jwt import hash_password
from app.services.tenants import (
    STAFF_ROLE,
    TENANT_ADMIN_ROLE,
    create_tenant,
    ensure_tenant_workspace,
    is_superadmin,
    require_superadmin,
    require_tenant_admin,
    tenant_for_user,
    tenant_role,
    tenant_user_ids,
)

router = APIRouter(prefix="/api/tenants", tags=["tenants"])


class TenantCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    admin_email: EmailStr
    admin_password: str = Field(min_length=8, max_length=128)
    short_code: str | None = Field(default=None, max_length=32)
    description: str = Field(default="", max_length=2000)


class TenantUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)
    require_mfa: bool | None = None
    is_active: bool | None = None
    admin_email: EmailStr | None = None
    admin_password: str | None = Field(default=None, min_length=8, max_length=128)


class TenantPurgeRequest(BaseModel):
    confirm: str = Field(min_length=1, max_length=255)


class TenantUserCreateRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    role: str = STAFF_ROLE


class TenantUserUpdateRequest(BaseModel):
    active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)
    role: str | None = None


def _validate_password(password: str) -> None:
    settings = get_settings()
    errors = []
    if settings.password_require_uppercase and not re.search(r"[A-Z]", password):
        errors.append("uppercase letter")
    if settings.password_require_lowercase and not re.search(r"[a-z]", password):
        errors.append("lowercase letter")
    if settings.password_require_number and not re.search(r"\d", password):
        errors.append("digit")
    if settings.password_require_symbol and not re.search(
        r"[!@#$%^&*()_+\-=\[\]{}|;':\",./<>?]", password
    ):
        errors.append("symbol")
    if errors:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Password must contain at least: {', '.join(errors)}.",
        )


def _tenant_or_404(db: Session, tenant_id: str) -> Organization:
    tenant = db.get(Organization, tenant_id)
    if tenant is None or tenant.is_personal:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tenant not found.")
    return tenant


def _tenant_dict(db: Session, tenant: Organization) -> dict[str, Any]:
    admin = db.get(User, tenant.founder_id)
    members = tenant_user_ids(db, tenant.id)
    return {
        "id": tenant.id,
        "name": tenant.name,
        "description": tenant.description,
        "short_code": tenant.short_code,
        "is_active": bool(tenant.is_active),
        "require_mfa": bool(tenant.require_mfa),
        "admin_email": admin.email if admin is not None else None,
        "admin_user_id": admin.id if admin is not None else None,
        "user_count": len(members),
        "created_at": str(tenant.created_at),
    }


def _user_dict(db: Session, user: User) -> dict[str, Any]:
    tenant = tenant_for_user(db, user)
    return {
        "id": user.id,
        "email": user.email,
        "role": tenant_role(db, user, tenant) if tenant is not None else "superadmin",
        "active": bool(user.active),
        "created_at": str(user.created_at),
        "last_login": None,
    }


def _tenant_user_or_404(db: Session, tenant: Organization, user_id: int) -> User:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found.")
    in_tenant = (
        target.organization_id == tenant.id
        or user_id in tenant_user_ids(db, tenant.id)
    )
    if not in_tenant:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found.")
    return target


def _provision_tenant_user(
    db: Session,
    tenant: Organization,
    *,
    email: str,
    password: str,
    role: str,
) -> User:
    email = email.strip().lower()
    if role not in {TENANT_ADMIN_ROLE, STAFF_ROLE}:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "role must be 'admin' or 'staff'.",
        )
    _validate_password(password)
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists.")
    workspace = ensure_tenant_workspace(db, tenant, tenant.founder_id)
    user = User(
        email=email,
        password_hash=hash_password(password),
        role=role,
        active=True,
        organization_id=tenant.id,
        workspace_id=workspace.id,
    )
    db.add(user)
    db.flush()
    db.add(
        OrganizationMember(
            organization_id=tenant.id,
            user_id=user.id,
            role="admin" if role == TENANT_ADMIN_ROLE else "staff",
            permission="admin" if role == TENANT_ADMIN_ROLE else "edit",
        )
    )
    db.add(
        WorkspaceMember(
            workspace_id=workspace.id,
            user_id=user.id,
            role="admin" if role == TENANT_ADMIN_ROLE else "editor",
            permission="edit",
        )
    )
    db.commit()
    db.refresh(user)
    log_event(
        db,
        "tenant.user_created",
        target_type="user",
        target_id=str(user.id),
        user_id=user.id,
        detail={"tenant_id": tenant.id, "role": role},
    )
    return user


@router.get("")
def list_tenants(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Superadmins list all tenants; tenant admins see their own tenant."""
    if is_superadmin(user):
        tenants = db.scalars(
            select(Organization)
            .where(Organization.is_personal.is_(False))
            .order_by(Organization.created_at.desc())
        ).all()
        return ok([_tenant_dict(db, tenant) for tenant in tenants])

    tenant = tenant_for_user(db, user)
    if tenant is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No tenant assigned.")
    if tenant_role(db, user, tenant) != TENANT_ADMIN_ROLE:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Tenant administrator access is required.")
    return ok([_tenant_dict(db, tenant)])


@router.post("", status_code=status.HTTP_201_CREATED)
def create_tenant_endpoint(
    body: TenantCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Create a tenant and its first tenant-admin account (superadmin only)."""
    require_superadmin(user)
    _validate_password(body.admin_password)
    tenant, admin, workspace = create_tenant(
        db,
        name=body.name,
        admin_email=str(body.admin_email),
        admin_password=body.admin_password,
        short_code=body.short_code,
        description=body.description,
    )
    log_event(
        db,
        "tenant.created",
        target_type="tenant",
        target_id=tenant.id,
        user_id=user.id,
        detail={
            "short_code": tenant.short_code,
            "admin_email": admin.email,
            "workspace_id": workspace.id,
        },
    )
    return ok({**_tenant_dict(db, tenant), "workspace_id": workspace.id})


@router.get("/current")
def get_current_tenant(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    if is_superadmin(user):
        return ok(None)
    tenant = tenant_for_user(db, user)
    if tenant is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No tenant assigned.")
    return ok({**_tenant_dict(db, tenant), "role": tenant_role(db, user, tenant)})


@router.get("/lookup/{short_code}")
def lookup_tenant(short_code: str, db: Session = Depends(get_db)) -> dict:
    """Public tenant metadata + branding for the tenant login URL."""
    code = (short_code or "").strip().lower()
    tenant = db.scalar(select(Organization).where(Organization.short_code == code))
    if tenant is None or tenant.is_personal or not tenant.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tenant not found.")
    from app.api.branding import branding_for_tenant

    branding = branding_for_tenant(db, tenant.id)
    return ok({
        "id": tenant.id,
        "name": tenant.name,
        "short_code": tenant.short_code,
        "branding": branding,
    })


@router.get("/{tenant_id}")
def get_tenant(
    tenant_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    require_tenant_admin(db, user, tenant_id)
    tenant = _tenant_or_404(db, tenant_id)
    payload = _tenant_dict(db, tenant)
    payload["role"] = tenant_role(db, user, tenant) if not is_superadmin(user) else "superadmin"
    return ok(payload)


@router.patch("/{tenant_id}")
def update_tenant(
    tenant_id: str,
    body: TenantUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    tenant = require_tenant_admin(db, user, tenant_id)
    assert tenant is not None
    if body.is_active is not None and not is_superadmin(user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Only the platform superadmin can suspend or reactivate a tenant.",
        )
    if body.name is not None:
        name = body.name.strip()
        duplicate = db.scalar(
            select(Organization.id).where(
                Organization.name == name,
                Organization.id != tenant.id,
            )
        )
        if duplicate:
            raise HTTPException(status.HTTP_409_CONFLICT, "Tenant name is already taken.")
        tenant.name = name
    if body.description is not None:
        tenant.description = body.description
    if body.require_mfa is not None:
        was_required = bool(tenant.require_mfa)
        tenant.require_mfa = body.require_mfa
        if body.require_mfa and not was_required:
            member_ids = tenant_user_ids(db, tenant.id)
            db.execute(
                update(User)
                .where(
                    User.id.in_(member_ids),
                    User.mfa_enabled.is_not(True),
                    ~User.id.in_(select(WebAuthnCredential.user_id)),
                )
                .values(tokens_valid_from=datetime.now(UTC))
            )
    if body.is_active is not None:
        tenant.is_active = body.is_active
        if not body.is_active:
            member_ids = tenant_user_ids(db, tenant.id)
            db.execute(
                update(User)
                .where(User.id.in_(member_ids))
                .values(tokens_valid_from=datetime.now(UTC))
            )
            db.execute(
                update(AuthSession)
                .where(AuthSession.user_id.in_(member_ids))
                .values(is_active=False, revoked_at=datetime.now(UTC))
            )

    admin_email = None
    if body.admin_email is not None or body.admin_password is not None:
        if not is_superadmin(user):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Only the platform superadmin can edit the tenant admin account.",
            )
        admin = db.get(User, tenant.founder_id)
        if admin is None or admin.id not in tenant_user_ids(db, tenant.id):
            member = db.scalar(
                select(OrganizationMember).where(
                    OrganizationMember.organization_id == tenant.id,
                    OrganizationMember.role.in_(("admin", "owner", "founder")),
                ).order_by(OrganizationMember.id)
            )
            admin = db.get(User, member.user_id) if member is not None else None
        if admin is None or admin.id not in tenant_user_ids(db, tenant.id):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "The tenant admin account could not be found.",
            )
        if body.admin_email is not None:
            email = str(body.admin_email).strip().lower()
            duplicate = db.scalar(
                select(User.id).where(User.email == email, User.id != admin.id)
            )
            if duplicate:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    "An account with this email already exists.",
                )
            admin.email = email
            admin_email = email
        if body.admin_password is not None:
            _validate_password(body.admin_password)
            admin.password_hash = hash_password(body.admin_password)
            admin.tokens_valid_from = datetime.now(UTC)
            db.execute(
                update(AuthSession)
                .where(AuthSession.user_id == admin.id)
                .values(is_active=False, revoked_at=datetime.now(UTC))
            )

    db.commit()
    log_event(
        db,
        "tenant.updated",
        target_type="tenant",
        target_id=tenant.id,
        user_id=user.id,
        detail={
            "is_active": bool(tenant.is_active),
            **({"admin_email": admin_email} if admin_email else {}),
        },
    )
    return ok(_tenant_dict(db, tenant))


@router.delete("/{tenant_id}")
def deactivate_tenant(
    tenant_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Suspend a tenant (data is preserved; superadmin only)."""
    require_superadmin(user)
    tenant = _tenant_or_404(db, tenant_id)
    tenant.is_active = False
    member_ids = tenant_user_ids(db, tenant.id)
    if member_ids:
        now = datetime.now(UTC)
        db.execute(
            update(User)
            .where(User.id.in_(member_ids))
            .values(tokens_valid_from=now)
        )
        db.execute(
            update(AuthSession)
            .where(AuthSession.user_id.in_(member_ids))
            .values(is_active=False, revoked_at=now)
        )
    db.commit()
    log_event(
        db,
        "tenant.suspended",
        target_type="tenant",
        target_id=tenant.id,
        user_id=user.id,
    )
    return ok({"id": tenant.id, "is_active": False})


@router.post("/{tenant_id}/purge")
def purge_tenant_endpoint(
    tenant_id: str,
    body: TenantPurgeRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Permanently delete a tenant and every row/file/vector it owns.

    The caller must echo the tenant short code (or name when no code exists)
    as an explicit confirmation. The operation is irreversible.
    """
    require_superadmin(user)
    tenant = _tenant_or_404(db, tenant_id)
    expected = (tenant.short_code or tenant.name or "").strip().lower()
    if not expected or body.confirm.strip().lower() != expected:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Type “{tenant.short_code or tenant.name}” to confirm permanent deletion.",
        )

    from app.services.tenant_purge import TenantPurgeError, purge_tenant

    try:
        result = purge_tenant(db, tenant)
    except TenantPurgeError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc

    log_event(
        db,
        "tenant.purged",
        target_type="tenant",
        target_id=tenant_id,
        user_id=user.id,
        detail=result,
    )
    return ok({"id": tenant_id, "deleted": True, **result})


@router.get("/{tenant_id}/users")
def list_tenant_users(
    tenant_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    tenant = require_tenant_admin(db, user, tenant_id)
    assert tenant is not None
    user_ids = tenant_user_ids(db, tenant.id)
    users = db.scalars(select(User).where(User.id.in_(user_ids)).order_by(User.created_at)).all()
    return ok([_user_dict(db, item) for item in users])


@router.post("/{tenant_id}/users", status_code=status.HTTP_201_CREATED)
def create_tenant_user(
    tenant_id: str,
    body: TenantUserCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    tenant = require_tenant_admin(db, user, tenant_id)
    assert tenant is not None
    role = (body.role or STAFF_ROLE).strip().lower()
    if role == "member":
        role = STAFF_ROLE
    if role not in {TENANT_ADMIN_ROLE, STAFF_ROLE}:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "role must be admin or staff.")
    if not is_superadmin(user) and role != STAFF_ROLE:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Tenant admins can create staff accounts only.",
        )
    target = _provision_tenant_user(
        db,
        tenant,
        email=str(body.email),
        password=body.password,
        role=role,
    )
    return ok(_user_dict(db, target))


@router.patch("/{tenant_id}/users/{user_id}")
def update_tenant_user(
    tenant_id: str,
    user_id: int,
    body: TenantUserUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    tenant = require_tenant_admin(db, user, tenant_id)
    assert tenant is not None
    target = _tenant_user_or_404(db, tenant, user_id)
    target_role = tenant_role(db, target, tenant)

    if not is_superadmin(user):
        if target_role != STAFF_ROLE:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Tenant admins can manage staff accounts only.",
            )
        if body.role is not None and body.role.strip().lower() != STAFF_ROLE:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Tenant admins cannot change account roles.",
            )
    if body.role is not None:
        role = body.role.strip().lower()
        if role not in {TENANT_ADMIN_ROLE, STAFF_ROLE}:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "role must be 'admin' or 'staff'.",
            )
        target.role = role
        member = db.scalar(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == tenant.id,
                OrganizationMember.user_id == target.id,
            )
        )
        if member is not None:
            member.role = "admin" if role == TENANT_ADMIN_ROLE else "staff"
            member.permission = "admin" if role == TENANT_ADMIN_ROLE else "edit"

    if body.active is not None:
        if target.id == user.id and body.active is False:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "You cannot deactivate your own account.",
            )
        target.active = body.active
        if not body.active:
            now = datetime.now(UTC)
            target.tokens_valid_from = now
            db.execute(
                update(AuthSession)
                .where(AuthSession.user_id == target.id)
                .values(is_active=False, revoked_at=now)
            )

    if body.password is not None:
        _validate_password(body.password)
        target.password_hash = hash_password(body.password)
        target.tokens_valid_from = datetime.now(UTC)

    db.commit()
    db.refresh(target)
    log_event(
        db,
        "tenant.user_updated",
        target_type="user",
        target_id=str(target.id),
        user_id=user.id,
        detail={"tenant_id": tenant.id, "role": target.role, "active": bool(target.active)},
    )
    return ok(_user_dict(db, target))


@router.delete("/{tenant_id}/users/{user_id}")
def deactivate_tenant_user(
    tenant_id: str,
    user_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    tenant = require_tenant_admin(db, user, tenant_id)
    assert tenant is not None
    target = _tenant_user_or_404(db, tenant, user_id)
    if target.id == user.id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "You cannot deactivate your own account.")
    if not is_superadmin(user) and tenant_role(db, target, tenant) != STAFF_ROLE:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Tenant admins can remove staff accounts only.",
        )
    now = datetime.now(UTC)
    target.active = False
    target.tokens_valid_from = now
    db.execute(
        update(AuthSession)
        .where(AuthSession.user_id == target.id)
        .values(is_active=False, revoked_at=now)
    )
    db.commit()
    log_event(
        db,
        "tenant.user_deactivated",
        target_type="user",
        target_id=str(target.id),
        user_id=user.id,
        detail={"tenant_id": tenant.id},
    )
    return ok({"id": target.id, "active": False})
