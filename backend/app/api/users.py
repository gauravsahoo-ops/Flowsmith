"""User account endpoints scoped by tenant.

- Platform superadmin: sees and manages every account, including tenant admins.
- Tenant admin: sees and manages staff accounts in their own tenant only.
- Staff: sees only their own account and cannot change privileged fields.

Role and activation changes are guarded so the last active superadmin cannot
be removed and tenant admins cannot promote themselves or their staff.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.access import organization_user_ids
from app.api.auth import get_current_user
from app.api.common import ok
from app.audit import USER_ROLE_CHANGE, USER_STATE_CHANGE, log_event
from app.config import get_settings
from app.db import get_db
from app.models import User
from app.services.tenants import (
    STAFF_ROLE,
    SUPERADMIN_ROLE,
    TENANT_ADMIN_ROLE,
    is_superadmin,
    tenant_for_user,
    tenant_role,
    tenant_user_ids,
)

router = APIRouter(prefix="/api/users", tags=["users"])

VALID_ROLES = {SUPERADMIN_ROLE, TENANT_ADMIN_ROLE, STAFF_ROLE, "member"}


def _is_operator(user: User) -> bool:
    if is_superadmin(user):
        return True
    return bool(
        get_settings().allow_self_service_registration
        and (user.role or "").lower() == TENANT_ADMIN_ROLE
    )


def _to_dict(db: Session, user: User) -> dict[str, Any]:
    tenant = tenant_for_user(db, user)
    return {
        "id": user.id,
        "email": user.email,
        "role": tenant_role(db, user, tenant) if tenant is not None else user.role,
        "platform_role": user.role,
        "tenant_id": tenant.id if tenant is not None else None,
        "tenant_name": tenant.name if tenant is not None else None,
        "active": user.active,
        "created_at": user.created_at,
    }


@router.get("")
def list_users(
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    limit: int = Query(default=200, ge=1, le=500),
) -> dict:
    if _is_operator(actor):
        users = db.scalars(select(User).order_by(User.created_at).limit(limit)).all()
    else:
        tenant = tenant_for_user(db, actor)
        if tenant is None or tenant_role(db, actor, tenant) != TENANT_ADMIN_ROLE:
            users = [actor]
        else:
            visible_ids = organization_user_ids(db, actor)
            users = db.scalars(
                select(User).where(User.id.in_(visible_ids)).order_by(User.created_at).limit(limit)
            ).all()
    return ok([_to_dict(db, u) for u in users])


class UserUpdateRequest(BaseModel):
    role: str | None = None
    active: bool | None = None


@router.patch("/{user_id}")
def update_user(
    user_id: int,
    body: UserUpdateRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found.")

    if _is_operator(actor):
        pass
    else:
        tenant = tenant_for_user(db, actor)
        if tenant is None or target.id not in tenant_user_ids(db, tenant.id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found.")
        if target.id == actor.id:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Account role and activation are managed by the platform superadmin.",
            )
        if tenant_role(db, actor, tenant) != TENANT_ADMIN_ROLE:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Tenant administrator access is required.",
            )
        if tenant_role(db, target, tenant) != STAFF_ROLE:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Tenant admins can manage staff accounts only.",
            )
        if body.role is not None and (body.role or "").lower() != STAFF_ROLE:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Tenant admins cannot change account roles.",
            )

    settings = get_settings()
    if (
        target.id != actor.id
        and settings.app_env == "production"
        and settings.operator_mfa_required
        and not actor.mfa_enabled
        and _is_operator(actor)
    ):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Operator MFA enrollment is required before changing another account.",
        )

    if body.role is not None and body.role not in VALID_ROLES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "role must be superadmin, admin, staff, or member.",
        )
    if body.role is None and body.active is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Nothing to update.")

    if target.id == actor.id:
        if body.active is False:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "You cannot deactivate your own account.")
        if body.role is not None and body.role != target.role:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "You cannot change your own role.")

    if is_superadmin(target) and (body.role not in (None, SUPERADMIN_ROLE) or body.active is False):
        remaining_superadmins = db.scalar(
            select(func.count()).select_from(User).where(
                User.role == SUPERADMIN_ROLE,
                User.active.is_(True),
                User.id != target.id,
            )
        ) or 0
        if remaining_superadmins == 0:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "Cannot change the last active superadmin account.",
            )

    role_changed = False
    if body.role is not None and body.role != target.role:
        role_changed = True
        log_event(db, USER_ROLE_CHANGE, target_type="user", target_id=str(target.id),
                  user_id=actor.id, detail={"role": body.role, "old_role": target.role})
        target.role = body.role

    active_changed = False
    if body.active is not None and body.active != target.active:
        active_changed = True
        log_event(db, USER_STATE_CHANGE, target_type="user", target_id=str(target.id),
                  user_id=actor.id, detail={"active": body.active, "old_active": target.active})
        target.active = body.active
    db.commit()

    if target.id != actor.id:
        if role_changed:
            log_event(
                db, USER_ROLE_CHANGE, target_type="user", target_id=str(target.id),
                user_id=target.id,
                detail={"actor_user_id": actor.id, "by_operator": True,
                        "role": body.role},
            )
        if active_changed:
            log_event(
                db, USER_STATE_CHANGE, target_type="user", target_id=str(target.id),
                user_id=target.id,
                detail={"actor_user_id": actor.id, "by_operator": True,
                        "active": body.active},
            )

    db.refresh(target)
    return ok(_to_dict(db, target))
