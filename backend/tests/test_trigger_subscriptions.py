"""Trigger subscription registration and verification tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.credentials.service import create_for_user
from app.db import get_session
from app.models import TriggerSubscription, User, WebhookTrigger, WorkflowRecord
from app.services import trigger_subscriptions
from tests.test_api.conftest import auth_headers, register


def test_google_subscription_creation_and_channel_verification(client, monkeypatch):
    data = register(client, "subs@example.com")
    db = get_session()
    try:
        wf = WorkflowRecord(
            id=f"wf_sub_{data['user']['id']}",
            user_id=data["user"]["id"],
            workspace_id=None,
            name="Sub workflow",
            version=1,
            data={"id": f"wf_sub_{data['user']['id']}", "name": "Sub", "nodes": [], "connections": [], "settings": {}},
            active=False,
        )
        db.add(wf)
        db.flush()
        webhook = WebhookTrigger(
            id=f"wh_sub_{data['user']['id']}",
            workflow_id=wf.id,
            user_id=data["user"]["id"],
            workflow_version=1,
            workflow_data=wf.data,
            path=f"sub-{data['user']['id']}",
            method="POST",
            status="active",
        )
        db.add(webhook)
        db.commit()
        cred = create_for_user(
            db,
            data["user"]["id"],
            "Drive trigger",
            "google_drive",
            {"refresh_token": "refresh", "user": "u@example.com"},
        )

        async def fake_create(creds, path):
            return "channel-1", "channel-secret", datetime.now(UTC) + timedelta(days=1)

        monkeypatch.setattr(trigger_subscriptions, "_create_google", fake_create)
        import asyncio

        row = asyncio.run(
            trigger_subscriptions.create_subscription(
                db,
                db.get(User, data["user"]["id"]),
                workflow_id=wf.id,
                provider="google_drive",
                resource="file-id",
                credential_id=cred["id"],
            )
        )
        assert row.external_id == "channel-1"
        assert row.channel_token_encrypted and "channel-secret" not in row.channel_token_encrypted
        assert trigger_subscriptions.verify_google_channel(
            db, webhook.path, "channel-1", "channel-secret"
        ) is not None
        assert trigger_subscriptions.verify_google_channel(
            db, webhook.path, "channel-1", "wrong"
        ) is None
    finally:
        db.close()


def test_trigger_subscription_api_create_list_renew_delete(client, monkeypatch):
    data = register(client, "subs-api@example.com")
    headers = auth_headers(data["token"])
    db = get_session()
    try:
        wf = WorkflowRecord(
            id=f"wf_sub_api_{data['user']['id']}",
            user_id=data["user"]["id"],
            workspace_id=None,
            name="Sub API workflow",
            version=1,
            data={
                "id": f"wf_sub_api_{data['user']['id']}",
                "name": "Sub API",
                "nodes": [],
                "connections": [],
                "settings": {},
            },
            active=False,
        )
        db.add(wf)
        db.flush()
        webhook = WebhookTrigger(
            id=f"wh_sub_api_{data['user']['id']}",
            workflow_id=wf.id,
            user_id=data["user"]["id"],
            workflow_version=1,
            workflow_data=wf.data,
            path=f"sub-api-{data['user']['id']}",
            method="POST",
            status="active",
        )
        db.add(webhook)
        db.commit()
        cred = create_for_user(
            db,
            data["user"]["id"],
            "Drive API trigger",
            "google_drive",
            {"refresh_token": "refresh", "user": "u@example.com"},
        )
        webhook_path = webhook.path
        workflow_id = wf.id
        credential_id = cred["id"]
    finally:
        db.close()

    channels = iter(
        [
            ("channel-1", "channel-secret-1", datetime.now(UTC) + timedelta(days=6)),
            ("channel-2", "channel-secret-2", datetime.now(UTC) + timedelta(days=6)),
        ]
    )
    stopped = []

    async def fake_create(creds, path):
        assert path == webhook_path
        return next(channels)

    async def fake_stop(creds, subscription):
        stopped.append(subscription.external_id)

    monkeypatch.setattr(trigger_subscriptions, "_create_google", fake_create)
    monkeypatch.setattr(trigger_subscriptions, "_stop_google", fake_stop)

    created = client.post(
        "/api/trigger-subscriptions",
        json={
            "workflow_id": workflow_id,
            "provider": "google_drive",
            "resource": "file-123",
            "credential_id": credential_id,
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    sub = created.json()["data"]
    assert sub["provider"] == "google_drive"
    assert sub["resource"] == "file-123"
    assert sub["status"] == "active"

    listed = client.get(
        f"/api/trigger-subscriptions?workflow_id={workflow_id}", headers=headers
    )
    assert listed.status_code == 200, listed.text
    rows = listed.json()["data"]
    assert [row["id"] for row in rows] == [sub["id"]]

    sync = client.post(
        f"/api/webhooks/{webhook_path}",
        headers={
            "x-goog-channel-id": "channel-1",
            "x-goog-channel-token": "channel-secret-1",
            "x-goog-resource-state": "sync",
        },
    )
    assert sync.status_code == 200, sync.text
    bad_sync = client.post(
        f"/api/webhooks/{webhook_path}",
        headers={
            "x-goog-channel-id": "channel-1",
            "x-goog-channel-token": "wrong",
            "x-goog-resource-state": "sync",
        },
    )
    assert bad_sync.status_code == 401, bad_sync.text

    renewed = client.post(
        f"/api/trigger-subscriptions/{sub['id']}/renew", headers=headers
    )
    assert renewed.status_code == 200, renewed.text
    assert stopped == ["channel-1"]
    db = get_session()
    try:
        row = db.get(TriggerSubscription, sub["id"])
        assert row.external_id == "channel-2"
        assert trigger_subscriptions.verify_google_channel(
            db, webhook_path, "channel-2", "channel-secret-2"
        ) is not None
        assert trigger_subscriptions.verify_google_channel(
            db, webhook_path, "channel-1", "channel-secret-1"
        ) is None
    finally:
        db.close()

    deleted = client.delete(
        f"/api/trigger-subscriptions/{sub['id']}", headers=headers
    )
    assert deleted.status_code == 204
    assert stopped == ["channel-1", "channel-2"]
    db = get_session()
    try:
        assert db.get(TriggerSubscription, sub["id"]) is None
    finally:
        db.close()
