"""Generic HTTP polling trigger daemon.

Claims due rows with PostgreSQL row locks, fetches JSON with the shared
SSRF-safe HTTP client, deduplicates items, and starts one workflow execution
with the new items. Polling is deliberately generic; provider-specific
subscription registration remains separate.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_session
from app.models import PollingTrigger

logger = logging.getLogger("triggers.polling")

POLL_TICK_SECONDS = 5
POLL_BATCH_SIZE = 20
MAX_ITEMS_PER_POLL = 100
MAX_SEEN_KEYS = 1000


def _dig(data: Any, path: str) -> Any:
    current = data
    for part in [part for part in path.split(".") if part]:
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit():
            index = int(part)
            current = current[index] if index < len(current) else None
        else:
            return None
        if current is None:
            return None
    return current


def _extract_items(payload: Any, path: str) -> list[Any]:
    value = _dig(payload, path) if path else payload
    if isinstance(value, list):
        return value[:MAX_ITEMS_PER_POLL]
    if value is None:
        return []
    return [value]


def _dedupe_key(item: Any, field: str) -> str:
    value = _dig(item, field) if field else None
    if value is None:
        value = item
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


@dataclass
class FetchResult:
    """One poll result.

    Generic HTTP polls only populate ``payload``; native provider polls also
    supply the parsed items, the provider's dedupe keys, and the next cursor
    that the daemon must persist on the trigger row.
    """

    payload: Any = None
    headers: dict[str, str] = field(default_factory=dict)
    items: list[Any] | None = None
    cursor: dict[str, Any] | None = None
    dedupe_keys: list[str] | None = None


def _native_poller_key(trigger: PollingTrigger) -> str:
    body = trigger.json_body
    if not isinstance(body, dict):
        return ""
    value = body.get("native_poller")
    return value.strip() if isinstance(value, str) else ""


def _trigger_node(trigger: PollingTrigger) -> dict[str, Any] | None:
    data = trigger.workflow_data if isinstance(trigger.workflow_data, dict) else {}
    nodes = data.get("nodes")
    if not isinstance(nodes, list):
        return None
    for node in nodes:
        if isinstance(node, dict) and str(node.get("id") or "") == str(trigger.node_id):
            return node
    return None


def _resolve_native_credentials(
    trigger: PollingTrigger, poller: Any
) -> dict[str, Any]:
    """Decrypt the workflow node's credential refs for this trigger's user."""
    node = _trigger_node(trigger)
    refs = node.get("credentials") if isinstance(node, dict) else None
    if not isinstance(refs, dict) or not refs:
        return {}

    from app.credentials.service import resolve_credentials
    from app.db import get_session

    db = get_session()
    try:
        resolved = resolve_credentials(
            db,
            trigger.user_id,
            {str(key): str(value) for key, value in refs.items()},
        )
    finally:
        db.close()

    credential_type = getattr(poller, "credential_type", None)
    if credential_type and credential_type in resolved:
        return resolved[credential_type]
    if resolved:
        return next(iter(resolved.values()))
    return {}


async def _fetch_native(trigger: PollingTrigger, poller_key: str) -> FetchResult:
    from app.triggers.native_pollers import fetch_native_poll, get_native_poller

    body = trigger.json_body if isinstance(trigger.json_body, dict) else {}
    options = body.get("options") if isinstance(body.get("options"), dict) else {}
    cursor = body.get("cursor")
    poller = get_native_poller(poller_key, options=options)
    credentials = _resolve_native_credentials(trigger, poller)
    result = await fetch_native_poll(
        poller_key,
        credentials=credentials,
        cursor=cursor,
        options=options,
    )
    items = list(result.items or [])
    return FetchResult(
        items=items,
        cursor=dict(result.next_cursor or {}),
        dedupe_keys=[poller.dedupe_key(item) for item in items],
    )


async def _fetch(trigger: PollingTrigger) -> FetchResult | tuple[Any, Any]:
    poller_key = _native_poller_key(trigger)
    if poller_key:
        return await _fetch_native(trigger, poller_key)

    from app.security.safe_http_client import get_safe_http_client

    client = get_safe_http_client()
    response = await client.request(
        trigger.method,
        trigger.url,
        headers=trigger.headers or None,
        json=trigger.json_body if trigger.method == "POST" else None,
        timeout=30.0,
        max_response_bytes=2 * 1024 * 1024,
    )
    response.raise_for_status()
    return FetchResult(payload=response.json(), headers=dict(response.headers))


def _queue_items(db: Session, trigger: PollingTrigger, items: list[Any]) -> bool:
    from app.api.executions import has_running_execution, start_execution, workflow_workspace

    if has_running_execution(db, trigger.workflow_id):
        return False
    workspace_id = workflow_workspace(db, trigger.workflow_id)
    start_execution(
        db,
        workflow_id=trigger.workflow_id,
        user_id=trigger.user_id,
        version=trigger.workflow_version,
        workflow_data=trigger.workflow_data,
        trigger="poll",
        trigger_items=[
            {"body": item, "headers": {}, "query": {}, "params": {}}
            for item in items
        ],
        workspace_id=workspace_id,
    )
    return True


async def poll_due(now: datetime | None = None) -> int:
    """Poll due triggers; returns the number of executions started."""
    now = now or datetime.now(UTC)
    db = get_session()
    started = 0
    try:
        due = db.execute(
            select(PollingTrigger)
            .where(
                PollingTrigger.status == "active",
                PollingTrigger.next_poll_at <= now,
            )
            .order_by(PollingTrigger.next_poll_at)
            .limit(POLL_BATCH_SIZE)
            .with_for_update(skip_locked=True)
        ).scalars().all()
        for trigger in due:
            trigger.next_poll_at = now + timedelta(seconds=max(30, trigger.interval_seconds))
            trigger.last_polled_at = now
            db.commit()
            try:
                result = await _fetch(trigger)
                if isinstance(result, FetchResult):
                    payload = result.payload
                    items = (
                        result.items
                        if result.items is not None
                        else _extract_items(payload, trigger.items_path)
                    )
                    next_cursor = result.cursor
                    dedupe_keys = result.dedupe_keys
                else:
                    # Back-compat for fakes/tests that return a (payload,
                    # headers) tuple.
                    payload, _headers = result
                    items = _extract_items(payload, trigger.items_path)
                    next_cursor = None
                    dedupe_keys = None

                seen = [str(key) for key in (trigger.seen_keys or [])]
                seen_set = set(seen)
                new_items: list[Any] = []
                new_keys: list[str] = []
                for index, item in enumerate(items):
                    if dedupe_keys is not None and index < len(dedupe_keys):
                        key = dedupe_keys[index]
                    else:
                        key = _dedupe_key(item, trigger.dedupe_field)
                    if key in seen_set:
                        continue
                    seen_set.add(key)
                    new_keys.append(key)
                    new_items.append(item)

                blocked = False
                if new_items:
                    if _queue_items(db, trigger, new_items):
                        trigger.seen_keys = (seen + new_keys)[-MAX_SEEN_KEYS:]
                        trigger.last_error = None
                        started += 1
                    else:
                        trigger.last_error = "workflow already running"
                        blocked = True
                else:
                    trigger.last_error = None

                # Native pollers return a durable cursor even when the poll
                # found no new items (syncToken/deltaLink/historyId/ETag).
                # Persist it after every successful, unblocked poll.
                if next_cursor is not None and not blocked:
                    body = dict(trigger.json_body or {})
                    body["cursor"] = next_cursor
                    trigger.json_body = body
                db.commit()
            except Exception as exc:
                db.rollback()
                trigger = db.get(PollingTrigger, trigger.id)
                if trigger is not None:
                    trigger.last_error = str(exc)[:1000]
                    delay = max(30, trigger.interval_seconds)
                    try:
                        from app.triggers.native_pollers import (
                            PollingError,
                            next_poll_delay,
                        )

                        delay = next_poll_delay(trigger.interval_seconds, exc)
                        if isinstance(exc, PollingError) and exc.reset_cursor:
                            body = dict(trigger.json_body or {})
                            body["cursor"] = None
                            trigger.json_body = body
                    except Exception:
                        logger.debug(
                            "native backoff metadata unavailable for trigger %s",
                            trigger.id,
                            exc_info=True,
                        )
                    trigger.next_poll_at = now + timedelta(seconds=delay)
                    db.commit()
                logger.warning("polling trigger %s failed: %s", trigger.id if trigger else "?", exc)
        return started
    finally:
        db.close()


class PollingDaemon:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None

    async def ensure_started(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        while True:
            try:
                await poll_due()
            except Exception:
                logger.exception("polling trigger tick failed")
            await asyncio.sleep(POLL_TICK_SECONDS)

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


polling_daemon = PollingDaemon()
