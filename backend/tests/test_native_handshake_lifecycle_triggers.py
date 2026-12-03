"""Tests for the Phase 47 W28 handshake/lifecycle trigger closure.

The handshake providers are exercised through the same
:class:`~app.triggers.native_webhook_presets.WebhookPresetContext` shape the
public receiver uses.  The lifecycle tests pin the supported simulate binding
to the real workflow-test/manual-run APIs and keep the unsupported/retired keys
from growing a fake runtime.
"""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime
from typing import Any

import jwt as pyjwt
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from app.triggers.native_handshake_triggers import (
    HANDSHAKE_TRIGGER_KEYS,
    IMPLEMENTED_HANDSHAKE_TRIGGERS,
    HandshakeTriggerSpec,
    get_handshake_trigger,
    handle_handshake_trigger,
    handshake_trigger_delivery_key,
    webhook_preset_overrides,
)
from app.triggers.native_lifecycle_triggers import (
    DEPRECATED_LIFECYCLE_TRIGGERS,
    IMPLEMENTED_LIFECYCLE_TRIGGERS,
    LIFECYCLE_TRIGGER_KEYS,
    UNSUPPORTED_LIFECYCLE_TRIGGERS,
    get_lifecycle_trigger,
    resolve_lifecycle_trigger,
)
from app.triggers.native_webhook_presets import (
    WebhookPresetContext,
    WebhookPresetSpec,
    WebhookPresetVerificationError,
)

NOW = 1_800_000_000.0
NOW_ISO = datetime.fromtimestamp(NOW, UTC).isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# Fixtures and request builders
# ---------------------------------------------------------------------------


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()


def _ctx(
    body: bytes = b"",
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    *,
    method: str = "POST",
    query: dict[str, str] | None = None,
    now: float = NOW,
) -> WebhookPresetContext:
    return WebhookPresetContext(
        raw_body=body,
        headers={key.lower(): value for key, value in (headers or {}).items()},
        method=method,
        url="https://example.test/api/webhooks/provider",
        query=query or {},
        params=params or {},
        now=now,
    )


_PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_PUBLIC_PEM = (
    _PRIVATE_KEY.public_key()
    .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    .decode()
)


def _clockify_token(
    claims: dict[str, Any] | None = None,
    *,
    key: Any = _PRIVATE_KEY,
    algorithm: str = "RS256",
) -> str:
    payload: dict[str, Any] = {
        "iss": "clockify",
        "type": "addon",
        "sub": "addon-key",
        "workspaceId": "ws-1",
        "addonId": "addon-install-1",
        "iat": int(NOW) - 10,
        "exp": int(NOW) + 300,
    }
    payload.update(claims or {})
    signing_key = None if algorithm == "none" else key
    return pyjwt.encode(payload, signing_key, algorithm=algorithm, headers={"typ": "JWT"})


_CLOCKIFY_PARAMS = {
    "public_key_pem": _PUBLIC_PEM,
    "addon_key": "addon-key",
    "workspace_id": "ws-1",
    "addon_id": "addon-install-1",
}

_CLOCKIFY_BODY = _json_bytes({"id": "te-1", "workspaceId": "ws-1"})

_KEAP_PARAMS = {"secret": "keap-handshake-secret"}

_STRAVA_PARAMS = {"verify_token": "strava-verify-token", "subscription_id": "42"}


def _keap_body() -> bytes:
    return _json_bytes(
        {
            "event_key": "contact.add",
            "object_type": "contact",
            "object_keys": [
                {
                    "id": 123,
                    "apiUrl": "https://api.infusionsoft.com/crm/rest/v1/contacts/123",
                    "timestamp": NOW_ISO,
                }
            ],
        }
    )


def _strava_body() -> bytes:
    return _json_bytes(
        {
            "object_type": "activity",
            "object_id": 987,
            "aspect_type": "create",
            "event_time": int(NOW),
            "subscription_id": 42,
            "owner_id": 555,
            "updates": {},
        }
    )


# ---------------------------------------------------------------------------
# Handshake catalog / metadata
# ---------------------------------------------------------------------------


