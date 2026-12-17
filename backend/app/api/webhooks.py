"""Public webhook endpoint (spec 9, 32): async 202 by default.

Flow (spec 32): validate path → validate method → validate payload size
→ create execution → queue → 202. Every hit gets a delivery record.
Spec 8.4: if the workflow already has a running execution the hit is
accepted but skipped. An optional Idempotency-Key header
makes retries return the original delivery instead of re-queuing.

Synchronous responses: ``POST /api/webhooks/{path}?respond=true`` waits
(up to ``wait_seconds``, default 30, max 120) for the execution to finish
and returns the output of the workflow's ``respond_to_webhook`` node with
its status code. Without that node, on
execution failure, or on timeout, the caller gets the normal 202 envelope
(with ``timed_out: true`` on timeout) and the execution id for polling.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.common import ok, page_params
from app.api.auth import get_current_user
from app.config import get_settings
from app.db import get_db, get_session
from app.metrics import ratelimit_rejected, webhook_deliveries
from app.models import TriggerSubscription, User, UserAPIKey, WebhookDelivery
from app.services.trigger_subscriptions import verify_google_channel, verify_graph_client_state
from app.security.ratelimit import get_webhook_limiter
from app.triggers.native_providers import (
    NativeProviderVerificationError,
    build_verification_context,
    get_native_provider,
    native_provider_delivery_key,
)
from app.triggers.native_handshake_triggers import (
    HandshakeTriggerResult,
    get_handshake_trigger,
    handle_handshake_trigger,
)
from app.triggers.native_secret_triggers import (
    SecretTriggerContext,
    SecretTriggerResult,
    SecretTriggerVerificationError,
    get_secret_trigger,
    handle_secret_trigger,
)
from app.triggers.native_secret_url_triggers import (
    SecretUrlTriggerContext,
    SecretUrlTriggerResult,
    SecretUrlVerificationError,
    get_secret_url_trigger,
    handle_secret_url_trigger,
)
from app.triggers.native_webhook_presets import (
    WebhookPresetContext,
    WebhookPresetResult,
    WebhookPresetVerificationError,
    get_webhook_preset,
    handle_webhook_preset,
)
from app.triggers.paths import PROVIDER_TRIGGER_TYPES
from app.triggers.registry import CHAT_TRIGGER_PREFIX, FORM_TRIGGER_PREFIX, get_webhook

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])

MAX_WEBHOOK_BODY = 5 * 1024 * 1024  # spec: 5 MB

_settings = get_settings()
# Shared Redis budget when REDIS_URL is configured (multi-replica safe);
# per-process sliding window otherwise (audit phase 13).

_limiter = get_webhook_limiter(
    capacity=_settings.webhook_rate_limit,
    window_s=_settings.webhook_rate_period_s,
)


def _payload(raw: bytes) -> Any:
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except ValueError:
        return raw.decode("utf-8", errors="replace")


_TERMINAL_EXECUTION_STATUSES = frozenset({"success", "failed", "timeout", "cancelled"})


async def _await_webhook_response(
    execution_id: str, workflow_data: dict, wait_seconds: float,
) -> tuple[int, Any] | None:
    """Wait for an execution and extract its ``respond_to_webhook`` output.

    Returns ``(status_code, body)`` on success, ``(500, error)`` when the
    execution itself failed, or ``None`` when there is no respond node or
    the wait expires (caller falls back to the 202 envelope).
    """
    respond_node_id: str | None = None
    for node in (workflow_data or {}).get("nodes", []) or []:
        if isinstance(node, dict) and node.get("type") == "respond_to_webhook":
            respond_node_id = str(node.get("id"))
            break
    if respond_node_id is None:
        return None

    from app.models import Execution

    deadline = time.monotonic() + wait_seconds
    while True:
        poll_db = get_session()
        try:
            rec = poll_db.get(Execution, execution_id)
            exec_status = rec.status if rec is not None else "failed"
            results = rec.results if rec is not None and isinstance(rec.results, dict) else {}
            error = rec.error if rec is not None else None
        finally:
            poll_db.close()
        if exec_status in _TERMINAL_EXECUTION_STATUSES:
            if exec_status != "success":
                message = "Execution failed."
                if isinstance(error, dict) and error.get("message"):
                    message = str(error["message"])[:500]
                return 500, {"ok": False, "error": message, "execution_id": execution_id}
            outputs = results.get("outputs", {}) if isinstance(results, dict) else {}
            node_out = (outputs.get(respond_node_id, {}) or {}).get("main", [])
            first = node_out[0] if isinstance(node_out, list) and node_out else {}
            code = first.get("status_code", 200) if isinstance(first, dict) else 200
            try:
                code = int(code)
            except (TypeError, ValueError):
                code = 200
            if not 100 <= code <= 599:
                code = 200
            body = first.get("body", first) if isinstance(first, dict) else first
            return code, body
        if time.monotonic() >= deadline:
            return None
        await asyncio.sleep(0.25)


def _webhook_auth_required_in_prod() -> bool:
    """Production fails closed when a webhook has no configured secret."""
    from app.config import get_settings

    try:
        return get_settings().app_env == "production"
    except Exception:
        return True


def _require_configured_secret(request: Request, params: dict) -> None:
    """Enforce the node's secret when one is configured (form/chat stay
    public only while no secret is set)."""
    import hmac

    secret = str(params.get("secret") or "").strip()
    if not secret:
        return
    provided = ""
    auth_header = request.headers.get("authorization", "")
    if auth_header.startswith("Bearer "):
        provided = auth_header[7:].strip()
    provided = (
        provided
        or request.headers.get("x-webhook-token", "")
        or request.query_params.get("token", "")
    )
    if not hmac.compare_digest(provided, secret):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Webhook authentication required: missing or invalid token.",
        )


def _matching_trigger_node(wh: Any) -> dict[str, Any] | None:
    for node in (wh.workflow_data or {}).get("nodes", []) or []:
        if not isinstance(node, dict):
            continue
        params = node.get("parameters") or {}
        if str(params.get("path") or "") == wh.path:
            return node
    return None


def _provider_delivery_key(
    node_type: str, request: Request, path: str, raw: bytes, params: dict
) -> str | None:
    """Return a stable idempotency key for a provider delivery.

    Prefer the provider's own delivery UUID.  If a provider does not send one,
    bind the exact replayed request to its signature/token and body.  Provider
    retries then resolve to the same local delivery instead of executing twice.
    """
    if node_type not in PROVIDER_TRIGGER_TYPES:
        return None
    import hashlib

    provider_value = ""
    for header in (
        "x-github-delivery",
        "x-shopify-webhook-id",
        "x-gitlab-event-uuid",
        "typeform-event-id",
        "typeform-event-uuid",
    ):
        value = request.headers.get(header, "").strip()
        if value:
            provider_value = f"{header}:{value}"
            break

    if not provider_value and node_type == "stripe_trigger":
        try:
            payload = json.loads(raw)
            if isinstance(payload, dict) and payload.get("id"):
                provider_value = f"stripe-event:{payload['id']}"
        except (TypeError, ValueError):
            pass

    # Native signed-webhook providers extract their own stable event id from
    # the raw delivery (Meta message id, Telegram update_id, HubSpot eventId,
    # Twilio SID, Box event id, Calendly URI, Airtable webhook id+timestamp).
    if not provider_value:
        provider_value = native_provider_delivery_key(
            node_type, request.headers, raw, params
        ) or ""

    if not provider_value:
        signature_header = str(params.get("signature_header") or "").strip().lower()
        material = request.headers.get(signature_header, "") if signature_header else ""
        if not material:
            for header in (
                "x-hub-signature-256",
                "x-hub-signature",
                "x-shopify-hmac-sha256",
                "typeform-signature",
                "x-gitlab-token",
            ):
                material = request.headers.get(header, "")
                if material:
                    break
        if not material:
            return None
        provider_value = "body-signature:" + hashlib.sha256(
            path.encode("utf-8") + b"\0" + raw + b"\0" + material.encode("utf-8")
        ).hexdigest()

    key = f"provider:{node_type}:{provider_value}"
    if len(key) > 128:
        key = f"provider:{node_type}:" + hashlib.sha256(key.encode("utf-8")).hexdigest()
    return key


def _handle_preset_delivery(
    wh: Any, request: Request, raw: bytes
) -> (
    WebhookPresetResult
    | SecretTriggerResult
    | SecretUrlTriggerResult
    | HandshakeTriggerResult
    | None
):
    """Verify a Phase 44/45/47/48 preset webhook before any payload parsing.

    Returns ``None`` for node types that are not preset-backed so the caller
    keeps the existing first-wave/generic behavior.  Any verification failure
    is converted to a 401 (fail closed); challenge results are returned so the
    caller can answer the handshake without queuing an execution.  Phase 45
    shared-secret presets share this path: they have no challenge, but their
    verifier and stable ``secret:`` delivery key are applied before queueing.
    Phase 47 handshake presets (Keap POST secret, Strava GET challenge,
    Clockify RS256 JWT) and Phase 48 secret-URL presets (path bearer secret)
    are handled through the same raw-byte context.
    """
    node = _matching_trigger_node(wh)
    if node is None:
        return None
    node_type = str(node.get("type") or "")
    preset = get_webhook_preset(node_type)
    secret_spec = get_secret_trigger(node_type) if preset is None else None
    secret_url_spec = (
        get_secret_url_trigger(node_type)
        if preset is None and secret_spec is None
        else None
    )
    handshake_spec = (
        get_handshake_trigger(node_type)
        if preset is None and secret_spec is None and secret_url_spec is None
        else None
    )
    if (
        preset is None
        and secret_spec is None
        and secret_url_spec is None
        and handshake_spec is None
    ):
        return None
    headers = {
        str(key).lower(): str(value) for key, value in request.headers.items()
    }
    query = {str(key): str(value) for key, value in request.query_params.items()}
    params = dict(node.get("parameters") or {})
    now = time.time()
    if secret_url_spec is not None:
        # URL secrecy is the only inbound authentication these providers
        # document.  Verify the exact path segment (or configured query/header
        # token) against the raw request before JSON parsing or idempotency.
        # The result carries a ``secret_url:`` delivery key so a legitimate
        # retry cannot become an unkeyed replay.
        context = SecretUrlTriggerContext(
            raw_body=raw,
            headers=headers,
            method=request.method,
            url=str(request.url),
            query=query,
            params=params,
            now=now,
        )
        try:
            return handle_secret_url_trigger(node_type, context)
        except SecretUrlVerificationError as exc:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc
        except Exception as exc:  # pragma: no cover - defensive fail-closed guard
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "Webhook verification failed.",
            ) from exc
    if secret_spec is not None:
        context = SecretTriggerContext(
            raw_body=raw,
            headers=headers,
            method=request.method,
            url=str(request.url),
            query=query,
            params=params,
            now=now,
        )
        try:
            return handle_secret_trigger(node_type, context)
        except SecretTriggerVerificationError as exc:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc
        except Exception as exc:  # pragma: no cover - defensive fail-closed guard
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "Webhook verification failed.",
            ) from exc
    context = WebhookPresetContext(
        raw_body=raw,
        headers=headers,
        method=request.method,
        url=str(request.url),
        query=query,
        params=params,
        now=now,
    )
    if handshake_spec is not None:
        try:
            return handle_handshake_trigger(node_type, context)
        except WebhookPresetVerificationError as exc:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc
        except Exception as exc:  # pragma: no cover - defensive fail-closed guard
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "Webhook verification failed.",
            ) from exc
    try:
        return handle_webhook_preset(node_type, context)
    except WebhookPresetVerificationError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc
    except Exception as exc:  # pragma: no cover - defensive fail-closed guard
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Webhook verification failed.",
        ) from exc


def _persist_handshake_secret(db: Session, wh: Any, secret: str) -> None:
    """Persist a POST-handshake secret into the trigger node parameters.

    Keap sends ``X-Hook-Secret`` only during the subscription handshake.  The
    receiver echoes it (so the provider marks the subscription verified) and
    stores it on the matching node so later deliveries can be gated.  Both the
    webhook snapshot and the owning workflow record are updated so the next
    ``sync_webhooks`` pass does not wipe the value.
    """
    node = _matching_trigger_node(wh)
    if node is None:
        return
    node_id = str(node.get("id") or "")

    def _set_secret(data: Any) -> dict[str, Any] | None:
        if not isinstance(data, dict):
            return None
        updated = dict(data)
        nodes: list[Any] = []
        for entry in updated.get("nodes", []) or []:
            if isinstance(entry, dict):
                entry = dict(entry)
                if str(entry.get("id") or "") == node_id:
                    params = dict(entry.get("parameters") or {})
                    params["secret"] = secret
                    entry["parameters"] = params
            nodes.append(entry)
        updated["nodes"] = nodes
        return updated

    snapshot = _set_secret(wh.workflow_data)
    if snapshot is not None:
        wh.workflow_data = snapshot

    from app.models import WorkflowRecord

    record = db.get(WorkflowRecord, wh.workflow_id)
    if record is not None:
        workflow_data = _set_secret(record.data)
        if workflow_data is not None:
            record.data = workflow_data
    db.commit()


def _verify_webhook_signature(wh: Any, request: Request, raw: bytes) -> None:
    """Enterprise webhook verification (Phase 13): HMAC, token checks, and replay protection."""
    import hashlib
    import hmac

    matching_node = _matching_trigger_node(wh)

    if not matching_node:
        if _webhook_auth_required_in_prod():
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "Webhook authentication required: workflow has no matching webhook node.",
            )
        return

    params = dict(matching_node.get("parameters") or {})
    from app.nodes.provider_triggers import provider_signature_defaults

    defaults = provider_signature_defaults(str(matching_node.get("type") or ""))
    for key, value in defaults.items():
        params.setdefault(key, value)
    # GitLab always authenticates with X-Gitlab-Token; an empty or null stored
    # value must not disable that requirement.
    if defaults.get("token_header") and not params.get("token_header"):
        params["token_header"] = defaults["token_header"]
    secret = str(params.get("secret") or params.get("secret_token") or params.get("auth_token") or "").strip()

    # Stripe returns the endpoint signing secret on creation, and generated
    # provider secrets are stored with the registration rather than in the
    # workflow document. Prefer that exact registered secret.
    if str(matching_node.get("type") or "") in {
        "github_trigger", "gitlab_trigger", "stripe_trigger", "shopify_trigger",
        "typeform_trigger", "hubspot_trigger",
    }:
        try:
            from app.models import ProviderWebhookRegistration
            from app.security.crypto import decrypt_text

            registration_db = get_session()
            try:
                registration = registration_db.scalar(
                    select(ProviderWebhookRegistration).where(
                        ProviderWebhookRegistration.workflow_id == wh.workflow_id,
                        ProviderWebhookRegistration.node_id == str(matching_node.get("id") or ""),
                    )
                )
                if registration is not None and registration.signing_secret:
                    secret = decrypt_text(registration.signing_secret)
            finally:
                registration_db.close()
        except Exception:
            pass
    native_spec = get_native_provider(str(matching_node.get("type") or ""))
    if native_spec is not None:
        native_params = dict(params)
        native_params["secret"] = secret
        context = build_verification_context(
            raw_body=raw,
            headers=dict(request.headers),
            method=request.method,
            url=str(request.url),
            query=dict(request.query_params),
            params=native_params,
        )
        try:
            native_spec.verifier(context)
        except NativeProviderVerificationError as exc:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED, str(exc)
            ) from exc
        return

    if not secret:
        if _webhook_auth_required_in_prod():
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "Webhook authentication required: configure a secret on the webhook node.",
            )
        return

    # 1. Bearer / Token auth check. GitLab authenticates with a plain shared
    # token in X-Gitlab-Token rather than an HMAC signature.
    token_header_name = str(params.get("token_header") or "").strip().lower()
    if token_header_name:
        token_value = request.headers.get(token_header_name, "")
        if not token_value or not hmac.compare_digest(token_value, secret):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid webhook token.")
        return

    auth_header = request.headers.get("authorization", "")
    token_header = request.headers.get("x-webhook-token", "")
    query_token = request.query_params.get("token", "")
    if auth_header.startswith("Bearer "):
        bearer_val = auth_header[7:].strip()
        if hmac.compare_digest(bearer_val, secret):
            return
    if token_header and hmac.compare_digest(token_header, secret):
        return
    if query_token and hmac.compare_digest(query_token, secret):
        return

    # 2. HMAC signature header check
    sig_header_name = params.get("signature_header") or ""
    candidate_headers = [sig_header_name] if sig_header_name else [
        "x-hub-signature-256",
        "x-hub-signature",
        "x-webhook-signature",
        "x-signature-sha256",
        "x-signature",
        "stripe-signature",
    ]

    provided_sig = None
    header_used = None
    for h in candidate_headers:
        if h and h in request.headers:
            provided_sig = request.headers[h].strip()
            header_used = h
            break

    if not provided_sig:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Webhook authentication required: missing signature or auth token.",
        )

    algo = str(params.get("signature_algorithm") or "sha256").lower()
    hash_fn = hashlib.sha1 if "sha1" in algo else hashlib.sha256

    if header_used == "x-slack-signature":
        timestamp = request.headers.get("x-slack-request-timestamp", "")
        try:
            ts_int = int(timestamp)
            if abs(time.time() - ts_int) > 300:
                raise HTTPException(
                    status.HTTP_401_UNAUTHORIZED,
                    "Slack webhook timestamp expired (replay protection).",
                )
        except ValueError:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "Invalid Slack webhook timestamp.",
            )
        expected = "v0=" + hmac.new(
            secret.encode("utf-8"),
            f"v0:{timestamp}:".encode("utf-8") + raw,
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(expected, provided_sig):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid Slack webhook signature.")
        return

    if header_used == "stripe-signature" and "v1=" in provided_sig:
        parts = dict(item.split("=", 1) for item in provided_sig.split(",") if "=" in item)
        timestamp = parts.get("t", "")
        v1_sig = parts.get("v1", "")
        try:
            ts_int = int(timestamp)
            if abs(time.time() - ts_int) > 300:
                raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Webhook timestamp expired (replay protection).")
        except ValueError:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid webhook timestamp in signature.")
        signed_payload = f"{timestamp}.".encode("utf-8") + raw
        expected_sig = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected_sig, v1_sig):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid webhook HMAC signature.")
        return

    raw_provided = provided_sig
    configured_prefix = str(params.get("signature_prefix") or "")
    if configured_prefix and raw_provided.startswith(configured_prefix):
        raw_provided = raw_provided[len(configured_prefix):]
    elif raw_provided.lower().startswith(("sha1=", "sha256=")):
        prefix, raw_provided = raw_provided.split("=", 1)
        if prefix.lower() in ("sha1", "sha256"):
            hash_fn = hashlib.sha1 if prefix.lower() == "sha1" else hashlib.sha256

    if str(params.get("signature_encoding") or "hex").lower() == "base64":
        import base64

        expected_sig = base64.b64encode(
            hmac.new(secret.encode("utf-8"), raw, hash_fn).digest()
        ).decode("ascii")
    else:
        expected_sig = hmac.new(secret.encode("utf-8"), raw, hash_fn).hexdigest()
    if not hmac.compare_digest(expected_sig, raw_provided):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid webhook HMAC signature.")


def _webhook_allows_queue(wh: Any, workflow_data: dict[str, Any] | None, queue_override: bool | None) -> bool:
    """Determine whether concurrent distinct deliveries should queue FIFO instead of skipping."""
    if queue_override is not None:
        return bool(queue_override)
    node = _matching_trigger_node(wh)
    if isinstance(node, dict):
        params = node.get("parameters") or {}
        if isinstance(params, dict):
            policy = str(params.get("overlap_policy") or "").strip().lower()
            if policy == "queue" or bool(params.get("queue_concurrent")):
                return True
            if policy == "skip":
                return False
    settings = (workflow_data or {}).get("settings") or {}
    if isinstance(settings, dict):
        wf_policy = str(settings.get("webhook_overlap_policy") or "").strip().lower()
        if wf_policy == "queue" or bool(settings.get("allow_concurrent_webhooks")):
            return True
    return False


def _end_user_id(request: Request, db: Session, workflow_id: str) -> int | None:
    """Optional caller identity for end-user credential templates.

    A user API key is hashed at rest. The key must belong to a user who can
    access the workflow; otherwise the webhook is rejected.
    """
    raw = (request.headers.get("X-Flowsmith-User-Key") or request.query_params.get("user_key") or "").strip()
    if not raw:
        return None
    digest = hashlib.sha256(raw.encode()).hexdigest()
    key = db.scalar(
        select(UserAPIKey).where(
            UserAPIKey.key_hash == digest,
            UserAPIKey.is_active.is_(True),
        )
    )
    if key is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid end-user key.")
    from app.api.access import permission_for_user_id
    from datetime import UTC, datetime

    if key.expires_at is not None:
        expires = key.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        if expires <= datetime.now(UTC):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "End-user key expired.")
    if permission_for_user_id(db, workflow_id, key.user_id) is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "End-user key cannot access this workflow.")
    return key.user_id


@router.post("/{path}", status_code=status.HTTP_202_ACCEPTED)
async def webhook_receive(
    path: str,
    request: Request,
    respond: bool = False,
    wait_seconds: float = 30.0,
    queue: bool | None = None,
) -> Any:
    wait_seconds = max(1.0, min(float(wait_seconds or 30.0), 120.0))
    db = get_session()
    request_db = db
    try:
        wh = await asyncio.to_thread(get_webhook, db, path)
        if wh is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown webhook path.")
        if request.method != wh.method:
            raise HTTPException(status.HTTP_405_METHOD_NOT_ALLOWED, f"Webhook expects {wh.method}.")
        # Snapshot the row before commit/close: SQLAlchemy expires ORM
        # attributes on commit, and the response wait below must not hold a
        # pooled request session for up to two minutes.
        workflow_id = wh.workflow_id
        owner_id = wh.user_id
        executor_id = _end_user_id(request, db, workflow_id) or owner_id
        workflow_data = wh.workflow_data
        allow_queue = _webhook_allows_queue(wh, workflow_data, queue)

        # Provider subscription verification. Google sends a channel id/token;
        # Microsoft sends a validationToken handshake and clientState payloads.
        channel_id = request.headers.get("x-goog-channel-id")
        if channel_id:
            subscription = verify_google_channel(
                db,
                path,
                channel_id,
                request.headers.get("x-goog-channel-token", ""),
            )
            if subscription is None:
                raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid channel token.")
            if request.headers.get("x-goog-resource-state", "").lower() == "sync":
                return Response(status_code=status.HTTP_200_OK)
        validation_token = request.query_params.get("validationToken")
        if validation_token:
            graph_subscription = db.scalar(
                select(TriggerSubscription).where(
                    TriggerSubscription.webhook_path == path,
                    TriggerSubscription.provider == "microsoft_graph",
                    TriggerSubscription.status == "active",
                )
            )
            if graph_subscription is None:
                raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unknown subscription.")
            return PlainTextResponse(validation_token, status_code=status.HTTP_200_OK)

        idempotency_key = request.headers.get("idempotency-key")
        allowed, retry_after = _limiter.allow(f"webhook:{path}")
        if not allowed:
            ratelimit_rejected.inc(("webhook",))
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "Webhook rate limit exceeded.",
                headers={"Retry-After": str(retry_after)},
            )

        length = request.headers.get("content-length")
        if length:
            try:
                declared_length = int(length)
            except ValueError:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid Content-Length header.")
            if declared_length > MAX_WEBHOOK_BODY:
                raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Body exceeds 5 MB limit.")
        raw = await request.body()
        if len(raw) > MAX_WEBHOOK_BODY:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Body exceeds 5 MB limit.")

        graph_subscription = db.scalar(
            select(TriggerSubscription).where(
                TriggerSubscription.webhook_path == path,
                TriggerSubscription.provider == "microsoft_graph",
                TriggerSubscription.status == "active",
            )
        )
        if graph_subscription is not None:
            try:
                graph_body = json.loads(raw or b"{}")
            except (ValueError, TypeError):
                graph_body = {}
            states = [
                item.get("clientState")
                for item in (graph_body.get("value") or [])
                if isinstance(item, dict)
            ]
            if not any(verify_graph_client_state(db, path, state or "") for state in states):
                raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid client state.")

        # Phase 44/45/48: preset webhooks carry their own verifier and optional
        # handshake.  Run them against the raw bytes before JSON parsing or
        # queueing; challenges are answered without starting an execution.
        # Secret-URL presets verify a path/query/header bearer secret and
        # return their own delivery key.
        # Phase 13: everything else keeps the enterprise signature
        # verification path.  Verification always happens BEFORE consulting
        # the idempotency key so an unauthenticated caller cannot probe
        # delivery/execution existence by guessing keys.
        preset_result = await asyncio.to_thread(_handle_preset_delivery, wh, request, raw)
        if preset_result is None:
            await asyncio.to_thread(_verify_webhook_signature, wh, request, raw)
        else:
            challenge = preset_result.challenge
            if challenge is not None:
                if challenge.store_secret:
                    await asyncio.to_thread(
                        _persist_handshake_secret,
                        db,
                        wh,
                        challenge.store_secret,
                    )
                return Response(
                    content=challenge.body,
                    status_code=challenge.status_code,
                    headers=dict(challenge.headers),
                    media_type=challenge.content_type,
                )
            if not idempotency_key:
                # The preset owns delivery idempotency (provider event id or
                # a raw-body hash fallback); never generate an unkeyed replay.
                idempotency_key = preset_result.delivery_key

        if not idempotency_key:
            provider_node = _matching_trigger_node(wh)
            if provider_node is not None:
                idempotency_key = _provider_delivery_key(
                    str(provider_node.get("type") or ""),
                    request,
                    path,
                    raw,
                    dict(provider_node.get("parameters") or {}),
                )

        if idempotency_key:
            replay = await asyncio.to_thread(
                lambda: request_db.scalars(
                    select(WebhookDelivery).where(
                        WebhookDelivery.path == path,
                        WebhookDelivery.idempotency_key == idempotency_key,
                    )
                ).first()
            )
            if replay is not None:
                # Spec 32: duplicate delivery with the same key returns the
                # original result; no second execution is created.
                return ok({
                    "delivery_id": replay.id,
                    "execution_id": replay.execution_id,
                    "skipped": replay.status == "skipped",
                    "replayed": True,
                })

        delivery_id = f"dlv_{uuid.uuid4().hex[:12]}"
        trigger_items = [{
            "body": _payload(raw),
            "headers": dict(request.headers),
            "query": dict(request.query_params),
            "params": {},
        }]

        from app.api.executions import has_running_execution, start_execution, workflow_workspace

        if not allow_queue and await asyncio.to_thread(has_running_execution, db, workflow_id):
            webhook_deliveries.inc(("skipped",))
            db.add(WebhookDelivery(
                id=delivery_id,
                workflow_id=workflow_id,
                user_id=owner_id,
                path=path,
                status="skipped",
                response_code=status.HTTP_202_ACCEPTED,
                execution_id=None,
                idempotency_key=idempotency_key,
            ))
            await asyncio.to_thread(db.commit)
            return ok({
                "delivery_id": delivery_id,
                "execution_id": None,
                "skipped": True,
            })

        try:
            ws_id = await asyncio.to_thread(workflow_workspace, db, wh.workflow_id)
            execution_id = await asyncio.to_thread(
                start_execution,
                db,
                workflow_id=workflow_id,
                user_id=executor_id,
                version=wh.workflow_version,
                workflow_data=workflow_data,
                trigger="webhook",
                trigger_items=trigger_items,
                workspace_id=ws_id,
            )
        except Exception as exc:
            # Credential validation before queue — fail fast with clear 422
            from app.engine.errors import WorkflowValidationError
            if isinstance(exc, WorkflowValidationError):
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=exc.to_dict())
            raise
        webhook_deliveries.inc(("queued",))
        db.add(WebhookDelivery(
            id=delivery_id,
            workflow_id=workflow_id,
            user_id=owner_id,
            path=path,
            status="queued",
            response_code=status.HTTP_202_ACCEPTED,
            execution_id=execution_id,
            idempotency_key=idempotency_key,
        ))
        await asyncio.to_thread(db.commit)
        if respond:
            # Release the request-scoped DB connection before waiting for
            # the execution. The waiter uses short-lived sessions, so a slow
            # workflow cannot exhaust the pool with idle request sessions.
            db.close()
            db = None
            answered = await _await_webhook_response(execution_id, workflow_data, wait_seconds)
            if answered is not None:
                code, body = answered
                if body is None:
                    body = {}
                if not isinstance(body, (dict, list, str, int, float, bool)):
                    body = {"data": body}
                return JSONResponse(status_code=code, content=body)
            return ok({
                "delivery_id": delivery_id,
                "execution_id": execution_id,
                "skipped": False,
                "timed_out": True,
            })
        return ok({
            "delivery_id": delivery_id,
            "execution_id": execution_id,
            "skipped": False,
        })
    finally:
        if db is not None:
            db.close()


@router.get("/deliveries")
def list_deliveries(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    workflow_id: str | None = None,
    node_id: str | None = None,
    page: int = 1,
    pageSize: int = 50,
) -> dict:
    """Authenticated endpoint to list this user's webhook deliveries with pagination."""
    page, size = page_params(page=page, pageSize=pageSize)
    # Tenant isolation: only the caller's own deliveries are ever visible.
    stmt = select(WebhookDelivery).where(WebhookDelivery.user_id == user.id)
    count_stmt = select(func.count()).select_from(WebhookDelivery).where(
        WebhookDelivery.user_id == user.id
    )
    if workflow_id:
        stmt = stmt.where(WebhookDelivery.workflow_id == workflow_id)
        count_stmt = count_stmt.where(WebhookDelivery.workflow_id == workflow_id)
    total = db.scalar(count_stmt) or 0
    deliveries = db.scalars(
        stmt.order_by(WebhookDelivery.received_at.desc(), WebhookDelivery.id.desc())
        .offset((page - 1) * size)
        .limit(size)
    ).all()
    return ok(
        [
            {
                "id": d.id,
                "workflow_id": d.workflow_id,
                "path": d.path,
                "status": d.status,
                "response_code": d.response_code,
                "execution_id": d.execution_id,
                "received_at": d.received_at,
            }
            for d in deliveries
        ],
        {"page": page, "pageSize": size, "total": total},
    )


