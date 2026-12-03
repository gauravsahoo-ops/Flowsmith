"""Runtime integration for the Phase 45 W26 shared-secret triggers.

The catalog tests in ``test_native_secret_triggers.py`` prove each verifier in
isolation.  This module proves the 14 implemented presets are wired into the
native provider registry, the node/trigger registries, and the real public
webhook receiver: valid credentials execute, invalid/missing credentials fail
closed with 401, handshakes never execute, and delivery keys deduplicate.
"""

from __future__ import annotations

import uuid

import pytest

from app.db import get_session
from app.models import WebhookDelivery
from app.nodes.native_provider_triggers import NativeProviderTriggerParams
from app.nodes.registry import NODE_REGISTRY
from app.nodes.webhook import WebhookTriggerNode
from app.triggers.native_providers import (
    get_native_provider,
    preset_native_provider_specs,
)
from app.triggers.native_secret_triggers import IMPLEMENTED_SECRET_TRIGGERS
from app.triggers.paths import PROVIDER_TRIGGER_TYPES
from app.triggers.registry import TRIGGER_NODE_TYPES, WEBHOOK_TRIGGER_TYPES
from tests.test_api.conftest import auth_headers, register
from tests.test_native_secret_triggers import (
    VALID_CASES,
    _invalid_case,
    _missing_case,
)
from tests.test_native_webhook_presets_integration import (
    _activate,
    _delivery_count,
    _frozen_webhook_clock,
)

SECRET_NODE_TYPES = tuple(sorted(IMPLEMENTED_SECRET_TRIGGERS))

#: One representative per authentication scheme: Basic, custom header, query,
#: body field, and HMAC.
_SCHEME_REPRESENTATIVES = (
    "autopilot_trigger",  # HTTP Basic
    "invoice_ninja_trigger",  # operator-configured header
    "get_response_trigger",  # query token
    "formstack_trigger",  # body HandshakeKey
    "taiga_trigger",  # HMAC signature
)


def _setup(client):
    return auth_headers(register(client)["token"])


def _path(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def _post_secret_case(client, path: str, case):
    """POST a catalog case, including its query token when the scheme needs it."""
    return client.post(
        f"/api/webhooks/{path}",
        content=case.body,
        headers={str(key): str(value) for key, value in case.headers.items()},
        params=case.query or None,
    )


# ---------------------------------------------------------------------------
# Registry wiring
# ---------------------------------------------------------------------------


def test_all_14_secret_nodes_are_registered_trigger_types():
    assert len(IMPLEMENTED_SECRET_TRIGGERS) == 14
    adapted = preset_native_provider_specs()

    for node_type, spec in IMPLEMENTED_SECRET_TRIGGERS.items():
        assert node_type in adapted
        node_class = NODE_REGISTRY.get(node_type)
        assert node_class is not None, node_type
        assert issubclass(node_class, WebhookTriggerNode)
        assert node_class.node_type == node_type
        assert node_class.parameters_schema is NativeProviderTriggerParams
        assert node_class.__module__ == "app.nodes.native_provider_triggers"

        assert node_type in WEBHOOK_TRIGGER_TYPES
        assert node_type in TRIGGER_NODE_TYPES
        assert node_type in PROVIDER_TRIGGER_TYPES

        native = get_native_provider(node_type)
        assert native is not None
        assert native.node_type == node_type
        assert native.verifier is spec.verifier
        assert native.event_id is spec.event_id
        # Shared-secret providers never use a GET/POST challenge handshake.
        assert native.challenge is None

    # The Phase 45 credential fields are part of the shared node schema so
    # activation does not silently drop them.
    params = NativeProviderTriggerParams(
        path="secret-params-path",
        secret_header="x-webhook-secret",
        secret_param="token",
        secret_key="auth",
        callback_url="https://example.test/hooks/provider",
        client_id="client-id",
        api_secret="api-secret",
    )
    assert params.secret_header == "x-webhook-secret"
    assert params.secret_param == "token"
    assert params.secret_key == "auth"
    assert params.callback_url == "https://example.test/hooks/provider"
    assert params.client_id == "client-id"
    assert params.api_secret == "api-secret"


# ---------------------------------------------------------------------------
# Every preset through the real receiver
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("node_type", SECRET_NODE_TYPES)
def test_secret_delivery_verifies_and_rejects_invalid_or_missing_token(
    client, node_type
):
    headers = _setup(client)
    path = _path(node_type.replace("_trigger", "")[:12])
    case = VALID_CASES[node_type]()
    _activate(client, headers, node_type, {"path": path, **case.params})

    with _frozen_webhook_clock():
        accepted = _post_secret_case(client, path, case)
    assert accepted.status_code == 202, (node_type, accepted.text)
    after_valid = _delivery_count()

    with _frozen_webhook_clock():
        invalid = _post_secret_case(client, path, _invalid_case(case))
    assert invalid.status_code == 401, (node_type, invalid.text)
    assert _delivery_count() == after_valid

    with _frozen_webhook_clock():
        missing = _post_secret_case(client, path, _missing_case(case))
    assert missing.status_code == 401, (node_type, missing.text)
    assert _delivery_count() == after_valid


# ---------------------------------------------------------------------------
# No challenge/handshake may execute the workflow
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "node_type", ["get_response_trigger", "trello_trigger"]
)
def test_get_handshake_is_rejected_without_execution(client, node_type):
    headers = _setup(client)
    path = _path(node_type.replace("_trigger", "")[:10])
    case = VALID_CASES[node_type]()
    _activate(client, headers, node_type, {"path": path, **case.params})
    before = _delivery_count()

    with _frozen_webhook_clock():
        resp = client.get(
            f"/api/webhooks/{path}",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "irrelevant",
                "hub.challenge": "must-not-run",
            },
        )
    assert resp.status_code == 405, (node_type, resp.text)
    assert _delivery_count() == before


