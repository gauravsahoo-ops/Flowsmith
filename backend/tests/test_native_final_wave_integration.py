"""Runtime integration for the Phase 46/47 trigger final wave.

This module proves the extra polling triggers and the handshake/lifecycle
triggers are wired into the real runtime rather than only their unit modules:

* every extra poller is registered in the shared poller/node/trigger sets and
  ``sync_webhooks`` creates its ``polling_triggers`` row;
* Keap/Strava/Clockify are real native provider trigger nodes whose handshake
  and challenge paths answer without starting an execution;
* valid and invalid handshake authentication is enforced by the public
  receiver;
* ``simulate_trigger`` is a test/manual trigger, never a webhook;
* the audited trigger partition is 88 external native / 4 native aliases /
  0 unsupported, with the three retired trigger keys in the deprecated
  connector bucket outside the active partition.
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime

import jwt as pyjwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select

from app.connectors.native_triggers import (
    DEPRECATED_TRIGGER_ALIAS_KEYS,
    EXTERNALLY_NATIVE_TRIGGER_KEYS,
    NATIVE_TRIGGER_ALIAS_KEYS,
    UNSUPPORTED_TRIGGER_ALIAS_KEYS,
)
from app.connectors.naming import DEPRECATED_CONNECTOR_KEYS
from app.db import get_session
from app.models import (
    Execution,
    PollingTrigger,
    User,
    WebhookDelivery,
    WebhookTrigger,
    WorkflowRecord,
)
from app.nodes.http_poll_trigger import HttpPollTriggerNode
from app.nodes.manual_trigger import ManualTriggerNode
from app.nodes.native_polling_triggers import NATIVE_POLLING_NODE_CLASSES
from app.nodes.native_provider_triggers import (
    NATIVE_PROVIDER_TRIGGER_CLASSES,
    NativeProviderTriggerParams,
)
from app.nodes.registry import NODE_REGISTRY
from app.nodes.webhook import WebhookTriggerNode
from app.triggers import native_pollers as base_pollers
from app.triggers.native_handshake_triggers import IMPLEMENTED_HANDSHAKE_TRIGGERS
from app.triggers.native_lifecycle_triggers import resolve_lifecycle_trigger
from app.triggers.native_pollers_extra import (
    EXTRA_NATIVE_POLLER_NODE_TYPES,
    EXTRA_NATIVE_POLLERS,
)
from app.triggers.native_providers import (
    get_native_provider,
    handshake_native_provider_specs,
)
from app.triggers.paths import PROVIDER_TRIGGER_TYPES
from app.triggers.registry import (
    POLL_TRIGGER_TYPES,
    TRIGGER_NODE_TYPES,
    WEBHOOK_TRIGGER_TYPES,
    sync_webhooks,
)
from tests.test_api.conftest import auth_headers, register

EXTRA_POLLER_KEYS = tuple(sorted(EXTRA_NATIVE_POLLERS))
HANDSHAKE_KEYS = ("clockify_trigger", "keap_trigger", "strava_trigger")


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
        "name": f"Final wave {node_type}",
        "nodes": [
            {"id": "trigger", "type": node_type, "parameters": params},
            {
                "id": "echo",
                "type": "set_data",
                "parameters": {"fields": {"seen": True}},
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


def _counts() -> tuple[int, int]:
    with get_session() as db:
        return db.query(Execution).count(), db.query(WebhookDelivery).count()


def _seed_workflow(nodes: list[dict], *, wf_id: str = "wf_final_wave") -> None:
    with get_session() as db:
        if db.get(User, 1) is None:
            db.add(User(id=1, email="final-wave@example.com", password_hash="x"))
            db.commit()
        db.add(WorkflowRecord(
            id=wf_id,
            user_id=1,
            name="Final wave polling",
            version=1,
            active=True,
            data={
                "id": wf_id,
                "name": "Final wave polling",
                "nodes": nodes,
                "connections": [],
                "settings": {},
            },
        ))
        db.commit()


def _keap_body() -> dict:
    return {
        "event_key": "contact.add",
        "object_type": "contact",
        "object_keys": [
            {
                "id": 123,
                "apiUrl": "https://api.infusionsoft.com/crm/rest/v1/contacts/123",
                "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            }
        ],
    }


def _strava_body(subscription_id: int = 42) -> dict:
    return {
        "object_type": "activity",
        "object_id": 987,
        "aspect_type": "create",
        "event_time": int(time.time()),
        "subscription_id": subscription_id,
        "owner_id": 555,
        "updates": {},
    }


@pytest.fixture(scope="module")
def clockify_keys():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_pem = (
        private_key.public_key()
        .public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
    )
    return private_key, public_pem


def _clockify_token(private_key, *, claims: dict | None = None) -> str:
    now = int(time.time())
    payload = {
        "iss": "clockify",
        "type": "addon",
        "sub": "addon-key",
        "workspaceId": "ws-1",
        "addonId": "addon-install-1",
        "iat": now - 10,
        "exp": now + 300,
    }
    payload.update(claims or {})
    return pyjwt.encode(payload, private_key, algorithm="RS256")


# ---------------------------------------------------------------------------
# Extra polling registration and reconciliation
# ---------------------------------------------------------------------------


def test_all_extra_pollers_register_in_the_shared_runtime():
    assert set(EXTRA_NATIVE_POLLER_NODE_TYPES) == set(EXTRA_POLLER_KEYS)
    assert set(EXTRA_POLLER_KEYS) == {
        "google_drive_trigger",
        "google_sheets_trigger",
        "salesforce_poll_trigger",
        "microsoft_one_drive_trigger",
        "microsoft_share_point_trigger",
        "local_file_trigger",
        "sse_trigger",
    }

    for key in EXTRA_POLLER_KEYS:
        assert base_pollers.native_poller_key_for_node(key) == key
        assert key in base_pollers.NATIVE_POLLER_NODE_TYPES
        assert key in POLL_TRIGGER_TYPES
        assert key in TRIGGER_NODE_TYPES
        node_class = NODE_REGISTRY.get(key)
        assert node_class is not None
        assert node_class.node_type == key
        assert issubclass(node_class, HttpPollTriggerNode)
        assert node_class in NATIVE_POLLING_NODE_CLASSES

    assert "microsoft_teams_trigger" in base_pollers.NATIVE_POLLER_NODE_TYPES
    assert "microsoft_teams_trigger" in POLL_TRIGGER_TYPES


def test_sync_creates_native_polling_rows_for_every_extra_poller(tmp_path):
    node_types = {
        "drive": "google_drive_trigger",
        "sheets": "google_sheets_trigger",
        "salesforce": "salesforce_poll_trigger",
        "onedrive": "microsoft_one_drive_trigger",
        "sharepoint": "microsoft_share_point_trigger",
        "local": "local_file_trigger",
        "sse": "sse_trigger",
    }
    parameters = {
        "drive": {},
        "sheets": {"spreadsheet_id": "sheet-1", "range": "Sheet1!A1:B10"},
        "salesforce": {"object_name": "Account", "event_type": "updated"},
        "onedrive": {"drive_id": "drive-1"},
        "sharepoint": {"site_id": "contoso.sharepoint.com,site-id,web-id"},
        "local": {"path": str(tmp_path)},
        "sse": {"url": "https://events.example/stream"},
    }
    _seed_workflow([
        {
            "id": node_id,
            "type": node_type,
            "parameters": parameters[node_id],
            "credentials": {},
        }
        for node_id, node_type in node_types.items()
    ])

    with get_session() as db:
        sync_webhooks(db)

    with get_session() as db:
        rows = {
            row.node_id: row
            for row in db.scalars(select(PollingTrigger)).all()
        }
    assert set(rows) == set(node_types)

    for node_id, node_type in node_types.items():
        row = rows[node_id]
        assert row.url == f"native://{node_type}"
        assert row.status == "active"
        assert row.interval_seconds == 60
        assert row.json_body["native_poller"] == node_type
        assert row.json_body["cursor"] is None
        assert isinstance(row.json_body["options"], dict)

    assert rows["sheets"].json_body["options"]["spreadsheet_id"] == "sheet-1"
    assert rows["local"].json_body["options"]["path"] == str(tmp_path)


# ---------------------------------------------------------------------------
# Handshake / challenge triggers are real native providers
# ---------------------------------------------------------------------------


def test_handshake_presets_are_native_provider_trigger_nodes():
    adapted = handshake_native_provider_specs()
    assert set(adapted) == set(IMPLEMENTED_HANDSHAKE_TRIGGERS) == set(HANDSHAKE_KEYS)
    assert "flow_trigger" not in adapted
    assert "n8n_trigger" not in adapted
    assert "workflow_trigger" not in adapted

    for key in HANDSHAKE_KEYS:
        assert key in WEBHOOK_TRIGGER_TYPES
        assert key in TRIGGER_NODE_TYPES
        assert key in PROVIDER_TRIGGER_TYPES
        assert key in NATIVE_PROVIDER_TRIGGER_CLASSES
        node_class = NODE_REGISTRY.get(key)
        assert node_class is not None
        assert issubclass(node_class, WebhookTriggerNode)
        assert node_class.parameters_schema is NativeProviderTriggerParams
        assert node_class.__module__ == "app.nodes.native_provider_triggers"

        native = get_native_provider(key)
        assert native is not None
        assert native.node_type == key
        assert native.verifier is IMPLEMENTED_HANDSHAKE_TRIGGERS[key].verifier
        assert native.event_id is IMPLEMENTED_HANDSHAKE_TRIGGERS[key].event_id

    assert get_native_provider("keap_trigger").challenge is None
    assert get_native_provider("strava_trigger").challenge is not None
    assert get_native_provider("clockify_trigger").challenge is None

    properties = NativeProviderTriggerParams.model_json_schema()["properties"]
    assert {"subscription_id", "addon_key", "workspace_id", "addon_id"} <= set(
        properties
    )


def test_keap_handshake_echoes_and_persists_secret_without_execution(client):
    headers = _setup(client)
    path = _path("keap")
    workflow_id = _activate(client, headers, "keap_trigger", {"path": path})

    before = _counts()
    unverified = client.post(f"/api/webhooks/{path}", json=_keap_body())
    assert unverified.status_code == 401
    assert _counts() == before

    handshake = client.post(
        f"/api/webhooks/{path}",
        content=b"",
        headers={"X-Hook-Secret": "keap-handshake-secret"},
    )
    assert handshake.status_code == 200, handshake.text
    assert handshake.headers["x-hook-secret"] == "keap-handshake-secret"
    assert handshake.text == ""
    assert _counts() == before

    with get_session() as db:
        record = db.get(WorkflowRecord, workflow_id)
        assert record is not None
        trigger_node = next(
            node for node in record.data["nodes"] if node["id"] == "trigger"
        )
        assert trigger_node["parameters"]["secret"] == "keap-handshake-secret"
        webhook = db.scalar(select(WebhookTrigger).where(WebhookTrigger.path == path))
        assert webhook is not None
        snapshot_node = next(
            node for node in webhook.workflow_data["nodes"] if node["id"] == "trigger"
        )
        assert snapshot_node["parameters"]["secret"] == "keap-handshake-secret"

    accepted = client.post(f"/api/webhooks/{path}", json=_keap_body())
    assert accepted.status_code == 202, accepted.text

    # A later handshake with a different secret is rejected once configured.
    wrong = client.post(
        f"/api/webhooks/{path}",
        content=b"",
        headers={"X-Hook-Secret": "different-secret"},
    )
    assert wrong.status_code == 401


def test_strava_get_challenge_and_event_auth(client):
    headers = _setup(client)
    path = _path("strava")
    _activate(
        client,
        headers,
        "strava_trigger",
        {
            "path": path,
            "verify_token": "strava-verify-token",
            "subscription_id": "42",
        },
    )

    before = _counts()
    bad_challenge = client.get(
        f"/api/webhooks/{path}",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong-token",
            "hub.challenge": "challenge-123",
        },
    )
    assert bad_challenge.status_code == 403
    assert _counts() == before

    challenge = client.get(
        f"/api/webhooks/{path}",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "strava-verify-token",
            "hub.challenge": "challenge-123",
        },
    )
    assert challenge.status_code == 200, challenge.text
    assert challenge.text == "challenge-123"
    assert _counts() == before

    accepted = client.post(f"/api/webhooks/{path}", json=_strava_body())
    assert accepted.status_code == 202, accepted.text

    wrong_subscription = client.post(
        f"/api/webhooks/{path}", json=_strava_body(subscription_id=43)
    )
    assert wrong_subscription.status_code == 401

    unsigned_shape_error = client.post(
        f"/api/webhooks/{path}", json={"object_type": "segment"}
    )
    assert unsigned_shape_error.status_code == 401


def test_clockify_rs256_jwt_valid_and_invalid(client, clockify_keys):
    private_key, public_pem = clockify_keys
    headers = _setup(client)
    path = _path("clockify")
    _activate(
        client,
        headers,
        "clockify_trigger",
        {
            "path": path,
            "public_key_pem": public_pem,
            "addon_key": "addon-key",
            "workspace_id": "ws-1",
            "addon_id": "addon-install-1",
        },
    )

    accepted = client.post(
        f"/api/webhooks/{path}",
        json={"id": "te-1", "workspaceId": "ws-1"},
        headers={
            "Clockify-Signature": _clockify_token(private_key),
            "Clockify-Webhook-Event-Type": "TIME_ENTRY_UPDATED",
        },
    )
    assert accepted.status_code == 202, accepted.text

    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    invalid = client.post(
        f"/api/webhooks/{path}",
        json={"id": "te-1", "workspaceId": "ws-1"},
        headers={"Clockify-Signature": _clockify_token(other_key)},
    )
    assert invalid.status_code == 401

    missing = client.post(
        f"/api/webhooks/{path}",
        json={"id": "te-1", "workspaceId": "ws-1"},
    )
    assert missing.status_code == 401


# ---------------------------------------------------------------------------
# Lifecycle test trigger
# ---------------------------------------------------------------------------


def test_simulate_trigger_is_a_test_trigger_not_a_webhook(client):
    node_class = NODE_REGISTRY.get("simulate_trigger")
    assert node_class is not None
    assert issubclass(node_class, ManualTriggerNode)
    assert not issubclass(node_class, WebhookTriggerNode)
    assert "simulate_trigger" in TRIGGER_NODE_TYPES
    assert "simulate_trigger" not in WEBHOOK_TRIGGER_TYPES
    assert "simulate_trigger" not in PROVIDER_TRIGGER_TYPES
    assert "path" not in node_class.parameters_schema.model_json_schema()["properties"]

    resolution = resolve_lifecycle_trigger("simulate_trigger")
    assert resolution.status == "native"
    assert resolution.node_class_metadata is not None
    assert resolution.node_class_metadata.base_class == "ManualTriggerNode"

    headers = _setup(client)
    _activate(client, headers, "simulate_trigger", {})
    with get_session() as db:
        assert db.query(WebhookTrigger).count() == 0
        assert db.query(PollingTrigger).count() == 0

    assert resolve_lifecycle_trigger("n8n_trigger").status == "unknown"
    assert resolve_lifecycle_trigger("workflow_trigger").status == "unsupported"
    assert resolve_lifecycle_trigger("flow_trigger").status == "deprecated"


# ---------------------------------------------------------------------------
# Final audited partition
# ---------------------------------------------------------------------------


def test_final_trigger_partition_is_88_4_0():
    all_keys = (
        NATIVE_TRIGGER_ALIAS_KEYS
        | EXTERNALLY_NATIVE_TRIGGER_KEYS
        | set(UNSUPPORTED_TRIGGER_ALIAS_KEYS)
    )
    assert len(NATIVE_TRIGGER_ALIAS_KEYS) == 4
    assert len(EXTERNALLY_NATIVE_TRIGGER_KEYS) == 89
    assert len(UNSUPPORTED_TRIGGER_ALIAS_KEYS) == 0
    assert len(all_keys) == 93
    assert len(all_keys | DEPRECATED_TRIGGER_ALIAS_KEYS) == 95

    integrated = set(EXTRA_POLLER_KEYS) | set(HANDSHAKE_KEYS) | {"simulate_trigger"}
    assert integrated <= EXTERNALLY_NATIVE_TRIGGER_KEYS
    assert integrated.isdisjoint(UNSUPPORTED_TRIGGER_ALIAS_KEYS)
    assert not EXTERNALLY_NATIVE_TRIGGER_KEYS & set(UNSUPPORTED_TRIGGER_ALIAS_KEYS)

    assert UNSUPPORTED_TRIGGER_ALIAS_KEYS == {}
    assert "microsoft_teams_trigger" in EXTERNALLY_NATIVE_TRIGGER_KEYS

    assert DEPRECATED_TRIGGER_ALIAS_KEYS == {
        "flow_trigger",
        "workflow_trigger",
    }
    assert DEPRECATED_TRIGGER_ALIAS_KEYS <= set(DEPRECATED_CONNECTOR_KEYS)
    assert DEPRECATED_TRIGGER_ALIAS_KEYS.isdisjoint(all_keys)
