"""WebSocket live execution stream (spec 10).

Auth via ?token= query param (browsers can't set WS headers). Events
come from one of two sources (Phase 15): the in-process bus when the
execution runs on the embedded consumer, or the durable
``execution_events`` rows when an external worker ran it. The handler
drains both (only one is ever active per execution) every 50ms,
closing after a terminal event with the persisted execution status as
fallback.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

import jwt as pyjwt
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.access import get_permission
from app.api.common import TERMINAL_STATUSES
from app.db import get_session
from app.eventbus import bus
from app.models import Execution, ExecutionEvent, User
from app.security.jwt import decode_token

router = APIRouter(tags=["ws"])
logger = logging.getLogger("api.ws")

DRAIN_INTERVAL_S = 0.05
TERMINAL_STATUS = {
    "execution.completed": "success",
    "execution.failed": "failed",
    "execution.cancelled": "cancelled",
    "execution.timeout": "timeout",
}

# Connection caps / idle limits (per process; best-effort resource guard).
_MAX_WS_CONNECTIONS = int(os.environ.get("WS_MAX_CONNECTIONS", "200"))
_MAX_WS_PER_USER = int(os.environ.get("WS_MAX_CONNECTIONS_PER_USER", "20"))
_WS_IDLE_TIMEOUT_S = float(os.environ.get("WS_IDLE_TIMEOUT_S", "1800"))
_WS_MAX_LIFETIME_S = float(os.environ.get("WS_MAX_LIFETIME_S", "14400"))

_ws_conns_total = 0
_ws_conns_per_user: dict[int, int] = {}

# Ephemeral editor presence. Rooms are intentionally process-local: presence
# is a UI hint, not durable collaboration state, and never touches the DB.
_presence_rooms: dict[str, dict[int, dict[str, Any]]] = {}
_PRESENCE_COLORS = (
    "#34d399",
    "#38bdf8",
    "#a78bfa",
    "#fbbf24",
    "#fb7185",
    "#2dd4bf",
    "#f97316",
    "#818cf8",
)


def _presence_identity(user: User) -> dict[str, Any]:
    email = user.email or ""
    display = (getattr(user, "name", None) or email.split("@")[0] or f"User {user.id}").strip()
    parts = [part for part in display.replace("_", " ").replace(".", " ").split() if part]
    initials = "".join(part[0].upper() for part in parts[:2]) or str(user.id)[:2]
    return {
        "id": user.id,
        "name": display,
        "email": email,
        "initials": initials,
        "color": _PRESENCE_COLORS[user.id % len(_PRESENCE_COLORS)],
    }


async def _broadcast_presence(workflow_id: str) -> None:
    room = _presence_rooms.get(workflow_id)
    if not room:
        _presence_rooms.pop(workflow_id, None)
        return
    users = [entry["user"] for entry in room.values()]
    payload = {"type": "presence", "workflow_id": workflow_id, "users": users}
    dead: list[WebSocket] = []
    for entry in list(room.values()):
        for socket in list(entry["sockets"]):
            try:
                await socket.send_json(payload)
            except Exception:
                dead.append(socket)
    if dead:
        for entry in list(room.values()):
            for socket in dead:
                entry["sockets"].discard(socket)
            if not entry["sockets"]:
                room.pop(entry["user"]["id"], None)
        if not room:
            _presence_rooms.pop(workflow_id, None)


def _ws_try_acquire(user_id: int) -> bool:
    global _ws_conns_total
    if _ws_conns_total >= _MAX_WS_CONNECTIONS:
        return False
    if _ws_conns_per_user.get(user_id, 0) >= _MAX_WS_PER_USER:
        return False
    _ws_conns_total += 1
    _ws_conns_per_user[user_id] = _ws_conns_per_user.get(user_id, 0) + 1
    return True


def _ws_release(user_id: int) -> None:
    global _ws_conns_total
    if _ws_conns_total > 0:
        _ws_conns_total -= 1
    left = _ws_conns_per_user.get(user_id, 0) - 1
    if left > 0:
        _ws_conns_per_user[user_id] = left
    else:
        _ws_conns_per_user.pop(user_id, None)


def _auth_user(token: str | None, ticket: str | None, db: Session) -> User | None:
    if ticket:
        # Preferred path: single-use short-TTL ticket (?ticket=), so the
        # bearer JWT never appears in URLs/logs.
        from app.security.ws_ticket import consume_ws_ticket

        user_id = consume_ws_ticket(ticket)
        if user_id is None:
            return None
        user = db.get(User, user_id)
        if user is None or not user.active:
            return None
        return user
    if not token:
        return None
    try:
        payload = decode_token(token)
        user = db.get(User, int(payload["sub"]))
        if user is None or not user.active:
            return None
        from app.api.auth import token_is_stale
        if token_is_stale(payload, user):
            return None
        return user
    except (pyjwt.InvalidTokenError, KeyError, ValueError):
        return None


def _drain_db_events(db: Session, execution_id: str, after_seq: int) -> tuple[list[dict[str, Any]], int]:
    """Durable events written by external workers (spec 37)."""
    rows = db.scalars(
        select(ExecutionEvent)
        .where(ExecutionEvent.execution_id == execution_id, ExecutionEvent.seq > after_seq)
        .order_by(ExecutionEvent.seq)
        .limit(500)
    ).all()
    events = [
        {
            "seq": row.seq,
            "execution_id": execution_id,
            "event": row.event,
            "node_id": row.node_id,
            "status": row.status,
            "error": row.error,
            **({"step": row.payload} if row.payload is not None else {}),
            **({"timestamp": row.timestamp.isoformat() if row.timestamp else None}),
        }
        for row in rows
    ]
    return events, events[-1]["seq"] if events else after_seq


@router.websocket("/api/ws/workflows/{workflow_id}/presence")
async def ws_workflow_presence(
    workflow_id: str,
    websocket: WebSocket,
    token: str | None = None,
    ticket: str | None = None,
) -> None:
    """Broadcast the people currently viewing one workflow.

    Any caller who can view the workflow may join. The payload contains only
    display identity (name, email, initials, colour), never workflow data.
    """
    db = get_session()
    try:
        user = _auth_user(token, ticket, db)
        if user is None:
            await websocket.close(code=4401)
            return
        if get_permission(db, workflow_id, user) is None:
            await websocket.close(code=4404)
            return
        identity = _presence_identity(user)
        user_id = user.id
    finally:
        db.close()

    await websocket.accept()
    if not _ws_try_acquire(user_id):
        try:
            await websocket.send_json({"type": "error", "error": "Connection limit reached."})
        finally:
            await websocket.close(code=4429)
        return

    room = _presence_rooms.setdefault(workflow_id, {})
    entry = room.get(user_id)
    if entry is None:
        entry = {"user": identity, "sockets": set()}
        room[user_id] = entry
    entry["sockets"].add(websocket)
    await _broadcast_presence(workflow_id)

    try:
        while True:
            message = await websocket.receive_text()
            if message.strip().lower() == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.debug("presence websocket closed unexpectedly workflow=%s", workflow_id, exc_info=True)
    finally:
        _ws_release(user_id)
        room = _presence_rooms.get(workflow_id)
        current = room.get(user_id) if room is not None else None
        if room is not None and current is not None:
            current["sockets"].discard(websocket)
            if not current["sockets"]:
                room.pop(user_id, None)
        if room == {}:
            _presence_rooms.pop(workflow_id, None)
        await _broadcast_presence(workflow_id)


@router.websocket("/api/ws/executions/{execution_id}")
async def ws_execution_stream(
    execution_id: str,
    websocket: WebSocket,
    token: str | None = None,
    ticket: str | None = None,
) -> None:
    db = get_session()
    try:
        user = _auth_user(token, ticket, db)
        if user is None:
            await websocket.close(code=4401)
            return

        rec = db.get(Execution, execution_id)
        if rec is None or rec.user_id != user.id:
            await websocket.close(code=4404)
            return
        user_id = user.id
    finally:
        db.close()

    await websocket.accept()

    if not _ws_try_acquire(user_id):
        try:
            await websocket.send_json({"type": "error", "error": "Connection limit reached."})
        finally:
            await websocket.close(code=4429)
        return

    # Drain both event sources: the in-process bus (embedded consumer,
    # dev default) and the durable events table (external workers).
    # Only one is ever active per execution, so the two
    # watermarks never conflict.
    bus_after = 0  # watermark: in-process bus
    db_after = 0   # watermark: durable events
    last_error: dict | None = None
    last_auth_check = asyncio.get_event_loop().time()
    connected_at = last_auth_check
    last_activity = last_auth_check
    last_db_poll = 0.0
    idle_ticks = 0
    try:
        while True:
            now = asyncio.get_event_loop().time()
            if now - connected_at >= _WS_MAX_LIFETIME_S:
                await websocket.send_json({"type": "error", "error": "Connection lifetime limit reached."})
                break
            if now - last_activity >= _WS_IDLE_TIMEOUT_S:
                await websocket.send_json({"type": "error", "error": "Idle timeout."})
                break

            # Re-validate user every 60 seconds (WebSocket re-validation)
            if now - last_auth_check >= 60:
                with get_session() as poll_db:
                    u = poll_db.get(User, user_id)
                    if u is None or not u.active:
                        await websocket.send_json({"type": "error", "error": "Session invalidated."})
                        break
                last_auth_check = now

            events: list[dict[str, Any]] = bus.drain(execution_id, bus_after)
            if events:
                bus_after = events[-1]["seq"]
                last_activity = now
                idle_ticks = 0

            # Only query DB if in-process bus had no events or periodic DB sync is due
            # (drastically reduces connection pool churn while preserving external worker streaming)
            db_events: list[dict[str, Any]] = []
            exec_status: str | None = None
            exec_error: Any = None

            should_poll_db = (
                not events
                and (now - last_db_poll >= min(0.35, 0.05 + idle_ticks * 0.03) or idle_ticks == 0)
            )

            if should_poll_db:
                last_db_poll = now
                with get_session() as poll_db:
                    db_events, db_after = _drain_db_events(poll_db, execution_id, db_after)
                    # Use fast 2-column projected query instead of loading complete Execution entity
                    status_row = poll_db.execute(
                        select(Execution.status, Execution.error).where(Execution.id == execution_id)
                    ).first()
                    if status_row:
                        exec_status, exec_error = status_row[0], status_row[1]

            if db_events:
                events.extend(db_events)
                events.sort(key=lambda ev: ev.get("seq", 0))

            terminal_sent = False
            for ev in events:
                await websocket.send_json(ev)
                if ev.get("event") == "node.failed":
                    last_error = ev.get("error")
                status = TERMINAL_STATUS.get(ev.get("event", ""))
                if status is not None:
                    # Confirm DB commit landed without blocking unnecessarily on fast runs.
                    error = exec_error if exec_error is not None else last_error
                    committed_status = exec_status
                    if committed_status not in TERMINAL_STATUSES:
                        for _ in range(30):
                            with get_session() as poll_db:
                                row = poll_db.execute(
                                    select(Execution.status, Execution.error).where(Execution.id == execution_id)
                                ).first()
                                if row and row[0] in TERMINAL_STATUSES:
                                    committed_status = row[0]
                                    if row[1] is not None:
                                        error = row[1]
                                    break
                            await asyncio.sleep(0.04)
                    terminal: dict[str, Any] = {
                        "type": "execution.terminal",
                        "status": committed_status if committed_status in TERMINAL_STATUSES else status,
                        "error": error,
                    }
                    await websocket.send_json(terminal)
                    terminal_sent = True
                    break

            if terminal_sent:
                break

            if exec_status in TERMINAL_STATUSES:
                for ev in bus.drain(execution_id, bus_after):
                    bus_after = ev["seq"]
                    await websocket.send_json(ev)
                await websocket.send_json(
                    {"type": "execution.terminal", "status": exec_status, "error": exec_error}
                )
                break

            if events:
                await asyncio.sleep(DRAIN_INTERVAL_S)
            else:
                idle_ticks += 1
                await asyncio.sleep(min(0.20, DRAIN_INTERVAL_S + (idle_ticks * 0.02)))
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.warning(f"[ws] Execution {execution_id} stream error: {exc}", exc_info=True)
    finally:
        _ws_release(user_id)
        try:
            await websocket.close()
        except Exception:
            pass
