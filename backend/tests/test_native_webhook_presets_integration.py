"""Runtime integration for the Phase 44 W22 native webhook presets.

These tests exercise the real public receiver: a workflow is activated, the
webhook row is registered, the preset verifier runs against the raw bytes, and
the normal delivery/execution pipeline follows.  The catalog tests in
``test_native_webhook_presets.py`` already prove each verifier in isolation;
this module proves the 34 presets are wired into the node/trigger registries
and the receiver.
"""

from __future__ import annotations

import time
import uuid
from contextlib import contextmanager
from typing import Iterator
from unittest import mock

import pytest

from app.db import get_session
from app.models import Execution, WebhookDelivery
from app.nodes.native_provider_triggers import NativeProviderTriggerParams
from app.nodes.registry import NODE_REGISTRY
from app.nodes.webhook import WebhookTriggerNode
from app.triggers.native_providers import (
    IMPLEMENTED_PROVIDERS,
    get_native_provider,
    preset_native_provider_specs,
)
from app.triggers.native_secret_triggers import IMPLEMENTED_SECRET_TRIGGERS
from app.triggers.native_secret_url_triggers import IMPLEMENTED_SECRET_URL_TRIGGERS
from app.triggers.native_webhook_presets import (
    IMPLEMENTED_WEBHOOK_PRESETS,
    get_webhook_preset,
)
from app.triggers.paths import PROVIDER_TRIGGER_TYPES
from app.triggers.registry import TRIGGER_NODE_TYPES, WEBHOOK_TRIGGER_TYPES
from tests.test_api.conftest import auth_headers, register
from tests.test_native_webhook_presets import (
    NOW,
    VALID_CASES,
    _invalid_case,
)

PRESET_NODE_TYPES = tuple(sorted(IMPLEMENTED_WEBHOOK_PRESETS))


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
        "name": f"Preset {node_type}",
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


@contextmanager
def _frozen_webhook_clock(now: float = NOW) -> Iterator[None]:
    """Freeze the receiver's clock so the catalog fixtures remain fresh.

    Only ``app.api.webhooks`` is patched; asyncio, SQLAlchemy, and the rate
    limiter keep using the real clock.
    """
    import app.api.webhooks as webhook_api

    real_monotonic = time.monotonic

    class _Clock:
        @staticmethod
        def time() -> float:
            return now

        @staticmethod
        def monotonic() -> float:
            return real_monotonic()

    with mock.patch.object(webhook_api, "time", _Clock):
        yield


def _post_case(client, path: str, case):
    return client.post(
        f"/api/webhooks/{path}",
        content=case.body,
        headers={str(key): str(value) for key, value in case.headers.items()},
    )


def _delivery_count() -> tuple[int, int]:
    db = get_session()
    try:
        return db.query(Execution).count(), db.query(WebhookDelivery).count()
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Registration / registry wiring
# ---------------------------------------------------------------------------


def test_all_34_preset_nodes_are_registered_trigger_types():
    assert len(IMPLEMENTED_WEBHOOK_PRESETS) == 34
    assert set(PRESET_NODE_TYPES) == set(IMPLEMENTED_WEBHOOK_PRESETS)
    # The first wave remains intact as its own audited registry.
    assert len(IMPLEMENTED_PROVIDERS) == 9
    # Phase 45 secret presets share the adapted registry, so compare against
    # the merged key set rather than the Phase 44 subset alone.
    assert set(preset_native_provider_specs()) == (
        set(PRESET_NODE_TYPES)
        | set(IMPLEMENTED_SECRET_TRIGGERS)
        | set(IMPLEMENTED_SECRET_URL_TRIGGERS)
    )

    for node_type in PRESET_NODE_TYPES:
        node_class = NODE_REGISTRY.get(node_type)
        assert node_class is not None, node_type
        assert issubclass(node_class, WebhookTriggerNode)
        assert node_class.node_type == node_type
        assert node_class.parameters_schema is NativeProviderTriggerParams
        assert node_class.__module__ == "app.nodes.native_provider_triggers"

        assert node_type in WEBHOOK_TRIGGER_TYPES
        assert node_type in TRIGGER_NODE_TYPES
        assert node_type in PROVIDER_TRIGGER_TYPES

        preset = get_webhook_preset(node_type)
        assert preset is not None
        adapted = get_native_provider(node_type)
        assert adapted is not None
        assert adapted.node_type == node_type
        assert adapted.verifier is preset.verifier
        assert adapted.event_id is preset.event_id
        assert adapted.challenge is preset.get_challenge


