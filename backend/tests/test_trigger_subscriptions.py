"""Trigger subscription registration and verification tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.credentials.service import create_for_user
from app.db import get_session
from app.models import User, WebhookTrigger, WorkflowRecord
from app.services import trigger_subscriptions
from tests.test_api.conftest import register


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
