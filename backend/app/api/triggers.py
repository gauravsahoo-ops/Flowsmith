"""Trigger Center: one operational view over schedules, webhooks, and pollers.

The execution engine already owns each trigger type independently. This API
brings their runtime health into one scoped control plane so operators can see
what is armed, what fired, what is overdue, and pause/resume polling without
opening every workflow.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.access import accessible_ids, get_permission
from app.api.auth import get_current_user
from app.api.common import ok
from app.db import get_db
from app.models import (
    PollingTrigger,
    ScheduleTrigger,
    TriggerSubscription,
    User,
    WebhookDelivery,
    WebhookTrigger,
    WorkflowRecord,
)
from app.nodes.schedule import ScheduleTriggerParams, TriggerRule
from app.scheduler import Scheduler

router = APIRouter(prefix="/api/triggers", tags=["triggers"])


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _next_cron(cron: str, timezone: str, after: datetime) -> datetime | None:
    try:
        tz = ZoneInfo(timezone or "UTC")
        return Scheduler._next_occurrence(cron, after, tz, after)  # noqa: SLF001
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        return None


def _schedule_next_run(row: ScheduleTrigger, now: datetime) -> datetime | None:
    if row.status != "active":
        return None
    start_at = _as_utc(getattr(row, "start_at", None))
    if start_at is not None and row.last_fired_at is None:
        return start_at
    if row.interval_type == "seconds" and row.interval_value:
        base = _as_utc(row.last_fired_at) or now
        step = max(1, int(row.interval_value))
        candidate = base + timedelta(seconds=step)
        while candidate <= now:
            candidate += timedelta(seconds=step)
        return candidate
    return _next_cron(row.cron, row.timezone or "UTC", now)


def _health(status_value: str, *, next_run: datetime | None, now: datetime, error: str | None = None) -> str:
    if status_value != "active":
        return "paused"
    if error:
        return "error"
    if next_run is not None and next_run < now - timedelta(minutes=2):
        return "overdue"
    return "healthy"


def _require_edit(db: Session, user: User, workflow_id: str) -> None:
    if get_permission(db, workflow_id, user) not in ("owner", "edit"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow not found.")


def _titles(db: Session, workflow_ids: set[str]) -> dict[str, str]:
    if not workflow_ids:
        return {}
    return {
        workflow_id: name
        for workflow_id, name in db.execute(
            select(WorkflowRecord.id, WorkflowRecord.name).where(
                WorkflowRecord.id.in_(workflow_ids),
                WorkflowRecord.deleted_at.is_(None),
            )
        ).all()
    }


@router.get("/overview")
def trigger_overview(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return trigger registrations and recent deliveries the caller may see."""
    ids = accessible_ids(db, user)
    now = datetime.now(UTC)
    names = _titles(db, ids)
    if not ids:
        return ok(
            {
                "counts": {
                    "webhooks": 0,
                    "schedules": 0,
                    "polling": 0,
                    "subscriptions": 0,
                    "deliveries": 0,
                    "unhealthy": 0,
                },
                "webhooks": [],
                "schedules": [],
                "polling": [],
                "subscriptions": [],
                "deliveries": [],
            }
        )

    webhooks = db.scalars(
        select(WebhookTrigger)
        .where(WebhookTrigger.workflow_id.in_(ids))
        .order_by(WebhookTrigger.created_at.desc())
    ).all()
    schedules = db.scalars(
        select(ScheduleTrigger)
        .where(ScheduleTrigger.workflow_id.in_(ids))
        .order_by(ScheduleTrigger.created_at.desc())
    ).all()
    pollers = db.scalars(
        select(PollingTrigger)
        .where(PollingTrigger.workflow_id.in_(ids))
        .order_by(PollingTrigger.next_poll_at.asc())
    ).all()
    subscriptions = db.scalars(
        select(TriggerSubscription)
        .where(TriggerSubscription.user_id == user.id)
        .order_by(TriggerSubscription.created_at.desc())
    ).all()
    deliveries = db.scalars(
        select(WebhookDelivery)
        .where(WebhookDelivery.workflow_id.in_(ids))
        .order_by(WebhookDelivery.received_at.desc())
        .limit(30)
    ).all()

    delivery_by_path: dict[str, WebhookDelivery] = {}
    for delivery in deliveries:
        delivery_by_path.setdefault(delivery.path, delivery)

    webhook_rows: list[dict[str, Any]] = []
    for row in webhooks:
        last = delivery_by_path.get(row.path)
        health = _health(row.status, next_run=None, now=now)
        webhook_rows.append(
            {
                "id": row.id,
                "workflow_id": row.workflow_id,
                "workflow_name": names.get(row.workflow_id, row.workflow_id),
                "path": row.path,
                "method": row.method,
                "status": row.status,
                "health": health,
                "created_at": _iso(row.created_at),
                "last_delivery_at": _iso(last.received_at) if last else None,
                "last_delivery_status": last.status if last else None,
            }
        )

    schedule_rows: list[dict[str, Any]] = []
    for row in schedules:
        next_run = _schedule_next_run(row, now)
        schedule_rows.append(
            {
                "id": row.id,
                "workflow_id": row.workflow_id,
                "workflow_name": names.get(row.workflow_id, row.workflow_id),
                "node_id": row.node_id,
                "cron": row.cron,
                "timezone": row.timezone,
                "interval_type": row.interval_type,
                "interval_value": row.interval_value,
                "start_at": _iso(getattr(row, "start_at", None)),
                "status": row.status,
                "health": _health(row.status, next_run=next_run, now=now),
                "last_fired_at": _iso(row.last_fired_at),
                "next_run_at": _iso(next_run),
            }
        )

    polling_rows: list[dict[str, Any]] = []
    for row in pollers:
        next_run = _as_utc(row.next_poll_at)
        polling_rows.append(
            {
                "id": row.id,
                "workflow_id": row.workflow_id,
                "workflow_name": names.get(row.workflow_id, row.workflow_id),
                "node_id": row.node_id,
                "url": row.url,
                "method": row.method,
                "interval_seconds": row.interval_seconds,
                "status": row.status,
                "health": _health(row.status, next_run=next_run, now=now, error=row.last_error),
                "last_polled_at": _iso(row.last_polled_at),
                "next_poll_at": _iso(next_run),
                "last_error": row.last_error,
                "seen_count": len(row.seen_keys or []),
                "has_cursor": bool((row.json_body or {}).get("cursor")),
            }
        )

    unhealthy = sum(
        1
        for row in (*webhook_rows, *schedule_rows, *polling_rows)
        if row["health"] not in ("healthy", "paused")
    )

    return ok(
        {
            "counts": {
                "webhooks": len(webhook_rows),
                "schedules": len(schedule_rows),
                "polling": len(polling_rows),
                "subscriptions": len(subscriptions),
                "deliveries": len(deliveries),
                "unhealthy": unhealthy,
            },
            "webhooks": webhook_rows,
            "schedules": schedule_rows,
            "polling": polling_rows,
            "subscriptions": [
                {
                    "id": row.id,
                    "workflow_id": row.workflow_id,
                    "workflow_name": names.get(row.workflow_id, row.workflow_id),
                    "provider": row.provider,
                    "resource": row.resource,
                    "status": row.status,
                    "expires_at": _iso(row.expires_at),
                    "last_renewed_at": _iso(row.last_renewed_at),
                }
                for row in subscriptions
            ],
            "deliveries": [
                {
                    "id": row.id,
                    "workflow_id": row.workflow_id,
                    "workflow_name": names.get(row.workflow_id, row.workflow_id),
                    "path": row.path,
                    "status": row.status,
                    "response_code": row.response_code,
                    "execution_id": row.execution_id,
                    "received_at": _iso(row.received_at),
                }
                for row in deliveries
            ],
        }
    )


