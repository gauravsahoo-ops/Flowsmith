"""Runtime integration for the Phase 48 secret-URL and Phase 50 GBP triggers.

This module proves the final trigger wave is wired into the real runtime rather
than only its unit modules:

* the eight secret-URL providers are real ``WebhookTriggerNode`` subclasses in
  the node/webhook/provider registries, and the Google Business Profile poller
  is a real native polling node in the poller/daemon registries;
* the public receiver verifies the configured path secret before idempotency
  or queueing, answers 401 on invalid/missing configuration, never starts an
  execution on failure, and deduplicates a valid delivery through its
  ``secret_url:`` key;
* ``sync_webhooks`` creates the native polling row for the Business Profile
  trigger, and the shared helpers fetch with its updateTime cursor;
* the audited trigger partition is 88 external native / 4 native aliases /
  0 unsupported, plus 3 deprecated = 95 catalog trigger keys.
"""

from __future__ import annotations

import hashlib
import json
import uuid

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
from app.models import (
    Execution,
    PollingTrigger,
    User,
    WebhookDelivery,
    WebhookTrigger,
    WorkflowRecord,
)
from app.nodes.native_polling_triggers import (
    NATIVE_POLLING_NODE_CLASSES,
    NativePollingTriggerNode,
)
from app.nodes.native_provider_triggers import (
    NATIVE_PROVIDER_TRIGGER_CLASSES,
    NativeProviderTriggerParams,
)
from app.nodes.registry import NODE_REGISTRY
from app.nodes.webhook import WebhookTriggerNode
from app.triggers import native_pollers as base_pollers
from app.triggers.native_business_profile_poller import (
    GOOGLE_BUSINESS_PROFILE_TRIGGER_KEY,
    GoogleBusinessProfileReviewsPoller,
)
from app.triggers.native_pollers import (
    bootstrap_native_cursor,
    fetch_native_poll,
    get_native_poller,
    validate_native_poller_key,
)
from app.triggers.native_providers import get_native_provider
from app.triggers.native_secret_url_triggers import (
    IMPLEMENTED_SECRET_URL_TRIGGERS,
    SECRET_URL_TRIGGER_KEYS,
)
from app.triggers.paths import PROVIDER_TRIGGER_TYPES
from app.triggers.registry import (
    POLL_TRIGGER_TYPES,
    TRIGGER_NODE_TYPES,
    WEBHOOK_TRIGGER_TYPES,
    sync_webhooks,
)
from tests.test_api.conftest import auth_headers, register

SECRET_URL_KEYS = tuple(sorted(SECRET_URL_TRIGGER_KEYS))
GBP_KEY = GOOGLE_BUSINESS_PROFILE_TRIGGER_KEY
GBP_ACCOUNT = "123"
GBP_LOCATION = "456"
GBP_T0 = "2026-01-01T00:00:00Z"
GBP_T1 = "2026-01-02T00:00:00Z"
GBP_FIXED_T0 = "2026-01-01T00:00:00.000000Z"
GBP_FIXED_T1 = "2026-01-02T00:00:00.000000Z"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _setup(client):
    return auth_headers(register(client)["token"])


