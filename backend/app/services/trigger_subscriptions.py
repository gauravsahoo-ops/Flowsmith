"""Provider subscription registration and renewal.

Supported:
- Google Drive/Sheets change notifications via Drive ``changes.watch``.
- Microsoft Graph drive subscriptions via ``/subscriptions``.
"""

from __future__ import annotations

import hmac
import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from urllib.parse import urlencode

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.credentials.service import CredentialError, resolve_credentials
from app.models import TriggerSubscription, User, WebhookTrigger
from app.security.crypto import decrypt_text, encrypt_text
from app.security.safe_http_client import get_safe_http_client

logger = logging.getLogger("trigger_subscriptions")

GOOGLE_PROVIDERS = {"google_drive", "google_sheets"}
PROVIDERS = {"google_drive", "google_sheets", "microsoft_graph"}


def _public_url() -> str:
    from app.config import get_settings

    return (get_settings().public_url or "").rstrip("/")


def _notification_url(path: str) -> str:
    base = _public_url()
    if not base:
        raise CredentialError("PUBLIC_URL is required for trigger subscriptions.", code="PUBLIC_URL_REQUIRED")
    return f"{base}/api/webhooks/{path}"


async def _google_token(creds: dict[str, Any]) -> str:
    from app.providers.google_drive import GoogleDriveProviderClient

    return await GoogleDriveProviderClient()._get_access_token(creds)


async def _graph_token(creds: dict[str, Any]) -> str:
    from app.providers.microsoft_graph import MicrosoftGraphProviderClient

    return await MicrosoftGraphProviderClient()._get_access_token(creds)


async def _create_google(creds: dict[str, Any], path: str) -> tuple[str, str, datetime]:
    token = await _google_token(creds)
    notification = _notification_url(path)
    channel_id = f"fs-{secrets.token_hex(12)}"
    channel_token = secrets.token_urlsafe(32)
    expires = datetime.now(UTC) + timedelta(days=6)
    async with get_safe_http_client() as http:
        start = await http.get(
            "https://www.googleapis.com/drive/v3/changes/startPageToken",
            headers={"Authorization": f"Bearer {token}"},
        )
        start.raise_for_status()
        page_token = start.json().get("startPageToken")
        response = await http.post(
            f"https://www.googleapis.com/drive/v3/changes/watch?{urlencode({'pageToken': page_token})}",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "id": channel_id,
                "type": "web_hook",
                "address": notification,
                "token": channel_token,
                "expiration": int(expires.timestamp() * 1000),
            },
        )
        response.raise_for_status()
        body = response.json()
    return str(body.get("id") or channel_id), channel_token, expires


async def _create_graph(creds: dict[str, Any], path: str, resource: str) -> tuple[str, str, datetime]:
    token = await _graph_token(creds)
    notification = _notification_url(path)
    client_state = secrets.token_urlsafe(32)
    expires = datetime.now(UTC) + timedelta(days=2)
    async with get_safe_http_client() as http:
        response = await http.post(
            "https://graph.microsoft.com/v1.0/subscriptions",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json={
                "changeType": "updated",
                "notificationUrl": notification,
                "resource": resource,
                "expirationDateTime": expires.isoformat().replace("+00:00", "Z"),
                "clientState": client_state,
            },
        )
        response.raise_for_status()
        body = response.json()
    return str(body["id"]), client_state, expires


async def _stop_google(creds: dict[str, Any], subscription: TriggerSubscription) -> None:
    token = await _google_token(creds)
    async with get_safe_http_client() as http:
        await http.post(
            "https://www.googleapis.com/drive/v3/channels/stop",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json={"id": subscription.external_id, "resourceId": subscription.resource},
        )