def test_handshake_catalog_is_exact_and_metadata_is_safe():
    assert set(HANDSHAKE_TRIGGER_KEYS) == {
        "clockify_trigger",
        "keap_trigger",
        "strava_trigger",
    }
    assert set(IMPLEMENTED_HANDSHAKE_TRIGGERS) == set(HANDSHAKE_TRIGGER_KEYS)
    assert "trust_all" not in {field.name for field in dataclasses.fields(HandshakeTriggerSpec)}
    assert "skip_verification" not in {field.name for field in dataclasses.fields(HandshakeTriggerSpec)}

    expected_auth = {
        "clockify_trigger": "signed",
        "keap_trigger": "handshake_only",
        "strava_trigger": "unsigned",
    }
    for key, spec in IMPLEMENTED_HANDSHAKE_TRIGGERS.items():
        metadata = spec.node_class_metadata
        assert metadata.node_type == key
        assert metadata.class_name == spec.class_name
        assert metadata.base_class == "WebhookTriggerNode"
        assert metadata.parameters_schema == "NativeProviderTriggerParams"
        assert metadata.registration_module == "app.nodes.native_provider_triggers"
        assert metadata.delivery_authentication == expected_auth[key]
        assert metadata.signature_verified is (key == "clockify_trigger")
        assert "endpoint_url" not in metadata.as_dict()
        assert all("endpoint_url" not in field.name for field in spec.credentials)


# ---------------------------------------------------------------------------
# Keap handshake and envelope
# ---------------------------------------------------------------------------


def test_keap_handshake_echoes_and_stores_unconfigured_secret():
    result = handle_handshake_trigger(
        "keap_trigger",
        _ctx(headers={"X-Hook-Secret": "keap-handshake-secret"}),
    )
    assert result.is_challenge
    assert result.delivery_key is None
    challenge = result.challenge
    assert challenge is not None
    assert challenge.status_code == 200
    assert challenge.body == ""
    assert challenge.headers == {"X-Hook-Secret": "keap-handshake-secret"}
    assert challenge.store_secret == "keap-handshake-secret"
    assert challenge.metadata["handshake"] is True


def test_keap_handshake_compares_configured_secret():
    matching = handle_handshake_trigger(
        "keap_trigger",
        _ctx(headers={"X-Hook-Secret": "keap-handshake-secret"}, params=_KEAP_PARAMS),
    )
    assert matching.challenge is not None
    assert matching.challenge.store_secret is None

    with pytest.raises(WebhookPresetVerificationError, match="does not match"):
        handle_handshake_trigger(
            "keap_trigger",
            _ctx(headers={"X-Hook-Secret": "wrong-secret"}, params=_KEAP_PARAMS),
        )


def test_keap_delivery_requires_the_stored_handshake_secret():
    with pytest.raises(WebhookPresetVerificationError, match="not verified"):
        handle_handshake_trigger("keap_trigger", _ctx(body=_keap_body()))

    result = handle_handshake_trigger("keap_trigger", _ctx(body=_keap_body(), params=_KEAP_PARAMS))
    assert not result.is_challenge
    assert result.challenge is None
    assert result.delivery_key is not None
    assert result.delivery_key.startswith("handshake:keap_trigger:")


@pytest.mark.parametrize(
    "body,message",
    [
        (b"not-json", "JSON object"),
        (_json_bytes({"event_key": "contact.add", "object_type": "contact"}), "object_keys"),
        (
            _json_bytes({"event_key": "contact.add", "object_type": "contact", "object_keys": []}),
            "non-empty",
        ),
        (
            _json_bytes(
                {
                    "event_key": "contact.add",
                    "object_type": "contact",
                    "object_keys": [{"id": 1, "timestamp": "not-a-date"}],
                }
            ),
            "ISO-8601",
        ),
        (
            _json_bytes(
                {
                    "event_key": "contact.add",
                    "object_type": "contact",
                    "object_keys": [{"timestamp": NOW_ISO}],
                }
            ),
            "id",
        ),
        (
            _json_bytes(
                {
                    "event_key": "contact.add",
                    "object_type": "contact",
                    "object_keys": ["not-an-object"],
                }
            ),
            "must be an object",
        ),
    ],
)
def test_keap_rejects_malformed_delivery_envelopes(body: bytes, message: str):
    with pytest.raises(WebhookPresetVerificationError, match=message):
        handle_handshake_trigger("keap_trigger", _ctx(body=body, params=_KEAP_PARAMS))