# ----------------------------------------------------------------------
# Public forms (Batch D): definition + submission on the `form/` namespace.
# ----------------------------------------------------------------------

_EMAIL_RE = None  # compiled lazily to keep import cheap


def _form_node_params(workflow_data: dict) -> dict | None:
    """Params of the first form_trigger node in a workflow snapshot."""
    for node in (workflow_data or {}).get("nodes", []):
        if isinstance(node, dict) and node.get("type") == "form_trigger":
            params = node.get("parameters") or {}
            if isinstance(params, dict):
                return params
    return None


def _validate_form_fields(params: dict, body: Any) -> dict:
    """Coerce + check a submission against the form definition.

    Returns the validated field dict. Raises 422 with a readable detail.
    Unknown keys are dropped; headers are never persisted.
    """
    import re

    global _EMAIL_RE
    if _EMAIL_RE is None:
        _EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

    fields = params.get("fields") or []
    if not isinstance(body, dict):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Form submission must be a JSON object.")
    out: dict[str, Any] = {}
    for spec in fields:
        if not isinstance(spec, dict):
            continue
        name = str(spec.get("name") or "")
        ftype = str(spec.get("type") or "text")
        required = bool(spec.get("required"))
        raw = body.get(name)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            if required:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Field '{name}' is required.")
            continue
        try:
            if ftype == "number":
                out[name] = float(raw) if "." in str(raw) else int(raw)
            elif ftype == "boolean":
                if isinstance(raw, bool):
                    out[name] = raw
                elif str(raw).lower() in ("true", "1", "yes", "on"):
                    out[name] = True
                elif str(raw).lower() in ("false", "0", "no", "off"):
                    out[name] = False
                else:
                    raise ValueError(f"not a boolean: {raw!r}")
            else:
                out[name] = str(raw)
                if ftype == "email" and not _EMAIL_RE.match(out[name]):
                    raise ValueError(f"not an email: {raw!r}")
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Field '{name}' is invalid.")
    return out