class PollingUpdate(BaseModel):
    status: Literal["active", "paused"] | None = None
    interval_seconds: int | None = Field(default=None, ge=30, le=86400)


@router.patch("/polling/{trigger_id}")
def update_polling_trigger(
    trigger_id: str,
    body: PollingUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    row = db.get(PollingTrigger, trigger_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Polling trigger not found.")
    _require_edit(db, user, row.workflow_id)
    if body.status is not None:
        row.status = body.status
        if body.status == "active":
            row.next_poll_at = datetime.now(UTC)
    if body.interval_seconds is not None:
        row.interval_seconds = body.interval_seconds
        if row.status == "active":
            row.next_poll_at = datetime.now(UTC)
    db.commit()
    db.refresh(row)
    return ok(
        {
            "id": row.id,
            "status": row.status,
            "interval_seconds": row.interval_seconds,
            "next_poll_at": _iso(row.next_poll_at),
        }
    )


@router.post("/polling/{trigger_id}/run", status_code=status.HTTP_202_ACCEPTED)
def run_polling_trigger_now(
    trigger_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    row = db.get(PollingTrigger, trigger_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Polling trigger not found.")
    _require_edit(db, user, row.workflow_id)
    row.status = "active"
    row.next_poll_at = datetime.now(UTC)
    db.commit()
    return ok({"id": row.id, "status": row.status, "queued": True})


@router.post("/polling/{trigger_id}/reset")
def reset_polling_trigger(
    trigger_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    row = db.get(PollingTrigger, trigger_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Polling trigger not found.")
    _require_edit(db, user, row.workflow_id)
    body = dict(row.json_body or {})
    body["cursor"] = None
    row.json_body = body
    row.seen_keys = []
    row.last_error = None
    row.next_poll_at = datetime.now(UTC)
    db.commit()
    return ok({"id": row.id, "reset": True, "next_poll_at": _iso(row.next_poll_at)})


class SchedulePreviewRequest(BaseModel):
    rules: list[TriggerRule] = Field(min_length=1, max_length=32)
    count: int = Field(default=5, ge=1, le=10)


def _preview_rule(rule: TriggerRule, count: int, now: datetime) -> list[datetime]:
    if rule.interval == "seconds":
        step = max(1, int(rule.value or 1))
        return [now + timedelta(seconds=step * index) for index in range(1, count + 1)]
    cron = rule.to_cron()
    out: list[datetime] = []
    cursor = now
    for _ in range(count):
        nxt = _next_cron(cron, rule.timezone, cursor)
        if nxt is None:
            break
        out.append(nxt)
        cursor = nxt
    return out


@router.post("/schedules/preview")
def preview_schedules(
    body: SchedulePreviewRequest,
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        ScheduleTriggerParams(rules=body.rules)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    now = datetime.now(UTC)
    return ok(
        [
            {
                "id": rule.id,
                "cron": rule.to_cron(),
                "timezone": rule.timezone,
                "next_runs": [_iso(value) for value in _preview_rule(rule, body.count, now) if value],
            }
            for rule in body.rules
        ]
    )


@router.get("/schedules/preview")
def preview_cron(
    cron: str = Query(min_length=1, max_length=128),
    timezone: str = Query(default="UTC", max_length=64),
    count: int = Query(default=5, ge=1, le=20),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        ZoneInfo(timezone)
    except ZoneInfoNotFoundError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Unknown timezone '{timezone}'.") from exc
    if not croniter.is_valid(cron):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid cron expression.")
    now = datetime.now(UTC)
    values: list[datetime] = []
    cursor = now
    for _ in range(count):
        nxt = _next_cron(cron, timezone, cursor)
        if nxt is None:
            break
        values.append(nxt)
        cursor = nxt
    return ok({"cron": cron, "timezone": timezone, "next_runs": [_iso(value) for value in values]})