# ---------------------------------------------------------------------------
# Delivery-key idempotency
# ---------------------------------------------------------------------------


def test_secret_delivery_key_becomes_the_idempotency_key(client):
    headers = _setup(client)
    path = _path("taiga")
    case = VALID_CASES["taiga_trigger"]()
    _activate(client, headers, "taiga_trigger", {"path": path, **case.params})

    with _frozen_webhook_clock():
        first = _post_secret_case(client, path, case)
    assert first.status_code == 202, first.text
    data = first.json()["data"]
    assert data["skipped"] is False

    expected_key = (
        "secret:taiga_trigger:"
        "event:story:123:2026-01-01T00:00:00Z:create"
    )
    db = get_session()
    try:
        delivery = db.get(WebhookDelivery, data["delivery_id"])
        assert delivery is not None
        assert delivery.idempotency_key == expected_key
    finally:
        db.close()

    with _frozen_webhook_clock():
        replay = _post_secret_case(client, path, case)
    assert replay.status_code == 202, replay.text
    replay_data = replay.json()["data"]
    assert replay_data["replayed"] is True
    assert replay_data["delivery_id"] == data["delivery_id"]
    assert replay_data["execution_id"] == data["execution_id"]


def test_get_response_delivery_key_falls_back_to_the_raw_body_hash(client):
    headers = _setup(client)
    path = _path("getresponse")
    case = VALID_CASES["get_response_trigger"]()
    _activate(client, headers, "get_response_trigger", {"path": path, **case.params})

    with _frozen_webhook_clock():
        first = _post_secret_case(client, path, case)
    assert first.status_code == 202, first.text
    data = first.json()["data"]

    db = get_session()
    try:
        delivery = db.get(WebhookDelivery, data["delivery_id"])
        assert delivery is not None
        assert delivery.idempotency_key is not None
        assert delivery.idempotency_key.startswith(
            "secret:get_response_trigger:body-sha256:"
        )
    finally:
        db.close()

    with _frozen_webhook_clock():
        replay = _post_secret_case(client, path, case)
    assert replay.status_code == 202, replay.text
    assert replay.json()["data"]["replayed"] is True


# ---------------------------------------------------------------------------
# No trust-all path
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("node_type", _SCHEME_REPRESENTATIVES)
def test_secret_trigger_without_configured_credentials_fails_closed(
    client, node_type
):
    headers = _setup(client)
    path = _path(node_type.replace("_trigger", "")[:10])
    case = VALID_CASES[node_type]()
    _activate(client, headers, node_type, {"path": path})
    before = _delivery_count()

    with _frozen_webhook_clock():
        resp = _post_secret_case(client, path, case)
    assert resp.status_code == 401, (node_type, resp.text)
    assert _delivery_count() == before