@router.get("/form/{slug}", status_code=status.HTTP_200_OK)
def form_definition(slug: str) -> dict:
    """Public form definition (title + fields) for rendering."""
    db = get_session()
    try:
        wh = get_webhook(db, f"{FORM_TRIGGER_PREFIX}{slug}")
        if wh is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown form.")
        params = _form_node_params(wh.workflow_data) or {}
        if params.get("public_enabled") is False:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown form.")
        return ok({
            "path": wh.path,
            "title": params.get("title", "Form"),
            "fields": params.get("fields", []),
        })
    finally:
        db.close()


@router.post("/form/{slug}", status_code=status.HTTP_202_ACCEPTED)
async def form_submit(slug: str, request: Request) -> dict:
    """Public form submission: validate fields, queue an execution, 202."""
    db = get_session()
    try:
        path = f"{FORM_TRIGGER_PREFIX}{slug}"
        wh = await asyncio.to_thread(get_webhook, db, path)
        if wh is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown form.")
        params = _form_node_params(wh.workflow_data) or {}
        if params.get("public_enabled") is False:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown form.")
        _require_configured_secret(request, params)

        allowed, retry_after = _limiter.allow(f"webhook:{path}")
        if not allowed:
            ratelimit_rejected.inc(("webhook",))
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "Form rate limit exceeded.",
                headers={"Retry-After": str(retry_after)},
            )

        length = request.headers.get("content-length")
        if length:
            try:
                declared_length = int(length)
            except ValueError:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid Content-Length header.")
            if declared_length > MAX_WEBHOOK_BODY:
                raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Body exceeds 5 MB limit.")
        raw = await request.body()
        if len(raw) > MAX_WEBHOOK_BODY:
            raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Body exceeds 5 MB limit.")
        form = _validate_form_fields(params, _payload(raw))
        trigger_items = [{"form": form, "query": dict(request.query_params)}]

        from app.api.executions import has_running_execution, start_execution, workflow_workspace

        delivery_id = f"dlv_{uuid.uuid4().hex[:12]}"
        if await asyncio.to_thread(has_running_execution, db, wh.workflow_id):
            webhook_deliveries.inc(("skipped",))
            db.add(WebhookDelivery(
                id=delivery_id,
                workflow_id=wh.workflow_id,
                user_id=wh.user_id,
                path=path,
                status="skipped",
                response_code=status.HTTP_202_ACCEPTED,
                execution_id=None,
            ))
            await asyncio.to_thread(db.commit)
            return ok({"delivery_id": delivery_id, "execution_id": None, "skipped": True})

        try:
            ws_id = await asyncio.to_thread(workflow_workspace, db, wh.workflow_id)
            execution_id = await asyncio.to_thread(
                start_execution,
                db,
                workflow_id=wh.workflow_id,
                user_id=wh.user_id,
                version=wh.workflow_version,
                workflow_data=wh.workflow_data,
                trigger="webhook",
                trigger_items=trigger_items,
                workspace_id=ws_id,
            )
        except Exception as exc:
            from app.engine.errors import WorkflowValidationError
            if isinstance(exc, WorkflowValidationError):
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=exc.to_dict())
            raise
        webhook_deliveries.inc(("queued",))
        db.add(WebhookDelivery(
            id=delivery_id,
            workflow_id=wh.workflow_id,
            user_id=wh.user_id,
            path=path,
            status="queued",
            response_code=status.HTTP_202_ACCEPTED,
            execution_id=execution_id,
        ))
        await asyncio.to_thread(db.commit)
        return ok({"delivery_id": delivery_id, "execution_id": execution_id, "skipped": False})
    finally:
        db.close()