def test_keap_delivery_key_is_stable_and_body_scoped():
    first = handshake_trigger_delivery_key("keap_trigger", {}, _keap_body(), _KEAP_PARAMS)
    second = handshake_trigger_delivery_key("keap_trigger", {}, _keap_body(), _KEAP_PARAMS)
    assert first == second
    assert first is not None and len(first) <= 128

    changed = _json_bytes(
        {
            "event_key": "contact.add",
            "object_type": "contact",
            "object_keys": [{"id": 124, "timestamp": NOW_ISO}],
        }
    )
    third = handshake_trigger_delivery_key("keap_trigger", {}, changed, _KEAP_PARAMS)
    assert third != first
    assert handshake_trigger_delivery_key("not_a_trigger", {}, _keap_body(), {}) is None


# ---------------------------------------------------------------------------
# Strava challenge and event shape
# ---------------------------------------------------------------------------


def test_strava_get_challenge_echoes_the_challenge():
    query = {
        "hub.mode": "subscribe",
        "hub.verify_token": "strava-verify-token",
        "hub.challenge": "strava-challenge-123",
    }
    result = handle_handshake_trigger(
        "strava_trigger",
        _ctx(method="GET", query=query, params=_STRAVA_PARAMS),
    )
    assert result.is_challenge
    assert result.challenge is not None
    assert result.challenge.status_code == 200
    assert result.challenge.body == "strava-challenge-123"
    assert result.challenge.content_type == "text/plain; charset=utf-8"
    assert result.delivery_key is None

    spec = get_handshake_trigger("strava_trigger")
    assert spec is not None and spec.get_challenge is not None
    assert spec.get_challenge(query, _STRAVA_PARAMS) == "strava-challenge-123"


@pytest.mark.parametrize(
    "query,params,message",
    [
        (
            {"hub.mode": "subscribe", "hub.verify_token": "strava-verify-token", "hub.challenge": "x"},
            {"subscription_id": "42"},
            "verify token is not configured",
        ),
        (
            {"hub.mode": "subscribe", "hub.verify_token": "wrong-token", "hub.challenge": "x"},
            _STRAVA_PARAMS,
            "Invalid Strava webhook verify token",
        ),
        (
            {"hub.mode": "unsubscribe", "hub.verify_token": "strava-verify-token", "hub.challenge": "x"},
            _STRAVA_PARAMS,
            "hub.mode",
        ),
        (
            {"hub.mode": "subscribe", "hub.verify_token": "strava-verify-token"},
            _STRAVA_PARAMS,
            "Missing hub.challenge",
        ),
    ],
)
def test_strava_challenge_rejects_bad_requests(query: dict[str, str], params: dict[str, Any], message: str):
    with pytest.raises(WebhookPresetVerificationError, match=message):
        handle_handshake_trigger("strava_trigger", _ctx(method="GET", query=query, params=params))


def test_strava_challenge_rejects_an_oversized_value():
    query = {
        "hub.mode": "subscribe",
        "hub.verify_token": "strava-verify-token",
        "hub.challenge": "x" * 4097,
    }
    with pytest.raises(WebhookPresetVerificationError, match="too long"):
        handle_handshake_trigger("strava_trigger", _ctx(method="GET", query=query, params=_STRAVA_PARAMS))


def test_strava_event_requires_verify_token_and_subscription_id():
    with pytest.raises(WebhookPresetVerificationError, match="verify token is not configured"):
        handle_handshake_trigger(
            "strava_trigger",
            _ctx(body=_strava_body(), params={"subscription_id": "42"}),
        )
    with pytest.raises(WebhookPresetVerificationError, match="subscription id is not configured"):
        handle_handshake_trigger(
            "strava_trigger",
            _ctx(body=_strava_body(), params={"verify_token": "strava-verify-token"}),
        )


def test_strava_event_validates_shape_and_subscription():
    result = handle_handshake_trigger(
        "strava_trigger",
        _ctx(body=_strava_body(), params=_STRAVA_PARAMS),
    )
    assert not result.is_challenge
    assert result.delivery_key is not None
    assert result.delivery_key.startswith("handshake:strava_trigger:")

    wrong_subscription = json.loads(_strava_body())
    wrong_subscription["subscription_id"] = 43
    with pytest.raises(WebhookPresetVerificationError, match="subscription_id"):
        handle_handshake_trigger(
            "strava_trigger",
            _ctx(body=_json_bytes(wrong_subscription), params=_STRAVA_PARAMS),
        )


