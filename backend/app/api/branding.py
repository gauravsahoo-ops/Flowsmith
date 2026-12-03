"""Tenant branding and white-labeling configuration API.

Branding is scoped to the tenant (organization), not the individual account:
a tenant admin customizes the name, logo, and colors that everyone in the
tenant sees on the login screen and in the app. The row with id ``default`` is
the platform fallback used before login and for the superadmin console.
"""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.api.common import ok
from app.audit import log_event
from app.db import get_db
from app.models import Organization, User
from app.models.branding import BrandingSetting
from app.services.tenants import (
    is_superadmin,
    require_tenant_admin,
    tenant_for_user,
    tenant_role,
)

router = APIRouter(prefix="/api/branding", tags=["branding"])

HEX_COLOR_PATTERN = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")

DEFAULT_BRANDING: dict[str, Any] = {
    "app_name": "Flowsmith",
    "tagline": "Next-Gen Workflow Automation",
    "logo_url": None,
    "logo_data": None,
    "favicon_url": None,
    "primary_color": "#10b981",
    "documentation_url": None,
    "support_email": None,
    "copyright_text": None,
    "custom_css": None,
}


def _branding_to_dict(rec: BrandingSetting | None) -> dict[str, Any]:
    if rec is None:
        return dict(DEFAULT_BRANDING)
    return {
        "app_name": rec.app_name or DEFAULT_BRANDING["app_name"],
        "tagline": rec.tagline or DEFAULT_BRANDING["tagline"],
        "logo_url": rec.logo_url,
        "logo_data": rec.logo_data,
        "favicon_url": rec.favicon_url,
        "primary_color": rec.primary_color or DEFAULT_BRANDING["primary_color"],
        "documentation_url": rec.documentation_url,
        "support_email": rec.support_email,
        "copyright_text": rec.copyright_text,
        "custom_css": rec.custom_css,
        "updated_at": rec.updated_at.isoformat() if rec.updated_at else None,
    }


def _default_branding(db: Session) -> BrandingSetting | None:
    return db.scalar(select(BrandingSetting).where(BrandingSetting.id == "default"))


def branding_for_tenant(db: Session, tenant_id: str | None) -> dict[str, Any]:
    """Public tenant branding, falling back to the platform default."""
    if not tenant_id:
        return _branding_to_dict(_default_branding(db))
    rec = db.scalar(
        select(BrandingSetting).where(BrandingSetting.organization_id == tenant_id)
    )
    return _branding_to_dict(rec or _default_branding(db))


def _branding_row(db: Session, tenant_id: str) -> BrandingSetting | None:
    return db.scalar(
        select(BrandingSetting).where(BrandingSetting.organization_id == tenant_id)
    )


def _tenant_for_branding(
    db: Session,
    user: User,
    requested_tenant_id: str | None,
) -> Organization:
    if is_superadmin(user):
        if not requested_tenant_id:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "tenant_id is required for a superadmin branding update.",
            )
        tenant = require_tenant_admin(db, user, requested_tenant_id)
        assert tenant is not None
        return tenant
    tenant = tenant_for_user(db, user)
    if tenant is None and user.organization_id:
        personal = db.get(Organization, user.organization_id)
        if personal is not None and personal.is_personal:
            tenant = personal
    if tenant is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No tenant assigned.")
    if requested_tenant_id and requested_tenant_id != tenant.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tenant not found.")
    if tenant_role(db, user, tenant) != "admin":
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Tenant administrator access is required to change branding.",
        )
    return tenant


class BrandingUpdateRequest(BaseModel):
    tenant_id: str | None = None
    app_name: str | None = Field(default=None, max_length=128)
    tagline: str | None = Field(default=None, max_length=255)
    logo_url: str | None = None
    logo_data: str | None = None
    favicon_url: str | None = None
    primary_color: str | None = None
    documentation_url: str | None = Field(default=None, max_length=512)
    support_email: str | None = Field(default=None, max_length=255)
    copyright_text: str | None = Field(default=None, max_length=255)
    custom_css: str | None = Field(default=None, max_length=16384)