# ----------------------------------------------------------------------
# Public chat (Batch D): definition + synchronous message round-trip on
# the `chat/` namespace. The server is stateless: the client owns the
# history; each message runs its own execution and the route waits for
# it (bounded) to answer with the workflow's reply.
# ----------------------------------------------------------------------

MAX_CHAT_MESSAGE = 10_000
CHAT_WAIT_SECONDS = 90.0
_REPLY_KEYS = ("reply", "response", "text", "output")


def _chat_node_params(workflow_data: dict) -> dict | None:
    for node in (workflow_data or {}).get("nodes", []):
        if isinstance(node, dict) and node.get("type") == "chat_trigger":
            params = node.get("parameters") or {}
            if isinstance(params, dict):
                return params
    return None


def _extract_reply(workflow_data: dict, results: dict | None) -> str:
    """First reply-ish string scanning outputs in reverse node order."""
    outputs = ((results or {}).get("outputs") or {})
    if not isinstance(outputs, dict):
        return ""
    node_ids = [n.get("id") for n in (workflow_data or {}).get("nodes", []) if isinstance(n, dict)]
    for nid in reversed(node_ids):
        by_handle = outputs.get(nid)
        if not isinstance(by_handle, dict):
            continue
        for handle_items in by_handle.values():
            if not isinstance(handle_items, list):
                continue
            for item in reversed(handle_items):
                if not isinstance(item, dict):
                    continue
                for key in _REPLY_KEYS:
                    value = item.get(key)
                    if isinstance(value, str) and value.strip():
                        return value
    return ""


