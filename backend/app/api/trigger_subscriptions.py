"""Trigger subscription management endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.access import permission_for_user_id
from app.api.auth import get_current_user
from app.api.common import ok
from app.db import get_db
from app.models import TriggerSubscription, User
from app.services.trigger_subscriptions import (
    delete_subscription,
    renew_subscription,
    safe_subscription,
    create_subscription,
)

router = APIRouter(prefix="/api/trigger-subscriptions", tags=["trigger-subscriptions"])


class SubscriptionCreate(BaseModel):
    workflow_id: str = Field(min_length=1, max_length=64)
    provider: str = Field(min_length=1, max_length=32)
    resource: str = Field(min_length=1, max_length=1024)
    credential_id: str = Field(min_length=1, max_length=64)


def _can_access(db: Session, user: User, row: TriggerSubscription) -> bool:
    permission = permission_for_user_id(db, row.workflow_id, user.id)
    return permission is not None


@router.get("")
def list_subscriptions(
    workflow_id: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    stmt = select(TriggerSubscription).where(TriggerSubscription.user_id == user.id)
    if workflow_id:
        stmt = stmt.where(TriggerSubscription.workflow_id == workflow_id)
    rows = db.scalars(stmt.order_by(TriggerSubscription.created_at.desc())).all()
    return ok([safe_subscription(row) for row in rows])


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_trigger_subscription(
    body: SubscriptionCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    permission = permission_for_user_id(db, body.workflow_id, user.id)
    if permission not in ("owner", "edit"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow not found.")
    workspace_id = None
    from app.models import WorkflowRecord

    record = db.get(WorkflowRecord, body.workflow_id)
    workspace_id = record.workspace_id if record is not None else None
    try:
        row = await create_subscription(
            db,
            user,
            workflow_id=body.workflow_id,
            provider=body.provider,
            resource=body.resource,
            credential_id=body.credential_id,
            workspace_id=workspace_id,
        )
    except Exception as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc))
    return ok(safe_subscription(row))


@router.post("/{subscription_id}/renew")
async def renew_trigger_subscription(
    subscription_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    row = db.get(TriggerSubscription, subscription_id)
    if row is None or not _can_access(db, user, row):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Subscription not found.")
    try:
        await renew_subscription(db, row)
    except Exception as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Renewal failed: {exc}")
    return ok(safe_subscription(row))


@router.delete("/{subscription_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_trigger_subscription(
    subscription_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    row = db.get(TriggerSubscription, subscription_id)
    if row is None or not _can_access(db, user, row):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Subscription not found.")
    await delete_subscription(db, row)