async def create_subscription(
    db: Session,
    user: User,
    *,
    workflow_id: str,
    provider: str,
    resource: str,
    credential_id: str,
    workspace_id: str | None = None,
) -> TriggerSubscription:
    if provider not in PROVIDERS:
        raise CredentialError("Unsupported subscription provider.", code="INVALID_PROVIDER")
    webhook = db.scalar(
        select(WebhookTrigger).where(
            WebhookTrigger.workflow_id == workflow_id,
            WebhookTrigger.status == "active",
        )
    )
    if webhook is None:
        raise CredentialError(
            "Workflow has no active webhook trigger to receive notifications.",
            code="WEBHOOK_REQUIRED",
        )
    creds = resolve_credentials(db, user.id, {credential_id_type(provider): credential_id})[
        credential_id_type(provider)
    ]
    if provider in GOOGLE_PROVIDERS:
        external_id, channel_token, expires = await _create_google(creds, webhook.path)
    else:
        external_id, channel_token, expires = await _create_graph(creds, webhook.path, resource)
    rec = TriggerSubscription(
        id=f"sub_{secrets.token_hex(8)}",
        user_id=user.id,
        workspace_id=workspace_id,
        workflow_id=workflow_id,
        webhook_path=webhook.path,
        provider=provider,
        resource=resource,
        credential_id=credential_id,
        external_id=external_id,
        channel_token_encrypted=encrypt_text(channel_token).decode("utf-8") if channel_token else None,
        expires_at=expires,
        status="active",
        last_renewed_at=datetime.now(UTC),
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return rec


def credential_id_type(provider: str) -> str:
    return "microsoft_graph" if provider == "microsoft_graph" else ("google_sheets" if provider == "google_sheets" else "google_drive")


async def renew_subscription(db: Session, subscription: TriggerSubscription) -> TriggerSubscription:
    creds = resolve_credentials(
        db, subscription.user_id, {credential_id_type(subscription.provider): subscription.credential_id}
    )[credential_id_type(subscription.provider)]
    if subscription.provider in GOOGLE_PROVIDERS:
        try:
            await _stop_google(creds, subscription)
        except Exception:
            pass
        external_id, channel_token, expires = await _create_google(creds, subscription.webhook_path)
        subscription.external_id = external_id
        subscription.channel_token_encrypted = encrypt_text(channel_token).decode("utf-8")
        subscription.expires_at = expires
    else:
        token = await _graph_token(creds)
        expires = datetime.now(UTC) + timedelta(days=2)
        async with get_safe_http_client() as http:
            response = await http.patch(
                f"https://graph.microsoft.com/v1.0/subscriptions/{subscription.external_id}",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json={"expirationDateTime": expires.isoformat().replace("+00:00", "Z")},
            )
            response.raise_for_status()
        subscription.expires_at = expires
    subscription.status = "active"
    subscription.last_renewed_at = datetime.now(UTC)
    db.commit()
    return subscription


async def renew_due_subscriptions(db: Session, window_minutes: int = 15) -> int:
    cutoff = datetime.now(UTC) + timedelta(minutes=window_minutes)
    rows = db.scalars(
        select(TriggerSubscription).where(
            TriggerSubscription.status == "active",
            TriggerSubscription.expires_at.is_not(None),
            TriggerSubscription.expires_at <= cutoff,
        )
    ).all()
    renewed = 0
    for row in rows:
        try:
            await renew_subscription(db, row)
            renewed += 1
        except Exception:
            logger.exception("subscription renewal failed for %s", row.id)
            row.status = "error"
            db.commit()
    return renewed


async def delete_subscription(db: Session, subscription: TriggerSubscription) -> None:
    try:
        creds = resolve_credentials(
            db, subscription.user_id, {credential_id_type(subscription.provider): subscription.credential_id}
        )[credential_id_type(subscription.provider)]
        if subscription.provider in GOOGLE_PROVIDERS:
            await _stop_google(creds, subscription)
        else:
            token = await _graph_token(creds)
            async with get_safe_http_client() as http:
                await http.delete(
                    f"https://graph.microsoft.com/v1.0/subscriptions/{subscription.external_id}",
                    headers={"Authorization": f"Bearer {token}"},
                )
    except Exception:
        logger.warning("remote subscription cleanup failed for %s", subscription.id)
    db.delete(subscription)
    db.commit()


def verify_google_channel(db: Session, path: str, channel_id: str, token: str) -> TriggerSubscription | None:
    row = db.scalar(
        select(TriggerSubscription).where(
            TriggerSubscription.webhook_path == path,
            TriggerSubscription.external_id == channel_id,
            TriggerSubscription.provider.in_(GOOGLE_PROVIDERS),
        )
    )
    if row is None or not row.channel_token_encrypted:
        return None
    try:
        expected = decrypt_text(row.channel_token_encrypted)
    except Exception:
        return None
    return row if hmac.compare_digest(expected, token or "") else None


def verify_graph_client_state(db: Session, path: str, client_state: str) -> TriggerSubscription | None:
    row = db.scalar(
        select(TriggerSubscription).where(
            TriggerSubscription.webhook_path == path,
            TriggerSubscription.provider == "microsoft_graph",
        )
    )
    if row is None or not row.channel_token_encrypted:
        return None
    try:
        expected = decrypt_text(row.channel_token_encrypted)
    except Exception:
        return None
    return row if hmac.compare_digest(expected, client_state or "") else None


def safe_subscription(row: TriggerSubscription) -> dict[str, Any]:
    return {
        "id": row.id,
        "workflow_id": row.workflow_id,
        "webhook_path": row.webhook_path,
        "provider": row.provider,
        "resource": row.resource,
        "status": row.status,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "last_renewed_at": row.last_renewed_at.isoformat() if row.last_renewed_at else None,
    }