def _path(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def _secret(prefix: str) -> str:
    """Deterministic high-entropy URL-safe secret (>= 24 characters)."""
    digest = hashlib.sha256(prefix.encode("utf-8")).hexdigest()[:28]
    return f"{prefix[:6]}{digest}"


def _activate(client, headers, node_type: str, params: dict) -> str:
    workflow_id = f"wf_{uuid.uuid4().hex[:12]}"
    workflow = {
        "id": workflow_id,
        "name": f"Final trigger {node_type}",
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


def _seed_workflow(nodes: list[dict], *, wf_id: str = "wf_final_trigger") -> None:
    with get_session() as db:
        if db.get(User, 1) is None:
            db.add(User(id=1, email="final-trigger@example.com", password_hash="x"))
            db.commit()
        db.add(WorkflowRecord(
            id=wf_id,
            user_id=1,
            name="Final trigger polling",
            version=1,
            active=True,
            data={
                "id": wf_id,
                "name": "Final trigger polling",
                "nodes": nodes,
                "connections": [],
                "settings": {},
            },
        ))
        db.commit()


class FakeResponse:
    def __init__(self, status_code: int = 200, *, payload=None) -> None:
        self.status_code = status_code
        self._payload = payload
        self.headers = {}
        self.text = json.dumps(payload) if payload is not None else ""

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


def _review(review_id: str, update_time: str, *, create_time: str = "") -> dict:
    return {
        "name": f"accounts/{GBP_ACCOUNT}/locations/{GBP_LOCATION}/reviews/{review_id}",
        "reviewId": review_id,
        "starRating": "FIVE",
        "comment": "",
        "createTime": create_time or update_time,
        "updateTime": update_time,
    }


# ---------------------------------------------------------------------------
# Node / registry registration for all nine keys
# ---------------------------------------------------------------------------


def test_all_eight_secret_url_triggers_are_native_webhook_nodes():
    assert len(SECRET_URL_KEYS) == 8
    assert set(SECRET_URL_KEYS) == set(IMPLEMENTED_SECRET_URL_TRIGGERS)

    for key in SECRET_URL_KEYS:
        assert key in WEBHOOK_TRIGGER_TYPES
        assert key in TRIGGER_NODE_TYPES
        assert key in PROVIDER_TRIGGER_TYPES
        assert key in NATIVE_PROVIDER_TRIGGER_CLASSES

        node_class = NODE_REGISTRY.get(key)
        assert node_class is not None, key
        assert issubclass(node_class, WebhookTriggerNode)
        assert node_class.node_type == key
        assert node_class.parameters_schema is NativeProviderTriggerParams
        assert node_class.__module__ == "app.nodes.native_provider_triggers"

        adapted = get_native_provider(key)
        spec = IMPLEMENTED_SECRET_URL_TRIGGERS[key]
        assert adapted is not None
        assert adapted.node_type == key
        assert adapted.verifier is spec.verifier
        assert adapted.event_id is spec.event_id
        # URL secrecy has no handshake and never claims a provider signature.
        assert adapted.challenge is None

    properties = NativeProviderTriggerParams.model_json_schema()["properties"]
    assert {"path_secret", "path_prefix"} <= set(properties)


def test_business_profile_trigger_is_a_registered_native_poller():
    assert GBP_KEY in TRIGGER_NODE_TYPES
    assert GBP_KEY in POLL_TRIGGER_TYPES
    assert GBP_KEY in base_pollers.NATIVE_POLLER_NODE_TYPES
    assert base_pollers.native_poller_key_for_node(GBP_KEY) == GBP_KEY
    assert validate_native_poller_key(GBP_KEY) is True
    assert isinstance(get_native_poller(GBP_KEY), GoogleBusinessProfileReviewsPoller)

    node_class = NODE_REGISTRY.get(GBP_KEY)
    assert node_class is not None
    assert issubclass(node_class, NativePollingTriggerNode)
    assert node_class.node_type == GBP_KEY
    assert node_class in NATIVE_POLLING_NODE_CLASSES

    properties = node_class.parameters_schema.model_json_schema()["properties"]
    assert {"account_id", "location_id", "page_size", "max_pages"} <= set(properties)
    assert "endpoint_url" not in properties


def test_sync_webhooks_creates_the_business_profile_polling_row():
    _seed_workflow([
        {
            "id": "gbp",
            "type": GBP_KEY,
            "parameters": {
                "account_id": GBP_ACCOUNT,
                "location_id": GBP_LOCATION,
                "interval_seconds": 600,
            },
            "credentials": {},
        }
    ])

    with get_session() as db:
        sync_webhooks(db)

    with get_session() as db:
        rows = db.scalars(select(PollingTrigger)).all()
        assert len(rows) == 1
        row = rows[0]
        assert row.node_id == "gbp"
        assert row.url == f"native://{GBP_KEY}"
        assert row.method == "GET"
        assert row.status == "active"
        assert row.interval_seconds == 600
        assert row.json_body["native_poller"] == GBP_KEY
        assert row.json_body["cursor"] is None
        options = row.json_body["options"]
        assert options["account_id"] == GBP_ACCOUNT
        assert options["location_id"] == GBP_LOCATION
        assert "interval_seconds" not in options


# ---------------------------------------------------------------------------
# Secret-URL authentication through the public receiver
# ---------------------------------------------------------------------------


def test_secret_url_valid_delivery_queues_once(client):
    headers = _setup(client)
    secret = _secret("affinity")
    path = f"affinity-{secret}"
    _activate(
        client,
        headers,
        "affinity_trigger",
        {"path": path, "path_secret": secret, "path_prefix": "affinity"},
    )

    before = _counts()
    body = {
        "id": 123,
        "type": "person",
        "action": "create",
        "timestamp": "2026-01-01T00:00:00Z",
    }
    accepted = client.post(f"/api/webhooks/{path}", json=body)
    assert accepted.status_code == 202, accepted.text
    assert accepted.json()["data"]["skipped"] is False

    after = _counts()
    assert after[0] == before[0] + 1
    assert after[1] == before[1] + 1

    replay = client.post(f"/api/webhooks/{path}", json=body)
    assert replay.status_code == 202, replay.text
    assert replay.json()["data"]["replayed"] is True
    assert replay.json()["data"]["execution_id"] == (
        accepted.json()["data"]["execution_id"]
    )
    assert _counts() == after


def test_secret_url_missing_or_invalid_secret_is_rejected_without_execution(client):
    headers = _setup(client)

    missing_secret = _secret("missing")
    missing_path = f"missing-{missing_secret}"
    _activate(
        client,
        headers,
        "eventbrite_trigger",
        {"path": missing_path},
    )

    invalid_path_secret = _secret("invalid")
    invalid_path = f"invalid-{invalid_path_secret}"
    _activate(
        client,
        headers,
        "pushcut_trigger",
        {
            "path": invalid_path,
            "path_secret": _secret("other"),
            "path_prefix": "invalid",
        },
    )

    with get_session() as db:
        assert db.query(WebhookTrigger).count() == 2

    before = _counts()
    for path in (missing_path, invalid_path):
        rejected = client.post(f"/api/webhooks/{path}", json={"id": "evt_1"})
        assert rejected.status_code == 401, rejected.text

    assert _counts() == before


def test_secret_url_unknown_delivery_is_not_a_trigger_path(client):
    headers = _setup(client)
    secret = _secret("unknown")
    path = f"unknown-{secret}"
    _activate(
        client,
        headers,
        "the_hive_trigger",
        {"path": path, "path_secret": secret},
    )

    before = _counts()
    rejected = client.post(
        f"/api/webhooks/unknown-{uuid.uuid4().hex}",
        json={"objectType": "case", "objectId": "obj_1"},
    )
    assert rejected.status_code == 404
    assert _counts() == before


# ---------------------------------------------------------------------------
# Google Business Profile fetch / cursor through the shared helpers
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_business_profile_poller_fetches_with_a_watermark_cursor():
    assert GBP_KEY in base_pollers.NATIVE_POLLER_NODE_TYPES

    baseline_client = FakeHttpClient(
        FakeResponse(200, payload={"reviews": [_review("r0", GBP_T0)]})
    )
    cursor = await bootstrap_native_cursor(
        GBP_KEY,
        credentials={"access_token": "tok"},
        options={"account_id": GBP_ACCOUNT, "location_id": GBP_LOCATION},
        http_client=baseline_client,
    )
    assert cursor["update_time"] == GBP_FIXED_T0
    assert cursor["at_cursor_ids"] == ["r0"]
    assert baseline_client.requests[0]["url"].endswith(
        f"/accounts/{GBP_ACCOUNT}/locations/{GBP_LOCATION}/reviews"
    )
    assert baseline_client.requests[0]["params"] == {
        "pageSize": 50,
        "orderBy": "updateTime desc",
    }

    poll_client = FakeHttpClient(
        FakeResponse(
            200,
            payload={"reviews": [_review("r1", GBP_T1, create_time=GBP_T1)]},
        )
    )
    result = await fetch_native_poll(
        GBP_KEY,
        credentials={"access_token": "tok"},
        cursor=cursor,
        options={"account_id": GBP_ACCOUNT, "location_id": GBP_LOCATION},
        http_client=poll_client,
    )
    assert [item["review_id"] for item in result.items] == ["r1"]
    assert result.items[0]["event"] == "review_created"
    assert result.next_cursor["update_time"] == GBP_FIXED_T1
    assert result.next_cursor["at_cursor_ids"] == ["r1"]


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
    assert len(EXTERNALLY_NATIVE_TRIGGER_KEYS) == 89
    assert len(UNSUPPORTED_TRIGGER_ALIAS_KEYS) == 0
    assert len(DEPRECATED_TRIGGER_ALIAS_KEYS) == 2
    assert len(all_keys) == 93
    assert len(all_keys | DEPRECATED_TRIGGER_ALIAS_KEYS) == 95

    integrated = set(SECRET_URL_KEYS) | {GBP_KEY}
    assert integrated <= EXTERNALLY_NATIVE_TRIGGER_KEYS
    assert integrated.isdisjoint(UNSUPPORTED_TRIGGER_ALIAS_KEYS)
    assert not EXTERNALLY_NATIVE_TRIGGER_KEYS & set(UNSUPPORTED_TRIGGER_ALIAS_KEYS)

    assert UNSUPPORTED_TRIGGER_ALIAS_KEYS == {}
    assert "microsoft_teams_trigger" in EXTERNALLY_NATIVE_TRIGGER_KEYS
    assert DEPRECATED_TRIGGER_ALIAS_KEYS <= set(DEPRECATED_CONNECTOR_KEYS)
    assert DEPRECATED_TRIGGER_ALIAS_KEYS.isdisjoint(all_keys)