@pytest.mark.parametrize(
    "patch,message",
    [
        ({"object_type": "segment"}, "object_type"),
        ({"aspect_type": "merge"}, "aspect_type"),
        ({"object_id": "not-an-int"}, "object_id"),
        ({"event_time": None}, "event_time"),
        ({"subscription_id": None}, "subscription_id"),
        ({"owner_id": True}, "owner_id"),
        ({"updates": []}, "updates"),
    ],
)
def test_strava_event_rejects_bad_shape(patch: dict[str, Any], message: str):
    body = json.loads(_strava_body())
    body.update(patch)
    with pytest.raises(WebhookPresetVerificationError, match=message):
        handle_handshake_trigger(
            "strava_trigger",
            _ctx(body=_json_bytes(body), params=_STRAVA_PARAMS),
        )


def test_strava_metadata_does_not_claim_delivery_signatures():
    spec = get_handshake_trigger("strava_trigger")
    assert spec is not None
    assert spec.delivery_authentication == "unsigned"
    assert spec.signature_verified is False
    assert "unsigned" in spec.signature_scheme.lower()
    assert "no signature" in spec.authentication_note.lower()
    assert all("signature" not in field.name for field in spec.credentials)


# ---------------------------------------------------------------------------
# Clockify RS256 JWT
# ---------------------------------------------------------------------------


def test_clockify_valid_jwt_is_accepted():
    result = handle_handshake_trigger(
        "clockify_trigger",
        _ctx(
            body=_CLOCKIFY_BODY,
            headers={
                "Clockify-Signature": _clockify_token(),
                "Clockify-Webhook-Event-Type": "TIME_ENTRY_UPDATED",
            },
            params=_CLOCKIFY_PARAMS,
        ),
    )
    assert not result.is_challenge
    assert result.delivery_key is not None
    assert result.delivery_key.startswith("handshake:clockify_trigger:")
    assert "TIME_ENTRY_UPDATED:te-1" in result.delivery_key


def test_clockify_requires_public_key_and_addon_key():
    token = _clockify_token()
    with pytest.raises(WebhookPresetVerificationError, match="public key is not configured"):
        handle_handshake_trigger(
            "clockify_trigger",
            _ctx(body=_CLOCKIFY_BODY, headers={"Clockify-Signature": token}, params={"addon_key": "addon-key"}),
        )
    with pytest.raises(WebhookPresetVerificationError, match="add-on key is not configured"):
        handle_handshake_trigger(
            "clockify_trigger",
            _ctx(
                body=_CLOCKIFY_BODY,
                headers={"Clockify-Signature": token},
                params={"public_key_pem": _PUBLIC_PEM},
            ),
        )
    with pytest.raises(WebhookPresetVerificationError, match="Missing clockify-signature"):
        handle_handshake_trigger(
            "clockify_trigger",
            _ctx(body=_CLOCKIFY_BODY, params=_CLOCKIFY_PARAMS),
        )


def test_clockify_rejects_invalid_signature_and_algorithm():
    with pytest.raises(WebhookPresetVerificationError, match="signature or structure"):
        handle_handshake_trigger(
            "clockify_trigger",
            _ctx(
                body=_CLOCKIFY_BODY,
                headers={"Clockify-Signature": _clockify_token(key=_OTHER_KEY)},
                params=_CLOCKIFY_PARAMS,
            ),
        )
    with pytest.raises(WebhookPresetVerificationError, match="RS256"):
        handle_handshake_trigger(
            "clockify_trigger",
            _ctx(
                body=_CLOCKIFY_BODY,
                headers={"Clockify-Signature": _clockify_token(algorithm="none")},
                params=_CLOCKIFY_PARAMS,
            ),
        )
    with pytest.raises(WebhookPresetVerificationError, match="RS256"):
        handle_handshake_trigger(
            "clockify_trigger",
            _ctx(
                body=_CLOCKIFY_BODY,
                headers={"Clockify-Signature": _clockify_token(key="x" * 32, algorithm="HS256")},
                params=_CLOCKIFY_PARAMS,
            ),
        )