@router.get("/chat/{slug}", status_code=status.HTTP_200_OK)
def chat_definition(slug: str) -> dict:
    """Public chat info (title + greeting) for rendering."""
    db = get_session()
    try:
        wh = get_webhook(db, f"{CHAT_TRIGGER_PREFIX}{slug}")
        if wh is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown chat.")
        params = _chat_node_params(wh.workflow_data) or {}
        if params.get("public_enabled") is False:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown chat.")
        return ok({
            "path": wh.path,
            "title": params.get("title", "Chat"),
            "greeting": params.get("greeting", "How can I help?"),
        })
    finally:
        db.close()


@router.post("/chat/{slug}", status_code=status.HTTP_200_OK)
async def chat_message(slug: str, request: Request) -> dict:
    """Public chat round-trip: run the workflow, wait, answer the reply."""
    import asyncio
    import time
    import uuid as _uuid

    db = get_session()
    try:
        path = f"{CHAT_TRIGGER_PREFIX}{slug}"
        wh = await asyncio.to_thread(get_webhook, db, path)
        if wh is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown chat.")
        workflow_id = wh.workflow_id
        owner_id = wh.user_id
        workflow_data = wh.workflow_data
        params = _chat_node_params(workflow_data) or {}
        if params.get("public_enabled") is False:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown chat.")
        _require_configured_secret(request, params)

        allowed, retry_after = _limiter.allow(f"webhook:{path}")
        if not allowed:
            ratelimit_rejected.inc(("webhook",))
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "Chat rate limit exceeded.",
                headers={"Retry-After": str(retry_after)},
            )

        raw = await request.body()
        if len(raw) > MAX_WEBHOOK_BODY:
            raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Body exceeds 5 MB limit.")
        try:
            body = _payload(raw)
        except Exception:
            body = {}
        if not isinstance(body, dict):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Chat message must be a JSON object.")
        message = str(body.get("message") or "").strip()
        if not message:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Field 'message' is required.")
        if len(message) > MAX_CHAT_MESSAGE:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Message exceeds 10000 characters.")
        session_id = str(body.get("session_id") or f"ses_{_uuid.uuid4().hex[:12]}")
        history = body.get("history") or []
        if not isinstance(history, list):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Field 'history' must be a list.")
        history = history[-50:]

        from app.api.executions import start_execution, workflow_workspace
        from app.execution_runtime import _mark_deliveries
        from app.models import Execution as _Execution
        trigger_items = [{"message": message, "session_id": session_id, "history": history}]
        try:
            ws_id = await asyncio.to_thread(workflow_workspace, db, workflow_id)
            execution_id = await asyncio.to_thread(
                start_execution,
                db,
                workflow_id=workflow_id,
                user_id=owner_id,
                version=wh.workflow_version,
                workflow_data=workflow_data,
                trigger="chat",
                trigger_items=trigger_items,
                workspace_id=ws_id,
            )
        except Exception as exc:
            from app.engine.errors import WorkflowValidationError
            if isinstance(exc, WorkflowValidationError):
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=exc.to_dict())
            raise
        delivery_id = f"dlv_{_uuid.uuid4().hex[:12]}"
        webhook_deliveries.inc(("queued",))
        db.add(WebhookDelivery(
            id=delivery_id,
            workflow_id=workflow_id,
            user_id=owner_id,
            path=path,
            status="queued",
            response_code=status.HTTP_200_OK,
            execution_id=execution_id,
        ))
        await asyncio.to_thread(db.commit)

        # Public chat waits for up to CHAT_WAIT_SECONDS. Do not keep the
        # request-scoped session (and its pool connection) for that whole
        # time: a handful of slow chats would otherwise starve the API.
        db.close()
        db = None

        deadline = time.monotonic() + CHAT_WAIT_SECONDS
        final_status: str | None = None
        final_error: dict | None = None
        final_results: dict | None = None
        while time.monotonic() < deadline:

            def _poll_execution() -> tuple[str, dict | None, dict | None] | None:
                poll_db = get_session()
                try:
                    rec = poll_db.get(_Execution, execution_id)
                    if rec is not None and rec.status not in ("queued", "running", "cancelling"):
                        return rec.status, rec.error, rec.results
                    return None
                finally:
                    poll_db.close()

            polled = await asyncio.to_thread(_poll_execution)
            if polled is not None:
                final_status, final_error, final_results = polled
                break
            await asyncio.sleep(0.25)
        if final_status is None:
            return ok({
                "reply": "", "session_id": session_id, "execution_id": execution_id,
                "status": "timeout", "timeout": True,
            })
        mark_db = get_session()
        try:
            await asyncio.to_thread(_mark_deliveries, mark_db, execution_id, final_status)
        finally:
            mark_db.close()
        if final_status != "success":
            err = final_error or {}
            return ok({
                "reply": "", "session_id": session_id, "execution_id": execution_id,
                "status": final_status, "error": err,
            })
        reply = _extract_reply(workflow_data, final_results)
        return ok({
            "reply": reply, "session_id": session_id,
            "execution_id": execution_id, "status": "success",
        })
    finally:
        if db is not None:
            db.close()


