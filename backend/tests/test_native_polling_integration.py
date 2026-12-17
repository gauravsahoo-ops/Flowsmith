"""Phase 42 integration: native polling triggers in the real daemon.

These tests use the PostgreSQL harness because trigger reconciliation writes
``polling_triggers`` rows.  Provider HTTP calls are faked; credential
resolution is real (an encrypted Gmail credential is stored and decrypted).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.connectors import ConnectorErrorCode
from app.connectors.native_triggers import (
    EXTERNALLY_NATIVE_TRIGGER_KEYS,
    NATIVE_TRIGGER_ALIAS_KEYS,
    UNSUPPORTED_TRIGGER_ALIAS_KEYS,
)
from app.credentials.service import create_for_user
from app.db import get_session
from app.models import PollingTrigger, User, WorkflowRecord
from app.services import polling_triggers
from app.triggers.native_pollers import PollingError, PollResult
from app.triggers.registry import sync_webhooks


def _node(
    node_id: str,
    node_type: str,
    parameters: dict | None = None,
    credentials: dict | None = None,
) -> dict:
    return {
        "id": node_id,
        "type": node_type,
        "parameters": parameters or {},
        "credentials": credentials or {},
    }


def _seed_workflow(
    nodes: list[dict],
    *,
    wf_id: str = "wf_native",
    version: int = 1,
) -> None:
    with get_session() as db:
        if db.get(User, 1) is None:
            db.add(User(id=1, email="native-polling@example.com", password_hash="x"))
            db.commit()
        db.add(WorkflowRecord(
            id=wf_id,
            user_id=1,
            name="Native polling",
            version=version,
            active=True,
            data={
                "id": wf_id,
                "name": "Native polling",
                "nodes": nodes,
                "connections": [],
                "settings": {},
            },
        ))
        db.commit()


def _sync() -> None:
    with get_session() as db:
        sync_webhooks(db)


def _row(node_id: str = "poll") -> PollingTrigger:
    with get_session() as db:
        return db.scalar(
            select(PollingTrigger).where(PollingTrigger.node_id == node_id)
        )


def _make_due(node_id: str = "poll") -> None:
    with get_session() as db:
        trigger = db.scalar(
            select(PollingTrigger).where(PollingTrigger.node_id == node_id)
        )
        assert trigger is not None
        trigger.next_poll_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()


def test_trigger_alias_partition_includes_native_pollers():
    native_polling_keys = {
        "gmail_trigger",
        "google_calendar_trigger",
        "microsoft_outlook_trigger",
        "email_read_imap",
        "rss_feed_read_trigger",
    }

    assert len(NATIVE_TRIGGER_ALIAS_KEYS) == 4
    assert len(EXTERNALLY_NATIVE_TRIGGER_KEYS) == 89
    assert len(UNSUPPORTED_TRIGGER_ALIAS_KEYS) == 0
    assert len(
        NATIVE_TRIGGER_ALIAS_KEYS
        | EXTERNALLY_NATIVE_TRIGGER_KEYS
        | set(UNSUPPORTED_TRIGGER_ALIAS_KEYS)
    ) == 93
    assert native_polling_keys <= EXTERNALLY_NATIVE_TRIGGER_KEYS
    assert native_polling_keys.isdisjoint(UNSUPPORTED_TRIGGER_ALIAS_KEYS)
    assert "microsoft_teams_trigger" in EXTERNALLY_NATIVE_TRIGGER_KEYS


def test_sync_registers_all_native_polling_rows_and_preserves_cursor():
    _seed_workflow([
        _node("poll", "gmail_trigger"),
        _node("calendar", "google_calendar_trigger"),
        _node("outlook", "microsoft_outlook_trigger"),
        _node("imap", "email_read_imap"),
        _node("rss", "rss_feed_read_trigger", {"url": "https://example.com/feed.xml"}),
    ])

    _sync()

    with get_session() as db:
        rows = {
            trigger.node_id: trigger
            for trigger in db.scalars(select(PollingTrigger)).all()
        }
        assert set(rows) == {"poll", "calendar", "outlook", "imap", "rss"}
        assert rows["poll"].url == "native://gmail_trigger"
        assert rows["calendar"].url == "native://google_calendar_trigger"
        assert rows["outlook"].url == "native://microsoft_outlook_trigger"
        assert rows["imap"].url == "native://email_read_imap"
        assert rows["rss"].url == "native://rss_feed_read_trigger"

        for row in rows.values():
            assert row.status == "active"
            assert row.interval_seconds == 60
            body = row.json_body
            assert body["native_poller"] == row.url.removeprefix("native://")
            assert isinstance(body["options"], dict)
            assert body["cursor"] is None

        assert rows["poll"].json_body["options"]["max_results"] == 50
        assert rows["rss"].json_body["options"]["url"] == "https://example.com/feed.xml"

        # Simulate a live cursor and a workflow save that changes options.
        rows["poll"].json_body = {
            **rows["poll"].json_body,
            "cursor": {"history_id": "77"},
        }
        record = db.get(WorkflowRecord, "wf_native")
        data = dict(record.data)
        data["nodes"] = [
            {
                **node,
                "parameters": {"max_results": 25},
            }
            if node["id"] == "poll"
            else node
            for node in data["nodes"]
        ]
        record.data = data
        record.version = 2
        db.commit()

    _sync()

    with get_session() as db:
        row = db.scalar(select(PollingTrigger).where(PollingTrigger.node_id == "poll"))
        assert row.json_body["cursor"] == {"history_id": "77"}
        assert row.json_body["options"]["max_results"] == 25
        assert row.workflow_version == 2
        assert row.status == "active"


@pytest.mark.asyncio
async def test_native_fetch_branches_to_poller_with_resolved_credentials(monkeypatch):
    with get_session() as db:
        db.add(User(id=1, email="native-polling@example.com", password_hash="x"))
        db.commit()
        credential = create_for_user(
            db,
            1,
            "Gmail account",
            "gmail",
            {"refresh_token": "refresh-native", "user": "alerts@example.com"},
        )

    _seed_workflow([
        _node("poll", "gmail_trigger", credentials={"gmail": credential["id"]}),
    ])
    _sync()

    captured: dict = {}

    async def fake_fetch(
        poller_key, *, credentials=None, cursor=None, options=None, http_client=None
    ):
        captured.update(
            {
                "poller_key": poller_key,
                "credentials": credentials,
                "cursor": cursor,
                "options": options,
            }
        )
        return PollResult(
            items=[{"id": "m1", "threadId": "t1"}],
            next_cursor={"history_id": "900"},
        )

    monkeypatch.setattr(
        "app.triggers.native_pollers.fetch_native_poll", fake_fetch
    )

    with get_session() as db:
        trigger = db.scalar(
            select(PollingTrigger).where(PollingTrigger.node_id == "poll")
        )
        result = await polling_triggers._fetch(trigger)

    assert captured["poller_key"] == "gmail_trigger"
    assert captured["cursor"] is None
    assert captured["options"]["max_results"] == 50
    assert captured["credentials"]["refresh_token"] == "refresh-native"
    assert captured["credentials"]["_credential_id"] == credential["id"]

    assert result.items == [{"id": "m1", "threadId": "t1"}]
    assert result.cursor == {"history_id": "900"}
    assert result.dedupe_keys == ["gmail:message:m1"]


@pytest.mark.asyncio
async def test_zero_item_native_poll_still_persists_next_cursor(monkeypatch):
    _seed_workflow([_node("poll", "gmail_trigger")])
    _sync()
    with get_session() as db:
        trigger = db.scalar(
            select(PollingTrigger).where(PollingTrigger.node_id == "poll")
        )
        trigger.json_body = {
            **trigger.json_body,
            "cursor": {"history_id": "100"},
        }
        db.commit()

    async def fake_fetch(
        poller_key, *, credentials=None, cursor=None, options=None, http_client=None
    ):
        assert cursor == {"history_id": "100"}
        return PollResult(items=[], next_cursor={"history_id": "101"})

    monkeypatch.setattr(
        "app.triggers.native_pollers.fetch_native_poll", fake_fetch
    )
    monkeypatch.setattr(
        "app.api.executions.has_running_execution", lambda db, workflow_id: False
    )

    _make_due()
    assert await polling_triggers.poll_due() == 0

    row = _row()
    assert row.json_body["cursor"] == {"history_id": "101"}
    assert row.last_error is None


@pytest.mark.asyncio
async def test_reset_cursor_clears_cursor_and_applies_backoff(monkeypatch):
    _seed_workflow([_node("poll", "google_calendar_trigger")])
    _sync()
    with get_session() as db:
        trigger = db.scalar(
            select(PollingTrigger).where(PollingTrigger.node_id == "poll")
        )
        trigger.json_body = {
            **trigger.json_body,
            "cursor": {"sync_token": "expired"},
        }
        db.commit()

    async def expired_fetch(
        poller_key, *, credentials=None, cursor=None, options=None, http_client=None
    ):
        raise PollingError(
            ConnectorErrorCode.PROVIDER_ERROR,
            "sync token expired",
            retryable=True,
            retry_after=300,
            reset_cursor=True,
        )

    monkeypatch.setattr(
        "app.triggers.native_pollers.fetch_native_poll", expired_fetch
    )

    _make_due()
    before = datetime.now(UTC)
    assert await polling_triggers.poll_due() == 0

    row = _row()
    assert row.json_body["cursor"] is None
    assert row.json_body["native_poller"] == "google_calendar_trigger"
    assert "sync token expired" in (row.last_error or "")
    assert row.next_poll_at >= before + timedelta(seconds=290)


@pytest.mark.asyncio
async def test_generic_http_polling_still_works(monkeypatch):
    _seed_workflow([
        _node(
            "poll",
            "http_poll_trigger",
            {
                "url": "https://example.com/items",
                "items_path": "items",
                "dedupe_field": "id",
                "interval_seconds": 60,
            },
        ),
    ])
    _sync()

    class FakeResponse:
        status_code = 200
        headers = {"ETag": '"v1"'}

        def raise_for_status(self) -> None:
            return None

        def json(self):
            return {"items": [{"id": 1}, {"id": 2}]}

    class FakeClient:
        async def request(self, *args, **kwargs):
            return FakeResponse()

    started_calls: list[dict] = []

    def fake_start(db, **kwargs):
        started_calls.append(kwargs)
        return "exec_native"

    monkeypatch.setattr(
        "app.security.safe_http_client.get_safe_http_client",
        lambda: FakeClient(),
    )
    monkeypatch.setattr(
        "app.api.executions.has_running_execution", lambda db, workflow_id: False
    )
    monkeypatch.setattr(
        "app.api.executions.workflow_workspace", lambda db, workflow_id: None
    )
    monkeypatch.setattr("app.api.executions.start_execution", fake_start)

    _make_due()
    assert await polling_triggers.poll_due() == 1

    assert len(started_calls) == 1
    assert started_calls[0]["trigger"] == "poll"
    assert [item["body"]["id"] for item in started_calls[0]["trigger_items"]] == [1, 2]

    row = _row()
    assert row.last_error is None
    assert len(row.seen_keys) == 2
    assert row.json_body is None