def test_clockify_expiry_respects_the_configured_leeway():
    with pytest.raises(WebhookPresetVerificationError, match="expired"):
        handle_handshake_trigger(
            "clockify_trigger",
            _ctx(
                body=_CLOCKIFY_BODY,
                headers={"Clockify-Signature": _clockify_token({"exp": int(NOW) - 61})},
                params=_CLOCKIFY_PARAMS,
            ),
        )

    within_leeway = handle_handshake_trigger(
        "clockify_trigger",
        _ctx(
            body=_CLOCKIFY_BODY,
            headers={"Clockify-Signature": _clockify_token({"exp": int(NOW) - 30})},
            params=_CLOCKIFY_PARAMS,
        ),
    )
    assert within_leeway.delivery_key is not None


@pytest.mark.parametrize(
    "claims,message",
    [
        ({"iss": "other"}, "issuer"),
        ({"type": "user"}, "type"),
        ({"sub": "other-addon"}, "sub"),
        ({"workspaceId": ""}, "workspaceId"),
        ({"addonId": ""}, "addonId"),
        ({"workspaceId": "other-ws"}, "workspaceId"),
        ({"addonId": "other-install"}, "addonId"),
        ({"exp": None}, "exp"),
        ({"nbf": int(NOW) + 120}, "not valid yet"),
        ({"iat": int(NOW) + 120}, "issued in the future"),
    ],
)
def test_clockify_rejects_bad_claims(claims: dict[str, Any], message: str):
    with pytest.raises(WebhookPresetVerificationError, match=message):
        handle_handshake_trigger(
            "clockify_trigger",
            _ctx(
                body=_CLOCKIFY_BODY,
                headers={"Clockify-Signature": _clockify_token(claims)},
                params=_CLOCKIFY_PARAMS,
            ),
        )


def test_clockify_accepts_a_certificate_pem():
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "clockify-test")])
    certificate_pem = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(_PRIVATE_KEY.public_key())
        .serial_number(1)
        .not_valid_before(datetime.fromtimestamp(NOW - 3600, UTC))
        .not_valid_after(datetime.fromtimestamp(NOW + 3600, UTC))
        .sign(_PRIVATE_KEY, hashes.SHA256())
        .public_bytes(serialization.Encoding.PEM)
        .decode()
    )
    result = handle_handshake_trigger(
        "clockify_trigger",
        _ctx(
            body=_CLOCKIFY_BODY,
            headers={"Clockify-Signature": _clockify_token()},
            params={**_CLOCKIFY_PARAMS, "public_key_pem": certificate_pem},
        ),
    )
    assert result.delivery_key is not None


# ---------------------------------------------------------------------------
# Receiver integration and lifecycle classification
# ---------------------------------------------------------------------------


def test_webhook_preset_overrides_are_drop_in():
    overrides = webhook_preset_overrides()
    assert set(overrides) == set(HANDSHAKE_TRIGGER_KEYS)
    for key, spec in IMPLEMENTED_HANDSHAKE_TRIGGERS.items():
        preset = overrides[key]
        assert isinstance(preset, WebhookPresetSpec)
        assert preset.node_type == spec.node_type
        assert preset.verifier is spec.verifier
        assert preset.event_id is spec.event_id
        assert preset.signature_scheme == spec.signature_scheme
        assert preset.native_spec_kwargs()["node_type"] == key
        assert "endpoint_url" not in {field.name for field in dataclasses.fields(WebhookPresetSpec)}

    assert overrides["keap_trigger"].challenge is not None
    assert overrides["keap_trigger"].native_spec_kwargs()["challenge"] is None
    assert overrides["strava_trigger"].get_challenge is not None
    assert overrides["strava_trigger"].native_spec_kwargs()["challenge"] is not None
    assert overrides["clockify_trigger"].challenge is None
    assert overrides["clockify_trigger"].get_challenge is None


def test_unknown_handshake_trigger_is_rejected():
    with pytest.raises(WebhookPresetVerificationError, match="Unknown handshake trigger"):
        handle_handshake_trigger("flow_trigger", _ctx(body=_keap_body(), params=_KEAP_PARAMS))
    assert get_handshake_trigger("flow_trigger") is None


def _api_route_paths() -> set[str]:
    from app.api.executions import router as executions_router
    from app.api.workflow_tests import router as tests_router

    return {route.path for route in (*executions_router.routes, *tests_router.routes)}