# ----------------------------------------------------------------------
# Provider GET challenge handshakes (Phase 41 W19).
#
# Meta (Facebook / WhatsApp) verifies a callback URL by sending
# GET ?hub.mode=subscribe&hub.verify_token=...&hub.challenge=... before any
# event is delivered.  The challenge is answered only for a registered
# native trigger whose configured verify token matches; everything else is
# rejected, including providers that do not use a challenge handshake.
# This route is declared last so the specific GET routes above win.
# ----------------------------------------------------------------------


@router.get("/{path}", status_code=status.HTTP_200_OK)
async def webhook_challenge(path: str, request: Request) -> Any:
    db = get_session()
    try:
        wh = await asyncio.to_thread(get_webhook, db, path)
        if wh is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown webhook path.")
        node = _matching_trigger_node(wh)
        if node is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown webhook path.")
        spec = get_native_provider(str(node.get("type") or ""))
        if spec is not None and spec.challenge is not None:
            try:
                challenge = spec.challenge(
                    dict(request.query_params),
                    dict(node.get("parameters") or {}),
                )
            except NativeProviderVerificationError as exc:
                raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
            return PlainTextResponse(challenge, media_type="text/plain")

        # Handshake presets expose a richer challenge contract than the
        # first-wave native provider adapter (Strava GET hub.challenge).
        handshake = get_handshake_trigger(str(node.get("type") or ""))
        if handshake is None or handshake.get_challenge is None:
            raise HTTPException(
                status.HTTP_405_METHOD_NOT_ALLOWED,
                f"Webhook expects {wh.method}.",
            )
        try:
            challenge = handshake.get_challenge(
                dict(request.query_params),
                dict(node.get("parameters") or {}),
            )
        except WebhookPresetVerificationError as exc:
            raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
        return PlainTextResponse(challenge, media_type="text/plain")
    finally:
        db.close()

