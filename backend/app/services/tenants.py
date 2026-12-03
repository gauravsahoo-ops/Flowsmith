"""Tenant provisioning, short codes, and role helpers.

A tenant is an ``Organization`` row with a public ``short_code``. The platform
superadmin creates tenants; each tenant owns exactly one admin account and any
number of staff accounts. All tenant data is scoped by ``organization_id`` and
by the tenant's workspaces.

This module has no API-layer imports so it can be used by startup seeding,
scripts, and routers without circular dependencies.
"""

from __future__ import annotations

import logging
import re
import secrets
import string
import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    BrandingSetting,
    Organization,
    OrganizationMember,
    User,
    Workspace,
    WorkspaceMember,
)
from app.security.jwt import hash_password, verify_password

logger = logging.getLogger("tenants")

SUPERADMIN_ROLE = "superadmin"
TENANT_ADMIN_ROLE = "admin"
STAFF_ROLE = "staff"
LEGACY_MEMBER_ROLE = "member"
TENANT_ROLES = frozenset({TENANT_ADMIN_ROLE, STAFF_ROLE, LEGACY_MEMBER_ROLE})
ADMIN_ROLES = frozenset({"owner", "founder", "admin"})

_SHORT_CODE_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$")
_CODE_ALPHABET = string.ascii_lowercase + string.digits


def is_superadmin(user: User | None) -> bool:
    return bool(user is not None and (user.role or "").lower() == SUPERADMIN_ROLE)


def tenant_for_user(db: Session, user: User) -> Organization | None:
    """Return the user's non-personal tenant, if any."""
    if user.organization_id:
        org = db.get(Organization, user.organization_id)
        if org is not None and not org.is_personal:
            return org
    org = db.scalar(
        select(Organization)
        .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
        .where(
            OrganizationMember.user_id == user.id,
            Organization.is_personal.is_(False),
        )
        .order_by(OrganizationMember.id)
        .limit(1)
    )
    if org is not None:
        return org
    if user.workspace_id:
        workspace = db.get(Workspace, user.workspace_id)
        if workspace is not None:
            org = db.get(Organization, workspace.organization_id)
            if org is not None and not org.is_personal:
                return org
    return None


def tenant_role(db: Session, user: User, tenant: Organization | None = None) -> str:
    """Return superadmin | admin | staff for the user in their tenant."""
    if is_superadmin(user):
        return SUPERADMIN_ROLE
    tenant = tenant or tenant_for_user(db, user)
    if tenant is None:
        return STAFF_ROLE
    if (user.role or "").lower() == TENANT_ADMIN_ROLE or tenant.founder_id == user.id:
        return TENANT_ADMIN_ROLE
    member = db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == tenant.id,
            OrganizationMember.user_id == user.id,
        )
    )
    if member is not None and (
        (member.role or "").lower() in ADMIN_ROLES
        or (member.permission or "").lower() == "admin"
    ):
        return TENANT_ADMIN_ROLE
    return STAFF_ROLE


def tenant_id_for(db: Session, user: User) -> str | None:
    if is_superadmin(user):
        return None
    tenant = tenant_for_user(db, user)
    return tenant.id if tenant is not None else user.organization_id


def require_superadmin(user: User) -> User:
    if not is_superadmin(user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Platform superadmin access is required.",
        )
    return user


def require_tenant_admin(
    db: Session,
    user: User,
    tenant_id: str | None = None,
) -> Organization | None:
    """Require tenant-admin (or superadmin) access to the given tenant.

    Superadmins may act on any tenant; tenant admins only on their own.
    """
    tenant = tenant_for_user(db, user)
    if is_superadmin(user):
        if tenant_id is None:
            return None
        target = db.get(Organization, tenant_id)
        if target is None or target.is_personal:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Tenant not found.")
        return target
    if tenant is None or tenant_role(db, user, tenant) != TENANT_ADMIN_ROLE:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Tenant administrator access is required.",
        )
    if tenant_id is not None and tenant.id != tenant_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tenant not found.")
    return tenant


def tenant_user_ids(db: Session, tenant_id: str) -> set[int]:
    member_ids = set(
        db.scalars(
            select(OrganizationMember.user_id).where(
                OrganizationMember.organization_id == tenant_id
            )
        ).all()
    )
    primary_ids = set(
        db.scalars(select(User.id).where(User.organization_id == tenant_id)).all()
    )
    return member_ids | primary_ids


def _slug(value: str) -> str:
    ascii_name = (value or "").encode("ascii", "ignore").decode("ascii")
    base = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")
    return base[:24].strip("-") or "tenant"


def generate_short_code(
    db: Session,
    name: str,
    preferred: str | None = None,
) -> str:
    """Return a unique, URL-safe tenant code.

    A caller-supplied code is validated; otherwise a slug of the tenant name
    gets a short random suffix so two similarly named tenants never collide.
    """
    if preferred:
        code = preferred.strip().lower()
        if not _SHORT_CODE_RE.match(code):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "short_code must be 2-32 lowercase letters, digits, or hyphens.",
            )
        exists = db.scalar(select(Organization.id).where(Organization.short_code == code))
        if exists:
            raise HTTPException(status.HTTP_409_CONFLICT, "Tenant short code is already taken.")
        return code

    base = _slug(name)
    for _ in range(25):
        suffix = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(5))
        code = f"{base[:26]}-{suffix}"[:32]
        exists = db.scalar(select(Organization.id).where(Organization.short_code == code))
        if not exists:
            return code
    # Extremely unlikely; use a UUID fragment as a deterministic fallback.
    return f"{base[:20]}-{uuid.uuid4().hex[:8]}"[:32]


