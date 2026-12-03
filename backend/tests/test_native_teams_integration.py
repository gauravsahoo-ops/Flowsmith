"""Phase 51 integration: Microsoft Teams as the final native trigger.

The Teams poller unit tests fake every Graph response.  This module proves the
poller is wired into the real node/polling registries and the shared polling
daemon: node recognition, ``sync_webhooks`` row creation, per-target cursor
isolation, per-target 410 recovery, delivery/dedupe, and the final audited
trigger partition (88 external native / 4 native aliases / 0 unsupported /
3 deprecated = 95).
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.connectors.native_triggers import (
    DEPRECATED_TRIGGER_ALIAS_KEYS,
    EXTERNALLY_NATIVE_TRIGGER_KEYS,
    NATIVE_TRIGGER_ALIAS_KEYS,
    UNSUPPORTED_TRIGGER_ALIAS_KEYS,
)
from app.connectors.naming import DEPRECATED_CONNECTOR_KEYS
from app.db import get_session
from app.models import PollingTrigger, User, WorkflowRecord
from app.nodes.native_polling_triggers import (
    NATIVE_POLLING_NODE_CLASSES,
    NativePollingTriggerNode,
)
from app.nodes.registry import NODE_REGISTRY
from app.services import polling_triggers
from app.triggers import native_pollers as base_pollers
from app.triggers.native_pollers import (
    fetch_native_poll,
    get_native_poller,
    validate_native_poller_key,
)
from app.triggers.native_pollers_extra import UNSUPPORTED_EXTRA_NATIVE_POLLERS
from app.triggers.native_teams_poller import (
    TEAMS_POLLER_KEY,
    MicrosoftTeamsPoller,
    TeamsTarget,
)
from app.triggers.registry import (
    POLL_TRIGGER_TYPES,
    TRIGGER_NODE_TYPES,
    sync_webhooks,
)

GRAPH = "https://graph.microsoft.com/v1.0"
CHANNEL_A = TeamsTarget(kind="channel", team_id="team-1", channel_id="channel-1")
CHANNEL_B = TeamsTarget(kind="channel", team_id="team-2", channel_id="channel-2")


class FakeResponse:
    def __init__(self, status_code: int = 200, *, payload=None, text: str = ""):
        self.status_code = status_code
        self._payload = payload
        self.headers: dict[str, str] = {}
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no JSON payload")
        return self._payload


class FakeHttpClient:
    def __init__(self, *responses: FakeResponse) -> None:
        self.responses = list(responses)
        self.requests: list[dict] = []

    async def request(self, method: str, url: str, **kwargs):
        self.requests.append({"method": method, "url": url, **kwargs})
        if not self.responses:
            raise AssertionError(f"unexpected HTTP request: {method} {url}")
        return self.responses.pop(0)

    async def aclose(self) -> None:
        return None


def _credentials() -> dict:
    return {
        "access_token": "delegated-token",
        "expires_at": time.time() + 3600,
        "refresh_token": "refresh-token",
        "tenant_id": "contoso.onmicrosoft.com",
        "client_id": "client-id",
        "client_secret": "client-secret",
    }


def _channel_delta(target: TeamsTarget, token: str) -> str:
    return (
        f"{GRAPH}/teams/{target.team_id}/channels/{target.channel_id}"
        f"/messages/delta?$deltatoken={token}"
    )


def _message(message_id: str) -> dict:
    return {
        "id": message_id,
        "messageType": "message",
        "createdDateTime": "2026-01-01T00:00:00Z",
        "body": {"contentType": "text", "content": message_id},
    }


def _entry(target: TeamsTarget, delta_link: str) -> dict:
    return {
        "kind": "channel",
        "team_id": target.team_id,
        "channel_id": target.channel_id,
        "delta_link": delta_link,
    }


def _cursor(*entries: tuple[TeamsTarget, dict]) -> dict:
    return {"version": 1, "targets": {target.key: entry for target, entry in entries}}


def _seed_workflow(nodes: list[dict], *, wf_id: str = "wf_teams") -> None:
    with get_session() as db:
        if db.get(User, 1) is None:
            db.add(User(id=1, email="teams-integration@example.com", password_hash="x"))
            db.commit()
        db.add(WorkflowRecord(
            id=wf_id,
            user_id=1,
            name="Teams polling",
            version=1,
            active=True,
            data={
                "id": wf_id,
                "name": "Teams polling",
                "nodes": nodes,
                "connections": [],
                "settings": {},
            },
        ))
        db.commit()


def _sync() -> None:
    with get_session() as db:
        sync_webhooks(db)


def _row() -> PollingTrigger:
    with get_session() as db:
        row = db.scalar(
            select(PollingTrigger).where(
                PollingTrigger.node_id == "teams",
            )
        )
        assert row is not None
        return row


def _make_due() -> None:
    with get_session() as db:
        row = db.scalar(
            select(PollingTrigger).where(PollingTrigger.node_id == "teams")
        )
        assert row is not None
        row.next_poll_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()


# ---------------------------------------------------------------------------
# Node registration and polling recognition
# ---------------------------------------------------------------------------


def test_teams_trigger_is_a_registered_native_poller():
    assert TEAMS_POLLER_KEY in TRIGGER_NODE_TYPES
    assert TEAMS_POLLER_KEY in POLL_TRIGGER_TYPES
    assert base_pollers.NATIVE_POLLER_NODE_TYPES[TEAMS_POLLER_KEY] == TEAMS_POLLER_KEY
    assert base_pollers.native_poller_key_for_node(TEAMS_POLLER_KEY) == TEAMS_POLLER_KEY
    assert validate_native_poller_key(TEAMS_POLLER_KEY) is True
    assert TEAMS_POLLER_KEY not in base_pollers.UNSUPPORTED_NATIVE_POLLERS
    assert TEAMS_POLLER_KEY not in UNSUPPORTED_EXTRA_NATIVE_POLLERS

    poller = get_native_poller(
        TEAMS_POLLER_KEY,
        options={
            "targets": ["19:abc@thread.v2"],
            "mailbox": "user@contoso.com",
        },
    )
    assert isinstance(poller, MicrosoftTeamsPoller)

    node_cls = NODE_REGISTRY.get(TEAMS_POLLER_KEY)
    assert node_cls is not None
    assert issubclass(node_cls, NativePollingTriggerNode)
    assert node_cls.node_type == TEAMS_POLLER_KEY
    assert node_cls in NATIVE_POLLING_NODE_CLASSES
    properties = node_cls.parameters_schema.model_json_schema()["properties"]
    assert {
        "targets",
        "mailbox",
        "max_results",
        "max_pages",
        "bootstrap_pages",
        "timeout_seconds",
    } <= set(properties)
    assert "endpoint_url" not in properties


def test_sync_webhooks_creates_the_teams_native_polling_row():
    _seed_workflow([
        {
            "id": "teams",
            "type": TEAMS_POLLER_KEY,
            "parameters": {
                "targets": [
                    {"team_id": "team-1", "channel_id": "channel-1"},
                    "19:abc@thread.v2",
                ],
                "mailbox": "user@contoso.com",
                "interval_seconds": 300,
            },
            "credentials": {},
        }
    ])

    _sync()

    row = _row()
    assert row.url == f"native://{TEAMS_POLLER_KEY}"
    assert row.method == "GET"
    assert row.status == "active"
    assert row.interval_seconds == 300
    assert row.json_body["native_poller"] == TEAMS_POLLER_KEY
    assert row.json_body["cursor"] is None

    options = row.json_body["options"]
    assert options["mailbox"] == "user@contoso.com"
    assert options["max_results"] == 50
    assert options["max_pages"] == 5
    assert "interval_seconds" not in options
    assert options["targets"][0]["team_id"] == "team-1"
    assert options["targets"][0]["channel_id"] == "channel-1"
    assert options["targets"][1] == "19:abc@thread.v2"

    # A workflow save/re-sync keeps the live multi-target cursor.
    with get_session() as db:
        stored = db.scalar(
            select(PollingTrigger).where(PollingTrigger.node_id == "teams")
        )
        stored.json_body = {
            **stored.json_body,
            "cursor": _cursor(
                (CHANNEL_A, _entry(CHANNEL_A, _channel_delta(CHANNEL_A, "a0")))
            ),
        }
        db.commit()

    _sync()

    row = _row()
    assert row.json_body["cursor"]["targets"][CHANNEL_A.key]["delta_link"] == (
        _channel_delta(CHANNEL_A, "a0")
    )


# ---------------------------------------------------------------------------
# Per-target cursor isolation and 410 recovery
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_teams_fetch_keeps_an_independent_cursor_per_target():
    a0 = _channel_delta(CHANNEL_A, "a0")
    a1 = _channel_delta(CHANNEL_A, "a1")
    b0 = _channel_delta(CHANNEL_B, "b0")
    b1 = _channel_delta(CHANNEL_B, "b1")
    client = FakeHttpClient(
        FakeResponse(
            200,
            payload={"value": [_message("a-new")], "@odata.deltaLink": a1},
        ),
        FakeResponse(
            200,
            payload={"value": [_message("b-new")], "@odata.deltaLink": b1},
        ),
    )

    result = await fetch_native_poll(
        TEAMS_POLLER_KEY,
        credentials=_credentials(),
        cursor=_cursor(
            (CHANNEL_A, _entry(CHANNEL_A, a0)),
            (CHANNEL_B, _entry(CHANNEL_B, b0)),
        ),
        options={
            "targets": [
                {"team_id": "team-1", "channel_id": "channel-1"},
                {"team_id": "team-2", "channel_id": "channel-2"},
            ]
        },
        http_client=client,
    )

    assert [item["id"] for item in result.items] == ["a-new", "b-new"]
    assert [item["target_key"] for item in result.items] == [
        CHANNEL_A.key,
        CHANNEL_B.key,
    ]
    assert [request["url"] for request in client.requests] == [a0, b0]

    targets = result.next_cursor["targets"]
    assert targets[CHANNEL_A.key]["delta_link"] == a1
    assert targets[CHANNEL_B.key]["delta_link"] == b1
    assert targets[CHANNEL_A.key]["delta_link"] != targets[CHANNEL_B.key]["delta_link"]


@pytest.mark.asyncio
async def test_teams_410_resets_only_the_affected_target():
    a0 = _channel_delta(CHANNEL_A, "a0")
    b0 = _channel_delta(CHANNEL_B, "b0")
    b1 = _channel_delta(CHANNEL_B, "b1")
    client = FakeHttpClient(
        FakeResponse(410, text="resync required"),
        FakeResponse(
            200,
            payload={"value": [_message("b-new")], "@odata.deltaLink": b1},
        ),
    )

    result = await fetch_native_poll(
        TEAMS_POLLER_KEY,
        credentials=_credentials(),
        cursor=_cursor(
            (CHANNEL_A, _entry(CHANNEL_A, a0)),
            (CHANNEL_B, _entry(CHANNEL_B, b0)),
        ),
        options={
            "targets": [
                {"team_id": "team-1", "channel_id": "channel-1"},
                {"team_id": "team-2", "channel_id": "channel-2"},
            ]
        },
        http_client=client,
    )

    assert [item["id"] for item in result.items] == ["b-new"]
    assert result.metadata["resynced_targets"] == [CHANNEL_A.key]
    assert [request["url"] for request in client.requests] == [a0, b0]

    targets = result.next_cursor["targets"]
    reset = targets[CHANNEL_A.key]
    assert "delta_link" not in reset
    assert "next_link" not in reset
    assert reset["bootstrap"] is True
    assert reset["reset_count"] == 1
    # The other target keeps and advances its own cursor.
    assert targets[CHANNEL_B.key]["delta_link"] == b1
    assert "reset_count" not in targets[CHANNEL_B.key]


# ---------------------------------------------------------------------------
# Delivery and dedupe through the shared polling daemon
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_teams_delivery_dedupes_across_polls(monkeypatch):
    _seed_workflow([
        {
            "id": "teams",
            "type": TEAMS_POLLER_KEY,
            "parameters": {
                "targets": [{"team_id": "team-1", "channel_id": "channel-1"}],
                "interval_seconds": 60,
            },
            "credentials": {},
        }
    ])
    _sync()

    a0 = _channel_delta(CHANNEL_A, "a0")
    a1 = _channel_delta(CHANNEL_A, "a1")
    a2 = _channel_delta(CHANNEL_A, "a2")
    with get_session() as db:
        row = db.scalar(
            select(PollingTrigger).where(PollingTrigger.node_id == "teams")
        )
        row.json_body = {
            **row.json_body,
            "cursor": _cursor((CHANNEL_A, _entry(CHANNEL_A, a0))),
        }
        db.commit()

    poller = MicrosoftTeamsPoller(
        options={"targets": [{"team_id": "team-1", "channel_id": "channel-1"}]},
        http_client=FakeHttpClient(
            FakeResponse(
                200,
                payload={
                    "value": [_message("m1"), _message("m2")],
                    "@odata.deltaLink": a1,
                },
            ),
            FakeResponse(
                200,
                payload={
                    "value": [_message("m1"), _message("m3")],
                    "@odata.deltaLink": a2,
                },
            ),
        ),
    )

    async def fake_fetch_native(trigger, poller_key):
        assert poller_key == TEAMS_POLLER_KEY
        cursor = (trigger.json_body or {}).get("cursor")
        result = await poller.fetch(_credentials(), cursor)
        return polling_triggers.FetchResult(
            items=list(result.items),
            cursor=dict(result.next_cursor or {}),
            dedupe_keys=[poller.dedupe_key(item) for item in result.items],
        )

    monkeypatch.setattr(polling_triggers, "_fetch_native", fake_fetch_native)
    monkeypatch.setattr(
        "app.api.executions.has_running_execution",
        lambda db, workflow_id: False,
    )
    monkeypatch.setattr(
        "app.api.executions.workflow_workspace",
        lambda db, workflow_id: None,
    )

    deliveries: list[list[str]] = []

    def fake_start(db, **kwargs):
        deliveries.append([item["body"]["id"] for item in kwargs["trigger_items"]])
        return f"exec_{len(deliveries)}"

    monkeypatch.setattr("app.api.executions.start_execution", fake_start)

    _make_due()
    assert await polling_triggers.poll_due() == 1
    _make_due()
    assert await polling_triggers.poll_due() == 1

    # The repeat delivery of m1 is deduped by the daemon's seen keys.
    assert deliveries == [["m1", "m2"], ["m3"]]
    row = _row()
    assert row.last_error is None
    assert len(row.seen_keys) == 3
    assert row.json_body["cursor"]["targets"][CHANNEL_A.key]["delta_link"] == a2


# ---------------------------------------------------------------------------
# Final audited partition
# ---------------------------------------------------------------------------


def test_final_trigger_partition_is_88_4_0_2():
    all_keys = (
        NATIVE_TRIGGER_ALIAS_KEYS
        | EXTERNALLY_NATIVE_TRIGGER_KEYS
        | set(UNSUPPORTED_TRIGGER_ALIAS_KEYS)
    )
    assert len(NATIVE_TRIGGER_ALIAS_KEYS) == 4
    assert len(EXTERNALLY_NATIVE_TRIGGER_KEYS) == 88
    assert len(UNSUPPORTED_TRIGGER_ALIAS_KEYS) == 0
    assert len(DEPRECATED_TRIGGER_ALIAS_KEYS) == 2
    assert len(all_keys) == 92
    assert len(all_keys | DEPRECATED_TRIGGER_ALIAS_KEYS) == 94

    assert TEAMS_POLLER_KEY in EXTERNALLY_NATIVE_TRIGGER_KEYS
    assert TEAMS_POLLER_KEY not in UNSUPPORTED_TRIGGER_ALIAS_KEYS
    assert EXTERNALLY_NATIVE_TRIGGER_KEYS.isdisjoint(
        UNSUPPORTED_TRIGGER_ALIAS_KEYS
    )
    assert DEPRECATED_TRIGGER_ALIAS_KEYS <= set(DEPRECATED_CONNECTOR_KEYS)
    assert DEPRECATED_TRIGGER_ALIAS_KEYS.isdisjoint(all_keys)