def test_lifecycle_catalog_partition_is_complete():
    assert set(LIFECYCLE_TRIGGER_KEYS) == {
        "flow_trigger",
        "simulate_trigger",
        "workflow_trigger",
    }
    assert set(IMPLEMENTED_LIFECYCLE_TRIGGERS) == {"simulate_trigger"}
    assert set(UNSUPPORTED_LIFECYCLE_TRIGGERS) == {"workflow_trigger"}
    assert set(DEPRECATED_LIFECYCLE_TRIGGERS) == {"flow_trigger"}
    assert not set(IMPLEMENTED_LIFECYCLE_TRIGGERS) & set(UNSUPPORTED_LIFECYCLE_TRIGGERS)
    assert not set(IMPLEMENTED_LIFECYCLE_TRIGGERS) & set(DEPRECATED_LIFECYCLE_TRIGGERS)
    assert not set(UNSUPPORTED_LIFECYCLE_TRIGGERS) & set(DEPRECATED_LIFECYCLE_TRIGGERS)


def test_simulate_trigger_is_backed_by_real_runtime_routes():
    resolution = resolve_lifecycle_trigger("simulate_trigger")
    assert resolution.status == "native"
    assert resolution.supported
    spec = resolution.spec
    assert spec is not None
    assert spec.node_type == "simulate_trigger"
    assert spec.class_name == "SimulateTriggerNode"
    assert spec.base_class == "ManualTriggerNode"
    assert spec.parameters_schema == "ManualTriggerParams"
    assert set(spec.lifecycle_events) == {"test.run", "manual.run"}

    routes = _api_route_paths()
    for binding in spec.runtimes:
        assert binding.api_path in routes
        assert binding.api_path.startswith("/api/")
        assert binding.runtime_node_type == "manual_trigger"
        assert not binding.api_path.startswith("http")

    by_runtime = {binding.runtime_key: binding for binding in spec.runtimes}
    assert set(by_runtime) == {"workflow_test", "manual_run"}
    assert by_runtime["workflow_test"].test_only is True
    assert by_runtime["workflow_test"].execution_trigger == "test"
    assert by_runtime["workflow_test"].api_path.endswith("/tests/{test_id}/run")
    assert "blocked" in by_runtime["workflow_test"].description.lower()
    assert by_runtime["manual_run"].test_only is False
    assert by_runtime["manual_run"].execution_trigger == "manual"

    metadata = resolution.node_class_metadata
    assert metadata is not None
    assert metadata.node_type == "simulate_trigger"
    assert metadata.base_class == "ManualTriggerNode"
    assert metadata.signature_verified is False
    assert metadata.delivery_authentication == "not_applicable"
    assert "endpoint_url" not in metadata.as_dict()
    assert "endpoint_url" not in json.dumps(spec.as_dict(), default=str)


@pytest.mark.parametrize("key", ["workflow_trigger"])
def test_unsupported_lifecycle_keys_have_concrete_reasons(key: str):
    reason = UNSUPPORTED_LIFECYCLE_TRIGGERS[key]
    assert len(reason) > 120
    assert "unsupported" in reason
    resolution = resolve_lifecycle_trigger(key)
    assert resolution.status == "unsupported"
    assert resolution.spec is None
    assert resolution.node_class_metadata is None
    assert get_lifecycle_trigger(key) is None

    assert "update/activate" in reason
    assert "execute_workflow_trigger" in reason
    assert "lifecycle" in reason


def test_flow_trigger_is_retired_without_a_node_or_runtime():
    resolution = resolve_lifecycle_trigger("flow_trigger")
    assert resolution.status == "deprecated"
    assert resolution.spec is None
    assert resolution.node_class_metadata is None
    retired = resolution.retired
    assert retired is not None
    assert retired.upstream_status == "retired"
    assert "retired" in retired.reason
    assert set(retired.replacement_node_types) == {"webhook", "schedule"}
    payload = retired.as_dict()
    assert payload["node_class"] is None
    assert payload["runtime"] is None
    assert "endpoint_url" not in payload
    assert get_lifecycle_trigger("flow_trigger") is None


def test_unknown_lifecycle_key_is_unknown():
    resolution = resolve_lifecycle_trigger("not_a_trigger")
    assert resolution.status == "unknown"
    assert resolution.spec is None
    assert resolution.retired is None
    assert get_lifecycle_trigger("not_a_trigger") is None