def ensure_tenant_workspace(
    db: Session,
    tenant: Organization,
    creator_id: int,
    *,
    name: str = "General",
) -> Workspace:
    workspace = db.scalar(
        select(Workspace).where(
            Workspace.organization_id == tenant.id,
            Workspace.name == name,
        )
    )
    if workspace is not None:
        return workspace
    workspace = Workspace(
        id=f"ws_{uuid.uuid4().hex[:12]}",
        name=name,
        description=f"Default workspace for {tenant.name}",
        organization_id=tenant.id,
        creator_id=creator_id,
        is_private=False,
    )
    db.add(workspace)
    db.flush()
    db.add(
        WorkspaceMember(
            workspace_id=workspace.id,
            user_id=creator_id,
            role="admin",
            permission="edit",
        )
    )
    return workspace


def tenant_branding(db: Session, tenant_id: str) -> BrandingSetting | None:
    return db.scalar(
        select(BrandingSetting).where(BrandingSetting.organization_id == tenant_id)
    )


def create_tenant(
    db: Session,
    *,
    name: str,
    admin_email: str,
    admin_password: str,
    admin_name: str = "",
    short_code: str | None = None,
    description: str = "",
) -> tuple[Organization, User, Workspace]:
    """Create a tenant, its tenant-admin account, and a default workspace.

    The caller is responsible for validating password policy. The operation is
    atomic: any failure rolls the whole tenant back.
    """
    name = (name or "").strip()
    admin_email = (admin_email or "").strip().lower()
    admin_name = (admin_name or "").strip()
    if not name:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Tenant name is required.")
    if not admin_email:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Tenant admin email is required.")
    if not admin_password:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Tenant admin password is required.")
    if db.scalar(select(Organization.id).where(Organization.name == name)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Tenant name is already taken.")
    if db.scalar(select(User.id).where(User.email == admin_email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists.")

    code = generate_short_code(db, name, short_code)

    try:
        admin = User(
            email=admin_email,
            password_hash=hash_password(admin_password),
            role=TENANT_ADMIN_ROLE,
            active=True,
            organization_id=None,
            workspace_id=None,
        )
        db.add(admin)
        db.flush()

        tenant = Organization(
            id=f"org_{uuid.uuid4().hex[:12]}",
            name=name,
            description=description,
            short_code=code,
            founder_id=admin.id,
            is_public=False,
            is_active=True,
            is_personal=False,
        )
        db.add(tenant)
        db.flush()

        admin.organization_id = tenant.id
        db.add(
            OrganizationMember(
                organization_id=tenant.id,
                user_id=admin.id,
                role="admin",
                permission="admin",
            )
        )
        workspace = ensure_tenant_workspace(db, tenant, admin.id)
        admin.workspace_id = workspace.id

        db.add(
            BrandingSetting(
                id=f"brand_{tenant.id}",
                organization_id=tenant.id,
                app_name=name,
                tagline="Workflow Automation",
                primary_color="#10b981",
            )
        )
        db.commit()
        db.refresh(admin)
        db.refresh(tenant)
    except Exception:
        db.rollback()
        raise

    logger.info("tenant created id=%s code=%s admin=%s", tenant.id, code, admin_email)
    return tenant, admin, workspace


def ensure_superadmin(db: Session) -> User | None:
    """Idempotently create the platform superadmin from environment config.

    Existing superadmins are never re-passworded, so rotating the env secret
    does not lock the operator out. A non-superadmin account with the
    configured email is promoted only when it already has the configured
    password, which prevents a pre-registered account from seizing the
    platform on the next restart.
    """
    settings = get_settings()
    email = (settings.superadmin_email or "").strip().lower()
    password = settings.superadmin_password or ""
    if not email or not password:
        logger.warning(
            "superadmin seeding skipped: set SUPERADMIN_EMAIL and SUPERADMIN_PASSWORD"
        )
        return None

    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        if (existing.role or "").lower() != SUPERADMIN_ROLE and not verify_password(
            password, existing.password_hash or ""
        ):
            # Never promote an account that merely shares the configured
            # email: an attacker who pre-registered it could otherwise take
            # over the platform on the next restart.
            logger.error(
                "superadmin seeding skipped: %s exists without the configured "
                "password; refusing to grant platform privileges",
                email,
            )
            return None
        changed = False
        if (existing.role or "").lower() != SUPERADMIN_ROLE:
            existing.role = SUPERADMIN_ROLE
            changed = True
        if existing.organization_id is not None:
            existing.organization_id = None
            changed = True
        if existing.workspace_id is not None:
            existing.workspace_id = None
            changed = True
        if not existing.active:
            existing.active = True
            changed = True
        if changed:
            db.commit()
        return existing

    user = User(
        email=email,
        password_hash=hash_password(password),
        role=SUPERADMIN_ROLE,
        active=True,
        organization_id=None,
        workspace_id=None,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    logger.info("platform superadmin created email=%s", email)
    return user


def tenant_public_payload(tenant: Organization) -> dict:
    return {
        "id": tenant.id,
        "name": tenant.name,
        "short_code": tenant.short_code,
        "description": tenant.description,
        "is_active": bool(tenant.is_active),
    }
