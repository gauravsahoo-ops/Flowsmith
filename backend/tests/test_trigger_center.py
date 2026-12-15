"""Trigger Center API: scoped inventory, polling controls, and schedule preview."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.db import get_session
from app.models import (
    PollingTrigger,
    ScheduleTrigger,
    WebhookTrigger,
    WorkflowRecord,
)
from tests.test_api.conftest import auth_headers, register


def _seed_workflow(user: dict, suffix: str) -> tuple[str, str]:
    db = get_session()
    try:
        workflow = WorkflowRecord(
            id=f"wf_trigger_center_{suffix}",
            user_id=user["user"]["id"],
            workspace_id=None,
            name=f"Trigger Center {suffix}",
            version=1,
            data={
                "id": f"wf_trigger_center_{suffix}",
                "name": f"Trigger Center {suffix}",
                "nodes": [],
                "connections": [],
                "settings": {},
            },
            active=True,
        )
        db.add(workflow)
        db.flush()
        webhook = WebhookTrigger(
            id=f"wh_trigger_center_{suffix}",
            workflow_id=workflow.id,
            user_id=user["user"]["id"],
            workflow_version=1,
            workflow_data=workflow.data,
            path=f"trigger-center-{suffix}",
            method="POST",
            status="active",
        )
        schedule = ScheduleTrigger(
            id=f"sch_trigger_center_{suffix}",
            workflow_id=workflow.id,
            user_id=user["user"]["id"],
            workflow_version=1,
            workflow_data=workflow.data,
            node_id="schedule-node",
            cron="*/5 * * * *",
            timezone="UTC",
            status="active",
            interval_type="minutes",
            interval_value=5,
        )
        poller = PollingTrigger(
            id=f"poll_trigger_center_{suffix}",
            workflow_id=workflow.id,
            user_id=user["user"]["id"],
            workflow_version=1,
            workflow_data=workflow.data,
            node_id="poll-node",
            url="https://example.com/feed",
            method="GET",
            headers={},
            json_body={"cursor": {"page": 3}},
            items_path="items",
            dedupe_field="id",
            interval_seconds=60,
            status="active",
            next_poll_at=datetime.now(UTC) + timedelta(minutes=1),
            seen_keys=["a", "b"],
        )
        db.add_all([webhook, schedule, poller])
        db.commit()
        return workflow.id, poller.id
    finally:
        db.close()


def test_trigger_overview_is_scoped_and_reports_health(client):
    owner = register(client, "trigger-center-owner@example.com")
    workflow_id, poller_id = _seed_workflow(owner, "owner")
    headers = auth_headers(owner["token"])

    response = client.get("/api/triggers/overview", headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["counts"]["webhooks"] == 1
    assert data["counts"]["schedules"] == 1
    assert data["counts"]["polling"] == 1
    assert data["counts"]["unhealthy"] == 0
    assert data["webhooks"][0]["workflow_name"] == "Trigger Center owner"
    assert data["schedules"][0]["next_run_at"]
    poller = data["polling"][0]
    assert poller["id"] == poller_id
    assert poller["seen_count"] == 2
    assert poller["has_cursor"] is True
    assert poller["workflow_id"] == workflow_id

    stranger = register(client, "trigger-center-stranger@example.com")
    stranger_headers = auth_headers(stranger["token"])
    hidden = client.get("/api/triggers/overview", headers=stranger_headers)
    assert hidden.status_code == 200, hidden.text
    hidden_data = hidden.json()["data"]
    assert hidden_data["counts"]["polling"] == 0
    assert hidden_data["polling"] == []


def test_polling_controls_are_guarded_and_reset_cursor_state(client):
    owner = register(client, "trigger-center-controls@example.com")
    _, poller_id = _seed_workflow(owner, "controls")
    headers = auth_headers(owner["token"])

    paused = client.patch(
        f"/api/triggers/polling/{poller_id}",
        json={"status": "paused"},
        headers=headers,
    )
    assert paused.status_code == 200, paused.text
    assert paused.json()["data"]["status"] == "paused"

    resumed = client.patch(
        f"/api/triggers/polling/{poller_id}",
        json={"status": "active", "interval_seconds": 120},
        headers=headers,
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["data"]["interval_seconds"] == 120
    assert resumed.json()["data"]["status"] == "active"

    queued = client.post(f"/api/triggers/polling/{poller_id}/run", headers=headers)
    assert queued.status_code == 202, queued.text
    assert queued.json()["data"]["queued"] is True

    reset = client.post(f"/api/triggers/polling/{poller_id}/reset", headers=headers)
    assert reset.status_code == 200, reset.text
    assert reset.json()["data"]["reset"] is True

    db = get_session()
    try:
        row = db.get(PollingTrigger, poller_id)
        assert row is not None
        assert row.seen_keys == []
        assert (row.json_body or {}).get("cursor") is None
    finally:
        db.close()

    stranger = register(client, "trigger-center-controls-other@example.com")
    stranger_headers = auth_headers(stranger["token"])
    denied = client.patch(
        f"/api/triggers/polling/{poller_id}",
        json={"status": "paused"},
        headers=stranger_headers,
    )
    assert denied.status_code == 404, denied.text


def test_schedule_preview_validates_rules_and_returns_next_runs(client):
    user = register(client, "trigger-center-preview@example.com")
    headers = auth_headers(user["token"])

    response = client.post(
        "/api/triggers/schedules/preview",
        json={
            "rules": [
                {"interval": "minutes", "value": 15, "timezone": "UTC"},
                {"interval": "cron", "cron": "0 9 * * 1-5", "timezone": "UTC"},
                {"interval": "seconds", "value": 30, "timezone": "UTC"},
            ],
            "count": 3,
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    rows = response.json()["data"]
    assert len(rows) == 3
    assert all(len(row["next_runs"]) == 3 for row in rows)
    assert rows[0]["cron"] == "*/15 * * * *"
    assert rows[1]["cron"] == "0 9 * * 1-5"

    simple = client.get(
        "/api/triggers/schedules/preview?cron=*/10+*+*+*+*&timezone=UTC&count=4",
        headers=headers,
    )
    assert simple.status_code == 200, simple.text
    assert len(simple.json()["data"]["next_runs"]) == 4

    invalid = client.get(
        "/api/triggers/schedules/preview?cron=not-a-cron&timezone=UTC",
        headers=headers,
    )
    assert invalid.status_code == 422, invalid.text
