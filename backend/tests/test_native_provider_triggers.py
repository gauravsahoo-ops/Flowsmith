"""Native signed-webhook provider triggers (Phase 41, workstream 19).

These tests exercise the real public receiver: workflow activation registers a
webhook row, the request is authenticated with the provider scheme, then the
normal delivery/execution pipeline runs.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import pytest

from app.nodes.native_provider_triggers import NativeProviderTriggerParams
from app.nodes.registry import NODE_REGISTRY
from app.nodes.webhook import WebhookTriggerNode
from app.triggers.native_providers import (
    IMPLEMENTED_PROVIDERS,
    NATIVE_PROVIDER_NODE_TYPES,
    UNSUPPORTED_NATIVE_PROVIDER_KEYS,
    native_provider_delivery_key,
)
from app.triggers.paths import PROVIDER_TRIGGER_TYPES
from app.triggers.registry import TRIGGER_NODE_TYPES, WEBHOOK_TRIGGER_TYPES
from tests.test_api.conftest import auth_headers, register

_EXPECTED_TYPES = frozenset({
    "facebook_trigger",
    "facebook_lead_ads_trigger",
    "whats_app_trigger",
    "telegram_trigger",
    "hubspot_trigger",
    "calendly_trigger",
    "twilio_trigger",
    "box_trigger",
    "airtable_trigger",
})


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _setup(client):
    return auth_headers(register(client)["token"])


def _path(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def _activate(client, headers, node_type: str, params: dict) -> str:
    workflow_id = f"wf_{uuid.uuid4().hex[:12]}"
    workflow = {
        "id": workflow_id,
        "name": f"Native {node_type}",
        "nodes": [
            {"id": "trigger", "type": node_type, "parameters": params},
            {
                "id": "echo",
                "type": "set_data",
                "parameters": {"fields": {"seen": "{{ $json.body }}"}},
            },
        ],
        "connections": [{"source": "trigger", "target": "echo"}],
        "settings": {},
    }
    resp = client.post("/api/workflows", json=workflow, headers=headers)
    assert resp.status_code == 201, resp.text
    resp = client.patch(
        f"/api/workflows/{workflow_id}/active",
        json={"active": True},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return workflow_id


def _poll(client, execution_id: str, headers, timeout_s: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        resp = client.get(f"/api/executions/{execution_id}", headers=headers)
        data = resp.json()["data"]
        if data["status"] not in ("running", "queued", "cancelling"):
            return data
        time.sleep(0.05)
    raise AssertionError(f"execution {execution_id} did not finish in time")


def _post_json(client, path: str, raw: bytes, extra_headers: dict | None = None):
    headers = {"content-type": "application/json"}
    headers.update(extra_headers or {})
    return client.post(f"/api/webhooks/{path}", content=raw, headers=headers)


def _meta_headers(secret: str, raw: bytes) -> dict[str, str]:
    signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return {"X-Hub-Signature-256": f"sha256={signature}"}


def _hubspot_headers(
    secret: str,
    raw: bytes,
    url: str,
    *,
    timestamp_ms: int | None = None,
    method: str = "POST",
) -> dict[str, str]:
    timestamp = str(
        timestamp_ms if timestamp_ms is not None else int(time.time() * 1000)
    )
    material = (
        method.upper().encode("utf-8")
        + url.encode("utf-8")
        + raw
        + timestamp.encode("utf-8")
    )
    signature = base64.b64encode(
        hmac.new(secret.encode(), material, hashlib.sha256).digest()
    ).decode()
    return {
        "X-HubSpot-Signature-v3": signature,
        "X-HubSpot-Request-Timestamp": timestamp,
    }


def _calendly_headers(
    secret: str, raw: bytes, *, timestamp_s: int | None = None
) -> dict[str, str]:
    timestamp = str(
        timestamp_s if timestamp_s is not None else int(time.time())
    )
    signature = hmac.new(
        secret.encode(), timestamp.encode() + b"." + raw, hashlib.sha256
    ).hexdigest()
    return {"Calendly-Webhook-Signature": f"t={timestamp},v1={signature}"}


def _twilio_signature(token: str, url: str, form: dict[str, str]) -> str:
    material = url
    for key in sorted(form):
        for value in sorted([form[key]]):
            material += key + value
    return base64.b64encode(
        hmac.new(token.encode(), material.encode("utf-8"), hashlib.sha1).digest()
    ).decode()


def _box_headers(secret: str, raw: bytes, timestamp: str) -> dict[str, str]:
    signature = base64.b64encode(
        hmac.new(secret.encode(), raw + timestamp.encode(), hashlib.sha256).digest()
    ).decode()
    return {
        "BOX-SIGNATURE-PRIMARY": signature,
        "BOX-DELIVERY-TIMESTAMP": timestamp,
    }


def _airtable_headers(secret_b64: str, raw: bytes) -> dict[str, str]:
    key = base64.b64decode(secret_b64)
    mac = "hmac-sha256=" + hmac.new(key, raw, hashlib.sha256).hexdigest()
    return {"X-Airtable-Content-MAC": mac}


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


def test_native_provider_nodes_registered_in_trigger_runtime():
    assert set(IMPLEMENTED_PROVIDERS) == _EXPECTED_TYPES
    assert NATIVE_PROVIDER_NODE_TYPES == _EXPECTED_TYPES
    assert _EXPECTED_TYPES <= WEBHOOK_TRIGGER_TYPES
    assert _EXPECTED_TYPES <= TRIGGER_NODE_TYPES
    assert _EXPECTED_TYPES <= PROVIDER_TRIGGER_TYPES

    for node_type, spec in IMPLEMENTED_PROVIDERS.items():
        assert spec.signature_scheme
        assert spec.display_name
        assert spec.description
        assert spec.event_id is not None
        node_class = NODE_REGISTRY.get(node_type)
        assert node_class is not None, node_type
        assert issubclass(node_class, WebhookTriggerNode)
        assert node_class.node_type == node_type
        assert node_class.parameters_schema is NativeProviderTriggerParams
        assert node_class.display_name == spec.display_name
        # Node classes are real registrations, not catalog-only aliases.
        assert node_class.__module__ == "app.nodes.native_provider_triggers"


def test_unsupported_native_provider_keys_have_specific_reasons():
    assert not (_EXPECTED_TYPES & set(UNSUPPORTED_NATIVE_PROVIDER_KEYS))
    for key, reason in UNSUPPORTED_NATIVE_PROVIDER_KEYS.items():
        assert key.endswith("_trigger")
        assert len(reason) >= 40
        assert key not in IMPLEMENTED_PROVIDERS


# ---------------------------------------------------------------------------
# Meta: Facebook / Lead Ads / WhatsApp
# ---------------------------------------------------------------------------


def test_facebook_signed_delivery_executes_and_replays(client):
    headers = _setup(client)
    path = _path("fb")
    secret = "meta-app-secret"
    _activate(
        client,
        headers,
        "facebook_trigger",
        {"path": path, "secret": secret, "verify_token": "verify-me"},
    )
    payload = {
        "object": "page",
        "entry": [{
            "id": "page-1",
            "time": 1700000000,
            "messaging": [{
                "sender": {"id": "user-1"},
                "message": {"mid": "m_abc123", "text": "hello"},
            }],
        }],
    }
    raw = json.dumps(payload, separators=(",", ":")).encode()
    auth = _meta_headers(secret, raw)

    first = _post_json(client, path, raw, auth)
    assert first.status_code == 202, first.text
    data = first.json()["data"]
    assert data["skipped"] is False
    execution = _poll(client, data["execution_id"], headers)
    assert execution["status"] == "success"
    assert execution["trigger"] == "webhook"
    output = execution["results"]["outputs"]["trigger"]["main"][0]
    assert output["body"]["entry"][0]["messaging"][0]["message"]["mid"] == "m_abc123"

    replay = _post_json(client, path, raw, auth)
    assert replay.status_code == 202, replay.text
    replay_data = replay.json()["data"]
    assert replay_data["replayed"] is True
    assert replay_data["delivery_id"] == data["delivery_id"]
    assert replay_data["execution_id"] == data["execution_id"]


def test_facebook_rejects_invalid_and_missing_signature(client):
    headers = _setup(client)
    path = _path("fb-bad")
    secret = "meta-app-secret"
    _activate(client, headers, "facebook_trigger", {"path": path, "secret": secret})
    raw = json.dumps({"object": "page", "entry": []}).encode()

    bad = _post_json(client, path, raw, _meta_headers("wrong-secret", raw))
    assert bad.status_code == 401

    missing = _post_json(client, path, raw)
    assert missing.status_code == 401


def test_native_provider_without_configured_secret_fails_closed(client):
    """There is no development bypass for a node that claims native signing."""
    headers = _setup(client)
    path = _path("tg-nosecret")
    _activate(client, headers, "telegram_trigger", {"path": path})
    raw = json.dumps({"update_id": 1}).encode()

    resp = _post_json(
        client, path, raw, {"X-Telegram-Bot-Api-Secret-Token": "anything"}
    )
    assert resp.status_code == 401
    assert "not configured" in resp.text



@pytest.mark.parametrize(
    "node_type",
    ["facebook_trigger", "facebook_lead_ads_trigger", "whats_app_trigger"],
)
def test_meta_challenge_requires_matching_verify_token(client, node_type):
    headers = _setup(client)
    path = _path("meta-challenge")
    _activate(
        client,
        headers,
        node_type,
        {"path": path, "secret": "meta-app-secret", "verify_token": "verify-me"},
    )
    url = f"/api/webhooks/{path}"

    ok = client.get(
        url,
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "verify-me",
            "hub.challenge": "1158201444",
        },
    )
    assert ok.status_code == 200, ok.text
    assert ok.text == "1158201444"
    assert ok.headers["content-type"].startswith("text/plain")

    wrong = client.get(
        url,
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong",
            "hub.challenge": "1158201444",
        },
    )
    assert wrong.status_code == 403

    missing = client.get(
        url,
        params={"hub.mode": "subscribe", "hub.challenge": "1158201444"},
    )
    assert missing.status_code == 403


def test_whatsapp_signed_delivery_and_event_id_replay(client):
    headers = _setup(client)
    path = _path("wa")
    secret = "meta-app-secret"
    _activate(
        client,
        headers,
        "whats_app_trigger",
        {"path": path, "secret": secret, "verify_token": "verify-me"},
    )
    payload = {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": "waba-1",
            "changes": [{
                "field": "messages",
                "value": {
                    "messages": [{"id": "wamid.123", "from": "15550001", "text": {"body": "hi"}}]
                },
            }],
        }],
    }
    raw = json.dumps(payload, separators=(",", ":")).encode()
    auth = _meta_headers(secret, raw)

    first = _post_json(client, path, raw, auth)
    assert first.status_code == 202, first.text
    replay = _post_json(client, path, raw, auth)
    assert replay.status_code == 202
    assert replay.json()["data"]["replayed"] is True

    bad = _post_json(client, path, raw, _meta_headers("wrong", raw))
    assert bad.status_code == 401


# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------


def test_telegram_secret_token_and_update_id_idempotency(client):
    headers = _setup(client)
    path = _path("tg")
    secret = "telegram-secret-token"
    _activate(client, headers, "telegram_trigger", {"path": path, "secret": secret})
    raw = json.dumps({"update_id": 10001, "message": {"text": "hi"}}).encode()

    # GET is not a Telegram challenge provider.
    assert client.get(f"/api/webhooks/{path}").status_code == 405

    first = _post_json(
        client, path, raw, {"X-Telegram-Bot-Api-Secret-Token": secret}
    )
    assert first.status_code == 202, first.text

    replay = _post_json(
        client, path, raw, {"X-Telegram-Bot-Api-Secret-Token": secret}
    )
    assert replay.status_code == 202
    assert replay.json()["data"]["replayed"] is True

    bad = _post_json(
        client, path, raw, {"X-Telegram-Bot-Api-Secret-Token": "wrong"}
    )
    assert bad.status_code == 401
    missing = _post_json(client, path, raw)
    assert missing.status_code == 401


# ---------------------------------------------------------------------------
# HubSpot
# ---------------------------------------------------------------------------


def test_hubspot_v3_signature_and_replay_window(client):
    headers = _setup(client)
    path = _path("hs")
    secret = "hubspot-client-secret"
    _activate(client, headers, "hubspot_trigger", {"path": path, "secret": secret})
    url = f"http://testserver/api/webhooks/{path}"
    payload = [{
        "eventId": 987,
        "subscriptionType": "contact.creation",
        "objectId": 42,
        "occurredAt": 1700000000000,
    }]
    raw = json.dumps(payload, separators=(",", ":")).encode()

    ok = _post_json(client, path, raw, _hubspot_headers(secret, raw, url))
    assert ok.status_code == 202, ok.text

    bad_headers = _hubspot_headers(secret, raw, url)
    bad_headers["X-HubSpot-Signature-v3"] = "AAAA"
    assert _post_json(client, path, raw, bad_headers).status_code == 401

    stale_ms = int(time.time() * 1000) - 400_000
    stale = _hubspot_headers(secret, raw, url, timestamp_ms=stale_ms)
    assert _post_json(client, path, raw, stale).status_code == 401

    replay = _post_json(client, path, raw, _hubspot_headers(secret, raw, url))
    assert replay.status_code == 202
    assert replay.json()["data"]["replayed"] is True


# ---------------------------------------------------------------------------
# Calendly
# ---------------------------------------------------------------------------


def test_calendly_signature_and_replay_window(client):
    headers = _setup(client)
    path = _path("cal")
    secret = "calendly-signing-key"
    _activate(client, headers, "calendly_trigger", {"path": path, "secret": secret})
    payload = {
        "event": "invitee.created",
        "payload": {"uri": "https://api.calendly.com/scheduled_events/EV1/invitees/IN1"},
    }
    raw = json.dumps(payload, separators=(",", ":")).encode()

    ok = _post_json(client, path, raw, _calendly_headers(secret, raw))
    assert ok.status_code == 202, ok.text

    stale = _calendly_headers(secret, raw, timestamp_s=int(time.time()) - 400)
    assert _post_json(client, path, raw, stale).status_code == 401

    bad = _calendly_headers("wrong", raw)
    assert _post_json(client, path, raw, bad).status_code == 401

    replay = _post_json(client, path, raw, _calendly_headers(secret, raw))
    assert replay.status_code == 202
    assert replay.json()["data"]["replayed"] is True


# ---------------------------------------------------------------------------
# Twilio
# ---------------------------------------------------------------------------


def test_twilio_signature_and_message_sid_idempotency(client):
    headers = _setup(client)
    path = _path("tw")
    token = "twilio-auth-token"
    _activate(client, headers, "twilio_trigger", {"path": path, "secret": token})
    url = f"http://testserver/api/webhooks/{path}"
    form = {"MessageSid": "SM123456", "Body": "hello", "From": "+15550001"}
    raw = urlencode(form).encode()
    signature = _twilio_signature(token, url, form)
    auth = {
        "X-Twilio-Signature": signature,
        "content-type": "application/x-www-form-urlencoded",
    }

    ok = client.post(f"/api/webhooks/{path}", content=raw, headers=auth)
    assert ok.status_code == 202, ok.text

    tampered = urlencode({**form, "Body": "tampered"}).encode()
    bad = client.post(
        f"/api/webhooks/{path}", content=tampered, headers=auth
    )
    assert bad.status_code == 401

    replay = client.post(f"/api/webhooks/{path}", content=raw, headers=auth)
    assert replay.status_code == 202
    assert replay.json()["data"]["replayed"] is True


# ---------------------------------------------------------------------------
# Box
# ---------------------------------------------------------------------------


def test_box_signature_and_replay_window(client):
    headers = _setup(client)
    path = _path("box")
    secret = "box-primary-key"
    _activate(client, headers, "box_trigger", {"path": path, "secret": secret})
    payload = {
        "type": "webhook_event",
        "id": "evt_box_123",
        "trigger": "FILE.UPLOADED",
    }
    raw = json.dumps(payload, separators=(",", ":")).encode()
    now = datetime.now(UTC).isoformat()

    ok = _post_json(client, path, raw, _box_headers(secret, raw, now))
    assert ok.status_code == 202, ok.text

    bad = _box_headers("wrong", raw, now)
    assert _post_json(client, path, raw, bad).status_code == 401

    stale = (datetime.now(UTC) - timedelta(minutes=20)).isoformat()
    stale_headers = _box_headers(secret, raw, stale)
    assert _post_json(client, path, raw, stale_headers).status_code == 401

    replay = _post_json(
        client, path, raw, _box_headers(secret, raw, datetime.now(UTC).isoformat())
    )
    assert replay.status_code == 202
    assert replay.json()["data"]["replayed"] is True


# ---------------------------------------------------------------------------
# Airtable
# ---------------------------------------------------------------------------


def test_airtable_mac_and_webhook_id_idempotency(client):
    headers = _setup(client)
    path = _path("air")
    secret_b64 = base64.b64encode(b"airtable-mac-secret").decode()
    _activate(client, headers, "airtable_trigger", {"path": path, "secret": secret_b64})
    payload = {
        "base": {"id": "app00000000000000"},
        "webhook": {"id": "ach00000000000000"},
        "timestamp": "2026-01-01T00:00:00.000Z",
    }
    raw = json.dumps(payload, separators=(",", ":")).encode()

    ok = _post_json(client, path, raw, _airtable_headers(secret_b64, raw))
    assert ok.status_code == 202, ok.text

    assert _post_json(
        client, path, raw, {"X-Airtable-Content-MAC": "hmac-sha256=deadbeef"}
    ).status_code == 401
    assert _post_json(client, path, raw).status_code == 401

    replay = _post_json(client, path, raw, _airtable_headers(secret_b64, raw))
    assert replay.status_code == 202
    assert replay.json()["data"]["replayed"] is True


# ---------------------------------------------------------------------------
# Event id extraction
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("node_type", "payload", "expected"),
    [
        (
            "facebook_trigger",
            '{"entry":[{"messaging":[{"message":{"mid":"m_1"}}]}]}',
            "message:m_1",
        ),
        (
            "whats_app_trigger",
            '{"entry":[{"changes":[{"value":{"messages":[{"id":"wamid.1"}]}}]}]}',
            "messages:wamid.1",
        ),
        (
            "facebook_lead_ads_trigger",
            '{"entry":[{"changes":[{"value":{"leadgen_id":"9988"}}]}]}',
            "leadgen_id:9988",
        ),
        ("telegram_trigger", '{"update_id":77}', "update:77"),
        (
            "hubspot_trigger",
            '[{"eventId": 55, "subscriptionType": "contact.creation"}]',
            "event:55",
        ),
        (
            "calendly_trigger",
            '{"event":"invitee.created","payload":{"uri":"https://api.calendly.com/x"}}',
            "invitee.created:https://api.calendly.com/x",
        ),
        ("twilio_trigger", "MessageSid=SM9&Body=hi", "MessageSid:SM9"),
        ("box_trigger", '{"id":"evt_1","type":"webhook_event"}', "event:evt_1"),
        (
            "airtable_trigger",
            '{"webhook":{"id":"ach1"},"timestamp":"2026-01-01T00:00:00.000Z"}',
            "ach1:2026-01-01T00:00:00.000Z",
        ),
    ],
)
def test_native_event_id_extraction(node_type, payload, expected):
    key = native_provider_delivery_key(node_type, {}, payload.encode(), {})
    assert key == expected


def test_event_id_changes_between_distinct_deliveries():
    first = native_provider_delivery_key(
        "telegram_trigger", {}, b'{"update_id":1}', {}
    )
    second = native_provider_delivery_key(
        "telegram_trigger", {}, b'{"update_id":2}', {}
    )
    assert first != second
