"""Tests for the Phase 48 W31 secret-URL trigger catalog.

These tests prove the eight provider aliases authenticate only through URL
secrecy (or an operator-configured query/header token), require a high-entropy
path secret, fail closed on every configuration/auth error, never claim a
provider signature, and deduplicate deliveries through an extracted event id or
a raw body hash.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from urllib.parse import urlencode

import pytest

from app.triggers import native_secret_url_triggers as secret_url_module
from app.triggers.native_secret_url_triggers import (
    IMPLEMENTED_SECRET_URL_TRIGGERS,
    MIN_PATH_SECRET_LENGTH,
    SECRET_URL_LIMITATION,
    SECRET_URL_TRIGGER_KEYS,
    SecretUrlTriggerContext,
    SecretUrlVerificationError,
    get_secret_url_trigger,
    handle_secret_url_trigger,
    path_secret_problem,
    secret_url_trigger_delivery_key,
    secret_url_trigger_native_specs,
    validate_path_secret,
)

EXPECTED_KEYS = {
    "affinity_trigger",
    "emelia_trigger",
    "eventbrite_trigger",
    "jot_form_trigger",
    "lone_scale_trigger",
    "pushcut_trigger",
    "the_hive_project_trigger",
    "the_hive_trigger",
}


# ---------------------------------------------------------------------------
# Case builders
# ---------------------------------------------------------------------------


@dataclass
class Case:
    body: bytes
    headers: dict[str, str]
    params: dict[str, object]
    query: dict[str, str]
    url: str


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()


def _form_bytes(value: dict[str, object]) -> bytes:
    return urlencode(value, doseq=True).encode()


def _secret(prefix: str) -> str:
    """Deterministic high-entropy URL-safe secret (>= 24 characters)."""
    digest = hashlib.sha256(prefix.encode("utf-8")).hexdigest()[:28]
    return f"{prefix[:6]}{digest}"


def _secret_bodies() -> dict[str, bytes]:
    return {
        "affinity_trigger": _json_bytes(
            {
                "id": 123,
                "type": "person",
                "action": "create",
                "timestamp": "2026-01-01T00:00:00Z",
            }
        ),
        "emelia_trigger": _json_bytes(
            {
                "event": "contact.created",
                "id": "evt_1",
                "contact": {"id": "c_1"},
            }
        ),
        "eventbrite_trigger": _json_bytes(
            {
                "config": {"action": "order.placed"},
                "api_url": "https://www.eventbriteapi.com/v3/orders/987654321/",
            }
        ),
        "jot_form_trigger": _form_bytes(
            {"formID": "form_1", "submissionID": "sub_1", "field": "value"}
        ),
        "lone_scale_trigger": _json_bytes(
            {"event": "contact.created", "data": {"id": "ls_1"}}
        ),
        "pushcut_trigger": _json_bytes(
            {"id": "pc_1", "event": "notification"}
        ),
        "the_hive_project_trigger": _json_bytes(
            {"objectType": "case", "objectId": "obj_1", "operation": "Creation"}
        ),
        "the_hive_trigger": _json_bytes(
            {"objectType": "case", "objectId": "obj_1", "operation": "Creation"}
        ),
    }


def _valid_case(
    node_type: str,
    *,
    path_mode: str = "prefix",
    token_kind: str | None = None,
    token_name: str | None = None,
) -> Case:
    prefix = node_type.replace("_trigger", "")
    secret = _secret(prefix)
    params: dict[str, object] = {"path_secret": secret}
    headers: dict[str, str] = {}
    query: dict[str, str] = {}

    if token_kind is None:
        if path_mode == "prefix":
            path = f"{prefix}-{secret}"
            params["path_prefix"] = prefix
        else:
            path = secret
    else:
        # Token-authenticated request: the path deliberately does not carry
        # the secret, otherwise the path check would mask the token check.
        digest = hashlib.sha256(prefix.encode("utf-8")).hexdigest()[:24]
        path = f"{prefix}-hook-{digest}"
        if token_kind == "query":
            name = token_name or "token"
            params["secret_param"] = name
            query[name] = secret
        elif token_kind == "header":
            name = token_name or "x-webhook-secret"
            params["secret_header"] = name
            headers[name] = secret
        else:  # pragma: no cover - test bug guard
            raise AssertionError(f"Unknown token_kind: {token_kind}")

    params["path"] = path
    return Case(
        body=_secret_bodies()[node_type],
        headers=headers,
        params=params,
        query=query,
        url=f"https://flowsmith.test/api/webhooks/{path}",
    )


def _ctx(
    case: Case,
    *,
    params: dict[str, object] | None = None,
    headers: dict[str, str] | None = None,
    query: dict[str, str] | None = None,
    url: str | None = None,
    method: str = "POST",
) -> SecretUrlTriggerContext:
    return SecretUrlTriggerContext(
        raw_body=case.body,
        headers={
            key.lower(): value for key, value in (headers or case.headers).items()
        },
        method=method,
        url=case.url if url is None else url,
        query=case.query if query is None else query,
        params=case.params if params is None else params,
        now=1_800_000_000.0,
    )


def _with_path(case: Case, path: str) -> Case:
    return replace(
        case,
        params={**case.params, "path": path},
        url=f"https://flowsmith.test/api/webhooks/{path}",
    )


def _wrong_path_case(case: Case) -> Case:
    prefix = str(case.params.get("path_prefix") or "hook")
    other = hashlib.sha256(b"other-secret").hexdigest()[:28]
    return _with_path(case, f"{prefix}-{other}")


def _missing_secret_case(case: Case) -> Case:
    params = {
        key: value
        for key, value in case.params.items()
        if key not in ("path_secret", "secret")
    }
    return replace(case, params=params)


def _weak_secret_case(case: Case, secret: str) -> Case:
    return replace(
        case,
        params={**case.params, "path_secret": secret, "path": secret},
        url=f"https://flowsmith.test/api/webhooks/{secret}",
    )


# ---------------------------------------------------------------------------
# Catalog and metadata
# ---------------------------------------------------------------------------


def test_catalog_contains_exactly_the_eight_secret_url_keys():
    assert set(SECRET_URL_TRIGGER_KEYS) == EXPECTED_KEYS
    assert len(SECRET_URL_TRIGGER_KEYS) == 8
    assert set(IMPLEMENTED_SECRET_URL_TRIGGERS) == EXPECTED_KEYS


def test_every_spec_is_a_complete_secret_url_preset():
    for node_type, spec in IMPLEMENTED_SECRET_URL_TRIGGERS.items():
        assert spec.node_type == node_type
        assert spec.display_name
        assert spec.category
        assert spec.description
        assert spec.auth_scheme
        assert spec.token_location
        assert spec.verifier is not None
        assert spec.event_id is not None
        assert spec.credentials, node_type
        assert spec.docs_url.startswith("https://"), node_type
        assert spec.class_name.endswith("Node"), node_type
        assert "secret url" in spec.auth_scheme.lower() or "secret URL" in spec.auth_scheme
        assert "signature" not in spec.description.lower()


def test_metadata_reports_url_secrecy_and_never_a_signature():
    for spec in IMPLEMENTED_SECRET_URL_TRIGGERS.values():
        metadata = spec.metadata
        assert spec.auth == "secret_url"
        assert spec.signature_verification is False
        assert spec.token_verification is True
        assert metadata["auth"] == "secret_url"
        assert metadata["signature_verification"] is False
        assert metadata["token_verification"] is True
        assert metadata["token_locations"] == ("path", "query", "header")
        assert metadata["path_secret_required"] is True
        assert metadata["path_secret_min_length"] == MIN_PATH_SECRET_LENGTH
        assert metadata["requires_endpoint"] is False
        assert metadata["trust_all"] is False
        assert metadata["delivery_authentication"] == "secret_url"
        assert metadata["limitation"] == SECRET_URL_LIMITATION


def test_metadata_has_no_endpoint_url_and_no_trust_switch():
    for spec in IMPLEMENTED_SECRET_URL_TRIGGERS.values():
        assert not hasattr(spec, "endpoint_url")
        assert not hasattr(spec, "trust_all")
        assert "endpoint_url" not in json.dumps(spec.as_dict())
        assert "endpoint_url" not in spec.metadata
        assert spec.as_dict()["trust_all"] is False
        assert all(field.name != "endpoint_url" for field in spec.credentials)

        names = {field.name for field in spec.credentials}
        assert "path_secret" in names
        assert {"path_prefix", "secret_param", "secret_header"} <= names
        path_secret = next(
            field for field in spec.credentials if field.name == "path_secret"
        )
        assert path_secret.required is True
        assert path_secret.secret is True


def test_limitation_is_explicit_that_url_secrecy_is_weaker_than_hmac():
    limitation = SECRET_URL_LIMITATION.lower()
    assert "url secrecy" in limitation
    assert "weaker than an hmac" in limitation
    assert "signature verification" in limitation
    assert "never claims" in limitation
    for spec in IMPLEMENTED_SECRET_URL_TRIGGERS.values():
        assert spec.metadata["limitation"] == SECRET_URL_LIMITATION
        assert spec.as_dict()["signature_verification"] is False
        assert spec.as_dict()["token_verification"] is True


# ---------------------------------------------------------------------------
# Path secret configuration
# ---------------------------------------------------------------------------


def test_path_secret_policy_accepts_generated_tokens():
    for index in range(10):
        value = hashlib.sha256(f"seed-{index}".encode()).hexdigest()
        assert path_secret_problem(value) is None
        assert validate_path_secret(value) == value
    assert validate_path_secret(" correct-horse-battery-staple ") == (
        "correct-horse-battery-staple"
    )


@pytest.mark.parametrize(
    "value",
    [
        "",
        "short-secret",
        "a" * (MIN_PATH_SECRET_LENGTH - 1),
        "a" * 40,
        "abc" * 8,
        "0123456789" * 3,
        "has space in the secret value",
        "secret/with/slashes/inside",
        "secret?with=query",
        "s" + "a" * 300,
    ],
)
def test_short_weak_or_unsafe_path_secrets_are_rejected(value):
    assert path_secret_problem(value) is not None
    with pytest.raises(SecretUrlVerificationError):
        validate_path_secret(value, provider="Test")


def test_short_or_missing_secret_is_rejected_before_authentication():
    for node_type in SECRET_URL_TRIGGER_KEYS:
        spec = get_secret_url_trigger(node_type)
        case = _valid_case(node_type)

        with pytest.raises(SecretUrlVerificationError):
            spec.verify(_ctx(_weak_secret_case(case, "short-secret-123")))

        with pytest.raises(SecretUrlVerificationError):
            spec.verify(_ctx(_weak_secret_case(case, "a" * 40)))

        missing = _missing_secret_case(case)
        with pytest.raises(SecretUrlVerificationError):
            spec.verify(_ctx(missing))


def test_configured_but_absent_secret_is_rejected():
    case = _valid_case("affinity_trigger")
    params = {**case.params}
    params.pop("path_secret", None)
    params["secret"] = ""
    with pytest.raises(SecretUrlVerificationError):
        get_secret_url_trigger("affinity_trigger").verify(_ctx(case, params=params))


# ---------------------------------------------------------------------------
# Path / query / header authentication
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("node_type", SECRET_URL_TRIGGER_KEYS)
def test_every_trigger_accepts_exact_and_prefixed_path_secret(node_type):
    spec = get_secret_url_trigger(node_type)
    spec.verify(_ctx(_valid_case(node_type, path_mode="exact")))
    spec.verify(_ctx(_valid_case(node_type, path_mode="prefix")))


@pytest.mark.parametrize("node_type", SECRET_URL_TRIGGER_KEYS)
def test_wrong_path_secret_is_rejected(node_type):
    spec = get_secret_url_trigger(node_type)
    case = _valid_case(node_type)
    with pytest.raises(SecretUrlVerificationError):
        spec.verify(_ctx(_wrong_path_case(case)))


def test_configured_prefix_must_match_the_path():
    case = _valid_case("affinity_trigger", path_mode="prefix")
    wrong_prefix = {**case.params, "path_prefix": "other"}
    with pytest.raises(SecretUrlVerificationError):
        get_secret_url_trigger("affinity_trigger").verify(
            _ctx(case, params=wrong_prefix)
        )


def test_delimited_secret_inside_the_webhook_segment_authenticates():
    case = _valid_case("affinity_trigger", path_mode="prefix")
    without_prefix = {
        key: value for key, value in case.params.items() if key != "path_prefix"
    }
    get_secret_url_trigger("affinity_trigger").verify(
        _ctx(case, params=without_prefix)
    )

    # A bare substring without a delimiter boundary must not authenticate.
    secret = str(case.params["path_secret"])
    glued = _with_path(case, f"affinity{secret}suffix")
    glued_params = {
        key: value for key, value in glued.params.items() if key != "path_prefix"
    }
    with pytest.raises(SecretUrlVerificationError):
        get_secret_url_trigger("affinity_trigger").verify(
            _ctx(glued, params=glued_params)
        )


def test_secret_only_in_the_query_string_is_not_path_authentication():
    case = _valid_case("eventbrite_trigger", path_mode="exact")
    secret = str(case.params["path_secret"])
    path = f"eventbrite-hook-{hashlib.sha256(b'hook').hexdigest()[:24]}"
    case = _with_path(case, path)
    case = replace(
        case,
        url=f"https://flowsmith.test/api/webhooks/{path}?path_secret={secret}",
    )
    with pytest.raises(SecretUrlVerificationError):
        get_secret_url_trigger("eventbrite_trigger").verify(_ctx(case))


def test_configured_query_token_authenticates():
    spec = get_secret_url_trigger("eventbrite_trigger")
    case = _valid_case(
        "eventbrite_trigger", token_kind="query", token_name="token"
    )
    spec.verify(_ctx(case))

    wrong = replace(case, query={"token": "wrong-token"})
    with pytest.raises(SecretUrlVerificationError):
        spec.verify(_ctx(wrong))

    unconfigured = replace(
        case,
        params={
            key: value
            for key, value in case.params.items()
            if key != "secret_param"
        },
    )
    with pytest.raises(SecretUrlVerificationError):
        spec.verify(_ctx(unconfigured))


def test_explicit_secret_query_param_alias_authenticates():
    case = _valid_case(
        "eventbrite_trigger", token_kind="query", token_name="token"
    )
    params = {
        key: value for key, value in case.params.items() if key != "secret_param"
    }
    params["secret_query_param"] = "token"
    get_secret_url_trigger("eventbrite_trigger").verify(
        _ctx(case, params=params)
    )


def test_configured_header_token_authenticates():
    spec = get_secret_url_trigger("pushcut_trigger")
    case = _valid_case(
        "pushcut_trigger", token_kind="header", token_name="x-webhook-secret"
    )
    spec.verify(_ctx(case))

    wrong = replace(case, headers={"x-webhook-secret": "wrong-token"})
    with pytest.raises(SecretUrlVerificationError):
        spec.verify(_ctx(wrong))

    unconfigured = replace(
        case,
        params={
            key: value
            for key, value in case.params.items()
            if key != "secret_header"
        },
    )
    with pytest.raises(SecretUrlVerificationError):
        spec.verify(_ctx(unconfigured))


def test_legacy_secret_parameter_is_accepted_as_an_alias():
    case = _valid_case("the_hive_trigger", path_mode="exact")
    legacy = {
        key: value
        for key, value in case.params.items()
        if key != "path_secret"
    }
    legacy["secret"] = _secret("the_hive")
    get_secret_url_trigger("the_hive_trigger").verify(
        _ctx(case, params=legacy)
    )


def test_invalid_token_names_are_rejected():
    case = _valid_case("affinity_trigger")
    bad_query = {**case.params, "secret_param": "bad name"}
    with pytest.raises(SecretUrlVerificationError):
        get_secret_url_trigger("affinity_trigger").verify(
            _ctx(case, params=bad_query)
        )

    bad_header = {**case.params, "secret_header": "x-secret\r\ninjected"}
    with pytest.raises(SecretUrlVerificationError):
        get_secret_url_trigger("affinity_trigger").verify(
            _ctx(case, params=bad_header)
        )


def test_non_post_delivery_is_rejected():
    case = _valid_case("affinity_trigger")
    with pytest.raises(SecretUrlVerificationError):
        get_secret_url_trigger("affinity_trigger").verify(_ctx(case, method="GET"))


def test_missing_request_path_fails_closed():
    case = _valid_case("affinity_trigger")
    params = {key: value for key, value in case.params.items() if key != "path"}
    with pytest.raises(SecretUrlVerificationError):
        get_secret_url_trigger("affinity_trigger").verify(
            _ctx(case, params=params, url="")
        )


# ---------------------------------------------------------------------------
# No execution on auth failure
# ---------------------------------------------------------------------------


def test_auth_failure_never_reaches_execution():
    executions: list[str] = []

    def receive(node_type: str, ctx: SecretUrlTriggerContext) -> str:
        result = handle_secret_url_trigger(node_type, ctx)
        executions.append(result.delivery_key)
        return result.delivery_key

    case = _valid_case("jot_form_trigger")
    for bad in (
        _ctx(_wrong_path_case(case)),
        _ctx(_missing_secret_case(case)),
        _ctx(_weak_secret_case(case, "too-short")),
    ):
        with pytest.raises(SecretUrlVerificationError):
            receive("jot_form_trigger", bad)

    assert executions == []
    receive("jot_form_trigger", _ctx(case))
    assert len(executions) == 1


def test_unknown_and_foreign_keys_are_rejected():
    case = _valid_case("affinity_trigger")
    for node_type in ("not_a_trigger", "trello_trigger", "get_response_trigger"):
        with pytest.raises(SecretUrlVerificationError):
            handle_secret_url_trigger(node_type, _ctx(case))
        assert get_secret_url_trigger(node_type) is None
        assert (
            secret_url_trigger_delivery_key(node_type, {}, b"{}", {}) is None
        )


# ---------------------------------------------------------------------------
# Constant-time comparisons
# ---------------------------------------------------------------------------


def test_path_and_token_comparisons_use_constant_time(monkeypatch):
    calls: list[tuple[str, str]] = []
    real = secret_url_module._constant_time

    def recording(value: str, expected: str) -> bool:
        calls.append((value, expected))
        return real(value, expected)

    monkeypatch.setattr(secret_url_module, "_constant_time", recording)

    spec = get_secret_url_trigger("affinity_trigger")
    spec.verify(_ctx(_valid_case("affinity_trigger")))
    assert calls

    calls.clear()
    with pytest.raises(SecretUrlVerificationError):
        spec.verify(_ctx(_wrong_path_case(_valid_case("affinity_trigger"))))
    assert calls

    calls.clear()
    token_case = _valid_case(
        "affinity_trigger", token_kind="query", token_name="token"
    )
    spec.verify(_ctx(token_case))
    assert calls


# ---------------------------------------------------------------------------
# Event ids and idempotency
# ---------------------------------------------------------------------------


def test_event_ids_are_extracted_where_possible():
    expected_fragments = {
        "affinity_trigger": "entity:person:123:create",
        "emelia_trigger": "event:contact.created:evt_1",
        "eventbrite_trigger": "resource:orders:987654321:order.placed",
        "jot_form_trigger": "submission:form_1:sub_1",
        "lone_scale_trigger": "event:contact.created:ls_1",
        "pushcut_trigger": "event:notification:pc_1",
        "the_hive_project_trigger": "object:case:obj_1:Creation",
        "the_hive_trigger": "object:case:obj_1:Creation",
    }
    for node_type, fragment in expected_fragments.items():
        case = _valid_case(node_type)
        key = secret_url_trigger_delivery_key(
            node_type, case.headers, case.body, case.params
        )
        assert key is not None
        assert key.startswith(f"secret_url:{node_type}:")
        assert fragment in key, (node_type, key)


def test_event_id_falls_back_to_a_body_hash():
    case = replace(
        _valid_case("emelia_trigger"),
        body=_json_bytes({"message": "no stable identifiers"}),
    )
    key = secret_url_trigger_delivery_key(
        "emelia_trigger", case.headers, case.body, case.params
    )
    assert key is not None
    assert key.startswith("secret_url:emelia_trigger:body-sha256:")

    other = secret_url_trigger_delivery_key(
        "emelia_trigger", {}, _json_bytes({"message": "different body"}), {}
    )
    assert other != key


def test_delivery_keys_are_stable_and_bounded():
    for node_type in SECRET_URL_TRIGGER_KEYS:
        case = _valid_case(node_type)
        first = secret_url_trigger_delivery_key(
            node_type, case.headers, case.body, case.params
        )
        second = secret_url_trigger_delivery_key(
            node_type, case.headers, case.body, case.params
        )
        assert first is not None
        assert first == second
        assert first.startswith(f"secret_url:{node_type}:")
        assert len(first) <= 128


def test_duplicate_deliveries_share_a_key_and_distinct_bodies_do_not():
    case = _valid_case("the_hive_trigger")
    first = handle_secret_url_trigger("the_hive_trigger", _ctx(case))
    second = handle_secret_url_trigger("the_hive_trigger", _ctx(case))
    assert first.delivery_key == second.delivery_key
    assert first.challenge is None
    assert first.is_challenge is False

    changed = replace(
        case,
        body=_json_bytes(
            {
                "objectType": "case",
                "objectId": "obj_1",
                "operation": "Update",
            }
        ),
    )
    third = handle_secret_url_trigger("the_hive_trigger", _ctx(changed))
    assert third.delivery_key != first.delivery_key


# ---------------------------------------------------------------------------
# Runtime adapter compatibility
# ---------------------------------------------------------------------------


def test_native_spec_adapter_matches_the_catalog():
    adapted = secret_url_trigger_native_specs()
    assert set(adapted) == set(IMPLEMENTED_SECRET_URL_TRIGGERS)

    for node_type, native in adapted.items():
        spec = IMPLEMENTED_SECRET_URL_TRIGGERS[node_type]
        assert native.node_type == node_type
        assert native.class_name == spec.class_name
        assert native.signature_scheme == spec.auth_scheme
        assert native.verifier is spec.verifier
        assert native.event_id is spec.event_id
        assert native.challenge is None


def test_verifiers_accept_the_native_verification_context():
    from app.triggers.native_providers import build_verification_context

    for node_type in SECRET_URL_TRIGGER_KEYS:
        case = _valid_case(node_type)
        native_ctx = build_verification_context(
            raw_body=case.body,
            headers=case.headers,
            method="POST",
            url=case.url,
            query=case.query,
            params=case.params,
            now=1_800_000_000.0,
        )
        IMPLEMENTED_SECRET_URL_TRIGGERS[node_type].verify(native_ctx)