@router.get("")
def get_branding(
    tenant: str | None = Query(default=None, max_length=32),
    db: Session = Depends(get_db),
) -> dict:
    """Public branding for a tenant login URL, or the platform fallback."""
    if not tenant:
        return ok(_branding_to_dict(_default_branding(db)))
    tenant_rec = db.scalar(
        select(Organization).where(
            Organization.short_code == tenant.strip().lower(),
            Organization.is_personal.is_(False),
            Organization.is_active.is_(True),
        )
    )
    if tenant_rec is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tenant not found.")
    return ok(
        {
            **branding_for_tenant(db, tenant_rec.id),
            "tenant_id": tenant_rec.id,
            "tenant_name": tenant_rec.name,
            "tenant_short_code": tenant_rec.short_code,
        }
    )


@router.get("/me")
def get_my_branding(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Branding for the signed-in user's tenant."""
    if is_superadmin(user):
        return ok(_branding_to_dict(_default_branding(db)))
    tenant = tenant_for_user(db, user)
    if tenant is None and user.organization_id:
        personal = db.get(Organization, user.organization_id)
        if personal is not None and personal.is_personal:
            tenant = personal
    if tenant is None:
        return ok(_branding_to_dict(_default_branding(db)))
    return ok(
        {
            **branding_for_tenant(db, tenant.id),
            "tenant_id": tenant.id,
            "tenant_name": tenant.name,
            "tenant_short_code": tenant.short_code,
        }
    )


@router.put("")
def update_branding(
    body: BrandingUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Update tenant branding (tenant admin, or superadmin with tenant_id)."""
    tenant = _tenant_for_branding(db, user, body.tenant_id)

    if body.primary_color:
        trimmed_color = body.primary_color.strip()
        if not HEX_COLOR_PATTERN.match(trimmed_color):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Invalid primary_color format; expected hex color like #10b981",
            )
    if body.logo_data and len(body.logo_data) > 5 * 1024 * 1024:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Logo image is too large (maximum 5MB allowed).",
        )

    rec = _branding_row(db, tenant.id)
    if rec is None:
        rec = BrandingSetting(id=f"brand_{tenant.id}", organization_id=tenant.id)
        db.add(rec)

    if body.app_name is not None:
        rec.app_name = body.app_name.strip() or DEFAULT_BRANDING["app_name"]
    if body.tagline is not None:
        rec.tagline = body.tagline.strip()
    if body.logo_url is not None:
        rec.logo_url = body.logo_url.strip() if body.logo_url else None
    if body.logo_data is not None:
        rec.logo_data = body.logo_data if body.logo_data else None
    if body.favicon_url is not None:
        rec.favicon_url = body.favicon_url if body.favicon_url else None
    if body.primary_color is not None:
        rec.primary_color = body.primary_color.strip()
    if body.documentation_url is not None:
        rec.documentation_url = body.documentation_url.strip() if body.documentation_url else None
    if body.support_email is not None:
        rec.support_email = body.support_email.strip() if body.support_email else None
    if body.copyright_text is not None:
        rec.copyright_text = body.copyright_text.strip() if body.copyright_text else None
    if body.custom_css is not None:
        css = body.custom_css.strip()
        if re.search(r"</\s*style|<\s*script", css, flags=re.IGNORECASE):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "custom_css must not contain style/script tags.",
            )
        rec.custom_css = css or None

    db.commit()
    db.refresh(rec)

    log_event(
        db,
        "tenant.branding_updated",
        target_type="tenant",
        target_id=tenant.id,
        user_id=user.id,
        detail={"app_name": rec.app_name, "has_logo": bool(rec.logo_data or rec.logo_url)},
    )

    return ok(
        {
            **_branding_to_dict(rec),
            "tenant_id": tenant.id,
            "tenant_name": tenant.name,
            "tenant_short_code": tenant.short_code,
        }
    )


@router.post("/reset")
def reset_branding(
    tenant_id: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Reset tenant branding to the platform defaults."""
    tenant = _tenant_for_branding(db, user, tenant_id)
    rec = _branding_row(db, tenant.id)
    if rec is not None:
        db.delete(rec)
        db.commit()

    log_event(
        db,
        "tenant.branding_reset",
        target_type="tenant",
        target_id=tenant.id,
        user_id=user.id,
        detail={"app_name": DEFAULT_BRANDING["app_name"]},
    )

    return ok(
        {
            **branding_for_tenant(db, tenant.id),
            "tenant_id": tenant.id,
            "tenant_name": tenant.name,
            "tenant_short_code": tenant.short_code,
        }
    )