def test_every_preset_has_a_delivery_key_and_no_trust_all_option():
    for node_type, spec in IMPLEMENTED_WEBHOOK_PRESETS.items():
        case = VALID_CASES[node_type]()
        key = spec.delivery_key(
            type("Ctx", (), {
                "raw_body": case.body,
                "headers": {k.lower(): v for k, v in case.headers.items()},
                "params": case.params,
                "now": NOW,
            })()
        )
        assert key.startswith(f"preset:{node_type}:")
        assert not hasattr(spec, "trust_all")
        assert not hasattr(spec, "skip_verification")


# ---------------------------------------------------------------------------
# Every preset through the real receiver: valid and invalid signatures
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("node_type", PRESET_NODE_TYPES)
def test_preset_delivery_verifies_and_rejects_bad_signature(client, node_type):
    headers = _setup(client)
    path = _path(node_type.replace("_trigger", "")[:12])
    case = VALID_CASES[node_type]()
    params = {"path": path, **case.params}
    _activate(client, headers, node_type, params)

    with _frozen_webhook_clock():
        accepted = _post_case(client, path, case)
    assert accepted.status_code == 202, (node_type, accepted.text)

    invalid = _invalid_case(case)
    with _frozen_webhook_clock():
        rejected = _post_case(client, path, invalid)
    assert rejected.status_code == 401, (node_type, rejected.text)


# ---------------------------------------------------------------------------
# Challenge / handshake responses never execute the workflow
# ---------------------------------------------------------------------------


def test_asana_handshake_is_echoed_without_execution(client):
    headers = _setup(client)
    path = _path("asana")
    _activate(client, headers, "asana_trigger", {"path": path})

    resp = client.post(
        f"/api/webhooks/{path}",
        content=b"",
        headers={"X-Hook-Secret": "asana-handshake-secret"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers["x-hook-secret"] == "asana-handshake-secret"
    assert resp.text == ""
    assert _delivery_count() == (0, 0)


def test_notion_handshake_is_acknowledged_without_execution(client):
    headers = _setup(client)
    path = _path("notion")
    _activate(client, headers, "notion_trigger", {"path": path})

    resp = client.post(
        f"/api/webhooks/{path}",
        json={"verification_token": "secret_notion_token"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.text == ""
    assert _delivery_count() == (0, 0)


def test_woocommerce_activation_ping_is_acknowledged_without_execution(client):
    headers = _setup(client)
    path = _path("woo")
    _activate(client, headers, "woo_commerce_trigger", {"path": path, "secret": "woo-secret"})

    resp = client.post(
        f"/api/webhooks/{path}",
        content=b"webhook_id=42",
        headers={"content-type": "application/x-www-form-urlencoded"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.text == "OK"
    assert _delivery_count() == (0, 0)


def test_onfleet_get_check_is_echoed_without_execution(client):
    headers = _setup(client)
    path = _path("onfleet")
    _activate(client, headers, "onfleet_trigger", {"path": path, "secret": "00" * 32})

    resp = client.get(f"/api/webhooks/{path}", params={"check": "onfleet-check-123"})
    assert resp.status_code == 200, resp.text
    assert resp.text == "onfleet-check-123"
    assert _delivery_count() == (0, 0)


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------


def test_preset_delivery_key_becomes_the_idempotency_key(client):
    headers = _setup(client)
    path = _path("jira")
    case = VALID_CASES["jira_trigger"]()
    _activate(client, headers, "jira_trigger", {"path": path, **case.params})

    with _frozen_webhook_clock():
        first = _post_case(client, path, case)
    assert first.status_code == 202, first.text
    data = first.json()["data"]
    assert data["skipped"] is False

    expected_key = "preset:jira_trigger:delivery:jira-delivery-1"
    db = get_session()
    try:
        delivery = db.get(WebhookDelivery, data["delivery_id"])
        assert delivery is not None
        assert delivery.idempotency_key == expected_key
    finally:
        db.close()

    with _frozen_webhook_clock():
        replay = _post_case(client, path, case)
    assert replay.status_code == 202, replay.text
    replay_data = replay.json()["data"]
    assert replay_data["replayed"] is True
    assert replay_data["delivery_id"] == data["delivery_id"]
    assert replay_data["execution_id"] == data["execution_id"]


# ---------------------------------------------------------------------------
# No trust-all path
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("node_type", "params"),
    [
        ("jira_trigger", {}),
        ("chargebee_trigger", {}),
        ("figma_trigger", {}),
        ("aws_sns_trigger", {}),
        ("brevo_trigger", {}),
    ],
)
def test_preset_without_configured_credentials_fails_closed(
    client, node_type, params
):
    headers = _setup(client)
    path = _path(node_type.replace("_trigger", "")[:10])
    _activate(client, headers, node_type, {"path": path, **params})

    resp = client.post(f"/api/webhooks/{path}", content=b"{}")
    assert resp.status_code == 401, (node_type, resp.text)
    assert _delivery_count() == (0, 0)
