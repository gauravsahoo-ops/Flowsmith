"""Tests for the Phase 45 W26 shared-secret / custom-header trigger catalog."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass, replace
from typing import Callable
from urllib.parse import parse_qsl, urlencode

import pytest

from app.triggers import native_secret_triggers as secret_module
from app.triggers.native_secret_triggers import (
    ALL_SECRET_TRIGGER_KEYS,
    IMPLEMENTED_SECRET_TRIGGERS,
    UNSUPPORTED_SECRET_TRIGGERS,
    SecretTriggerContext,
    SecretTriggerVerificationError,
    get_secret_trigger,
    handle_secret_trigger,
    secret_trigger_delivery_key,
    secret_trigger_native_specs,
)

NOW = 1_800_000_000.0
TRELLO_CALLBACK = "https://example.test/hooks/provider"


@dataclass
class Case:
    body: bytes
    headers: dict[str, str]
    params: dict[str, object]
    query: dict[str, str] | None = None
    body_format: str = "json"
    token_kind: str = "header"
    token_name: str = ""


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()


def _form_bytes(value: dict[str, object]) -> bytes:
    return urlencode(value, doseq=True).encode()


def _basic(user: str, password: str) -> str:
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    return f"Basic {token}"


def _ctx(
    case: Case,
    *,
    now: float = NOW,
    params: dict[str, object] | None = None,
    query: dict[str, str] | None = None,
    url: str = TRELLO_CALLBACK,
) -> SecretTriggerContext:
    return SecretTriggerContext(
        raw_body=case.body,
        headers={key.lower(): value for key, value in case.headers.items()},
        method="POST",
        url=url,
        query=case.query if query is None else query,
        params=case.params if params is None else params,
        now=now,
    )


# ---------------------------------------------------------------------------
# Valid request builders
# ---------------------------------------------------------------------------


def _case_autopilot() -> Case:
    return Case(
        body=_json_bytes({"event": "contactAdded", "contact": {"id": "c1"}}),
        headers={
            "authorization": _basic("ortto-user", "ortto-pass"),
            "x-request-id": "req_1",
        },
        params={"username": "ortto-user", "password": "ortto-pass"},
        token_kind="basic",
        token_name="authorization",
    )


def _case_convert_kit(*, timestamp: int | None = None, secret: str = "kit-secret") -> Case:
    timestamp = int(NOW) if timestamp is None else timestamp
    body = _json_bytes({"id": "evt_kit_1", "event": "subscriber_activate"})
    signature = hmac.new(
        secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256
    ).hexdigest()
    return Case(
        body=body,
        headers={"x-kit-signature": f"t={timestamp},v1={signature}"},
        params={"secret": secret},
        token_kind="header",
        token_name="x-kit-signature",
    )


def _case_copper(*, secret: str = "copper-secret", secret_key: str = "secret") -> Case:
    body = {
        "ids": [123],
        "type": "person",
        "event": "update",
        "timestamp": "2026-01-01T00:00:00Z",
        "secret": "copper-secret",
    }
    if secret_key != "secret":
        body.pop("secret", None)
        body[secret_key] = secret
    params: dict[str, object] = {"secret": secret}
    if secret_key != "secret":
        params["secret_key"] = secret_key
    return Case(
        body=_json_bytes(body),
        headers={},
        params=params,
        token_kind="body",
        token_name=secret_key,
    )


def _case_form_io() -> Case:
    return Case(
        body=_json_bytes(
            {
                "request": {"_id": "req_1"},
                "submission": {"_id": "sub_1", "data": {}},
                "params": {},
            }
        ),
        headers={"authorization": _basic("formio-user", "formio-pass")},
        params={"username": "formio-user", "password": "formio-pass"},
        token_kind="basic",
        token_name="authorization",
    )


def _case_formstack(*, body_format: str = "json") -> Case:
    fields = {
        "FormID": "123",
        "UniqueID": "456",
        "HandshakeKey": "fs-secret",
        "Email": {"value": "a@example.test", "field_type": "email"},
    }
    body = _form_bytes(fields) if body_format == "form" else _json_bytes(fields)
    return Case(
        body=body,
        headers={},
        params={"secret": "fs-secret"},
        body_format=body_format,
        token_kind="body",
        token_name="HandshakeKey",
    )


def _case_get_response(*, secret_param: str = "secret") -> Case:
    return Case(
        body=_json_bytes(
            {
                "type": "contact_subscribed",
                "contact": {"contactId": "c1"},
                "event": {"occurredAt": "2026-01-01T00:00:00Z"},
            }
        ),
        headers={},
        params={"secret": "gr-secret", "secret_param": secret_param},
        query={secret_param: "gr-secret"},
        token_kind="query",
        token_name=secret_param,
    )


def _case_invoice_ninja(*, header: str = "x-webhook-secret") -> Case:
    return Case(
        body=_json_bytes({"event": "invoice.created", "id": "inv_1", "data": {"id": "inv_1"}}),
        headers={header: "in-secret"},
        params={"secret": "in-secret", "secret_header": header},
        token_kind="header",
        token_name=header,
    )


def _case_ko_bo() -> Case:
    return Case(
        body=_json_bytes({"_id": 123, "_uuid": "uuid-1", "formhub": {"uuid": "form-uuid"}}),
        headers={"authorization": _basic("kobo-user", "kobo-pass")},
        params={"username": "kobo-user", "password": "kobo-pass"},
        token_kind="basic",
        token_name="authorization",
    )


def _case_mailjet() -> Case:
    return Case(
        body=_json_bytes(
            {
                "event": "open",
                "MessageID": "msg-1",
                "Message_GUID": "guid-1",
                "time": 1_700_000_000,
                "email": "a@example.test",
            }
        ),
        headers={"authorization": _basic("mj-user", "mj-pass")},
        params={"username": "mj-user", "password": "mj-pass"},
        token_kind="basic",
        token_name="authorization",
    )


def _case_mautic(*, secret: str = "mautic-secret") -> Case:
    body = _json_bytes(
        {
            "mautic.lead_post_save_new": [
                {
                    "id": 42,
                    "dateAdded": "2026-01-01T00:00:00Z",
                    "email": "a@example.test",
                }
            ]
        }
    )
    signature = base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()
    return Case(
        body=body,
        headers={"webhook-signature": signature},
        params={"secret": secret},
        token_kind="header",
        token_name="webhook-signature",
    )


def _case_survey_monkey() -> Case:
    body = _json_bytes(
        {
            "event_id": "123",
            "event_type": "response_completed",
            "object_id": "456",
            "event_datetime": "2026-01-01T00:00:00Z",
            "resources": {},
        }
    )
    signature = base64.b64encode(
        hmac.new(b"client-id&api-secret", body, hashlib.sha1).digest()
    ).decode()
    return Case(
        body=body,
        headers={"sm-signature": signature, "sm-apikey": "client-id"},
        params={"client_id": "client-id", "api_secret": "api-secret"},
        token_kind="header",
        token_name="sm-signature",
    )


def _case_taiga(*, secret: str = "taiga-secret") -> Case:
    body = _json_bytes(
        {
            "action": "create",
            "type": "story",
            "by": {"id": 1},
            "date": "2026-01-01T00:00:00Z",
            "data": {"id": 123},
            "change": {},
        }
    )
    signature = hmac.new(secret.encode(), body, hashlib.sha1).hexdigest()
    return Case(
        body=body,
        headers={"x-taiga-webhook-signature": signature},
        params={"secret": secret},
        token_kind="header",
        token_name="x-taiga-webhook-signature",
    )


def _case_trello(*, secret: str = "trello-secret", callback: str = TRELLO_CALLBACK) -> Case:
    body = _json_bytes({"action": {"id": "act_1", "type": "createCard"}, "model": {"id": "board_1"}})
    signature = base64.b64encode(
        hmac.new(secret.encode(), body + callback.encode(), hashlib.sha1).digest()
    ).decode()
    return Case(
        body=body,
        headers={"x-trello-webhook": signature},
        params={"secret": secret, "callback_url": callback},
        token_kind="header",
        token_name="x-trello-webhook",
    )


def _case_wufoo(*, body_format: str = "form") -> Case:
    fields = {
        "HandshakeKey": "wufoo-secret",
        "EntryId": "42",
        "FormId": "form1",
        "Field1": "value",
    }
    body = _form_bytes(fields) if body_format == "form" else _json_bytes(fields)
    return Case(
        body=body,
        headers={},
        params={"secret": "wufoo-secret"},
        body_format=body_format,
        token_kind="body",
        token_name="HandshakeKey",
    )


VALID_CASES: dict[str, Callable[[], Case]] = {
    "autopilot_trigger": _case_autopilot,
    "convert_kit_trigger": _case_convert_kit,
    "copper_trigger": _case_copper,
    "form_io_trigger": _case_form_io,
    "formstack_trigger": _case_formstack,
    "get_response_trigger": _case_get_response,
    "invoice_ninja_trigger": _case_invoice_ninja,
    "ko_bo_toolbox_trigger": _case_ko_bo,
    "mailjet_trigger": _case_mailjet,
    "mautic_trigger": _case_mautic,
    "survey_monkey_trigger": _case_survey_monkey,
    "taiga_trigger": _case_taiga,
    "trello_trigger": _case_trello,
    "wufoo_trigger": _case_wufoo,
}


# ---------------------------------------------------------------------------
# Mutation helpers
# ---------------------------------------------------------------------------


def _mutate_body_field(case: Case, field: str, value: object | None) -> bytes:
    if case.body_format == "form":
        fields = dict(parse_qsl(case.body.decode("utf-8"), keep_blank_values=True))
        if value is None:
            fields.pop(field, None)
        else:
            fields[field] = str(value)
        return urlencode(fields).encode()
    data = json.loads(case.body)
    if value is None:
        data.pop(field, None)
    else:
        data[field] = value
    return _json_bytes(data)


def _invalid_case(case: Case) -> Case:
    headers = dict(case.headers)
    body = case.body
    query = dict(case.query or {})
    if case.token_kind == "basic":
        headers["authorization"] = _basic("wrong-user", "wrong-password")
    elif case.token_kind == "header" and case.token_name == "x-kit-signature":
        pieces: list[str] = []
        for piece in headers[case.token_name].split(","):
            key, separator, _value = piece.strip().partition("=")
            if separator and key == "v1":
                pieces.append(f"v1={'0' * 64}")
            else:
                pieces.append(piece.strip())
        headers[case.token_name] = ",".join(pieces)
    elif case.token_kind == "header":
        headers[case.token_name] = "wrong-token"
    elif case.token_kind == "query":
        query[case.token_name] = "wrong-token"
    elif case.token_kind == "body":
        body = _mutate_body_field(case, case.token_name, "wrong-token")
    return replace(case, headers=headers, body=body, query=query)


def _missing_case(case: Case) -> Case:
    headers = dict(case.headers)
    body = case.body
    query = dict(case.query or {})
    if case.token_kind == "basic":
        headers.pop("authorization", None)
    elif case.token_kind == "header":
        headers.pop(case.token_name, None)
    elif case.token_kind == "query":
        query.pop(case.token_name, None)
    elif case.token_kind == "body":
        body = _mutate_body_field(case, case.token_name, None)
    return replace(case, headers=headers, body=body, query=query)


# ---------------------------------------------------------------------------
# Catalog tests
# ---------------------------------------------------------------------------


def test_catalog_partition_is_complete_and_specific():
    all_keys = set(ALL_SECRET_TRIGGER_KEYS)
    implemented = set(IMPLEMENTED_SECRET_TRIGGERS)
    unsupported = set(UNSUPPORTED_SECRET_TRIGGERS)

    assert len(all_keys) == 22
    assert not (implemented & unsupported)
    assert implemented | unsupported == all_keys
    assert implemented == set(VALID_CASES)

    for key, reason in UNSUPPORTED_SECRET_TRIGGERS.items():
        assert key not in implemented
        assert isinstance(reason, str) and len(reason) >= 40, key
        assert "trust" not in reason.lower(), key

    for spec in IMPLEMENTED_SECRET_TRIGGERS.values():
        assert spec.node_type in all_keys
        assert spec.display_name
        assert spec.category
        assert spec.description
        assert spec.auth_scheme
        assert spec.token_location
        assert spec.verifier is not None
        assert spec.event_id is not None
        assert spec.credentials, spec.node_type
        assert spec.docs_url.startswith("https://"), spec.node_type
        assert spec.class_name.endswith("Node")
        assert all(field.name != "endpoint_url" for field in spec.credentials)


def test_unsupported_keys_have_concrete_provider_reasons():
    assert "HMAC" in UNSUPPORTED_SECRET_TRIGGERS["affinity_trigger"]
    assert "no signature" in UNSUPPORTED_SECRET_TRIGGERS["emelia_trigger"].lower()
    assert "X-Eventbrite-Signature" in UNSUPPORTED_SECRET_TRIGGERS["eventbrite_trigger"]
    assert "no security" in UNSUPPORTED_SECRET_TRIGGERS["jot_form_trigger"].lower()
    assert "x-api-key" in UNSUPPORTED_SECRET_TRIGGERS["lone_scale_trigger"].lower()
    assert "api.pushcut.io" in UNSUPPORTED_SECRET_TRIGGERS["pushcut_trigger"]
    assert "outbound auth" in UNSUPPORTED_SECRET_TRIGGERS["the_hive_trigger"].lower()
    assert "outbound auth" in UNSUPPORTED_SECRET_TRIGGERS["the_hive_project_trigger"].lower()


def test_every_implemented_trigger_accepts_valid_rejects_invalid_and_missing():
    failures: list[str] = []
    for node_type, spec in IMPLEMENTED_SECRET_TRIGGERS.items():
        case = VALID_CASES[node_type]()
        for field in spec.credentials:
            if field.required and field.name not in case.params:
                failures.append(f"{node_type}: missing required param {field.name}")
        try:
            spec.verify(_ctx(case))
        except Exception as exc:  # noqa: BLE001 - report the actual verifier error
            failures.append(f"{node_type}: valid request rejected: {exc!r}")

        for label, mutated in (
            ("invalid", _invalid_case(case)),
            ("missing", _missing_case(case)),
        ):
            try:
                spec.verify(_ctx(mutated))
            except SecretTriggerVerificationError:
                pass
            except Exception as exc:  # noqa: BLE001
                failures.append(f"{node_type}: {label} raised the wrong error: {exc!r}")
            else:
                failures.append(f"{node_type}: {label} token was accepted")

        try:
            spec.verify(_ctx(case, params={}))
        except SecretTriggerVerificationError:
            pass
        except Exception as exc:  # noqa: BLE001
            failures.append(f"{node_type}: missing credentials raised the wrong error: {exc!r}")
        else:
            failures.append(f"{node_type}: missing credentials were accepted")

    assert not failures, "\n".join(failures)


def test_missing_configured_secret_fails_closed_even_with_a_token():
    for node_type, spec in IMPLEMENTED_SECRET_TRIGGERS.items():
        case = VALID_CASES[node_type]()
        with pytest.raises(SecretTriggerVerificationError):
            spec.verify(_ctx(case, params={}))


def test_unknown_and_unsupported_triggers_are_rejected():
    case = VALID_CASES["convert_kit_trigger"]()
    for node_type in ("affinity_trigger", "jot_form_trigger", "not_a_trigger"):
        with pytest.raises(SecretTriggerVerificationError):
            handle_secret_trigger(node_type, _ctx(case))
    assert get_secret_trigger("affinity_trigger") is None


# ---------------------------------------------------------------------------
# Constant-time behavior
# ---------------------------------------------------------------------------


def test_constant_time_helper_matches_equal_and_unequal_values():
    assert secret_module._constant_time("same-value", "same-value") is True
    assert secret_module._constant_time("same-value", "same-valuf") is False
    assert secret_module._constant_time("short", "a-much-longer-value") is False


def test_every_verifier_uses_the_constant_time_comparison(monkeypatch):
    calls: list[tuple[str, str]] = []
    real = secret_module._constant_time

    def recording(value: str, expected: str) -> bool:
        calls.append((value, expected))
        return real(value, expected)

    monkeypatch.setattr(secret_module, "_constant_time", recording)

    for node_type, spec in IMPLEMENTED_SECRET_TRIGGERS.items():
        case = VALID_CASES[node_type]()
        calls.clear()
        spec.verify(_ctx(case))
        assert calls, f"{node_type}: valid path did not use constant-time comparison"

        calls.clear()
        with pytest.raises(SecretTriggerVerificationError):
            spec.verify(_ctx(_invalid_case(case)))
        assert calls, f"{node_type}: invalid path did not use constant-time comparison"


# ---------------------------------------------------------------------------
# Event id / idempotency tests
# ---------------------------------------------------------------------------


def test_event_ids_are_extracted_where_documented():
    expected_fragments = {
        "autopilot_trigger": "request:req_1",
        "convert_kit_trigger": "event:evt_kit_1",
        "copper_trigger": "event:person:update:2026-01-01T00:00:00Z:123",
        "form_io_trigger": "submission:sub_1",
        "formstack_trigger": "submission:123:456",
        "invoice_ninja_trigger": "invoice.created:inv_1",
        "ko_bo_toolbox_trigger": "submission:uuid-1",
        "mailjet_trigger": "message:guid-1:open",
        "mautic_trigger": "mautic.lead_post_save_new:42:2026-01-01T00:00:00Z",
        "survey_monkey_trigger": "event:123:response_completed:456:2026-01-01T00:00:00Z",
        "taiga_trigger": "event:story:123:2026-01-01T00:00:00Z:create",
        "trello_trigger": "action:act_1",
        "wufoo_trigger": "entry:form1:42",
    }
    for node_type, fragment in expected_fragments.items():
        case = VALID_CASES[node_type]()
        key = secret_trigger_delivery_key(
            node_type, case.headers, case.body, case.params
        )
        assert key is not None
        assert fragment in key, (node_type, key)


def test_get_response_has_no_event_id_and_falls_back_to_body_hash():
    case = VALID_CASES["get_response_trigger"]()
    key = secret_trigger_delivery_key(
        "get_response_trigger", case.headers, case.body, case.params
    )
    assert key is not None
    assert "body-sha256:" in key


def test_delivery_keys_are_stable_and_bounded():
    for node_type, spec in IMPLEMENTED_SECRET_TRIGGERS.items():
        case = VALID_CASES[node_type]()
        first = spec.delivery_key(_ctx(case))
        second = spec.delivery_key(_ctx(case))
        assert first == second
        assert first.startswith(f"secret:{node_type}:")
        assert len(first) <= 128


def test_unsupported_trigger_has_no_delivery_key():
    assert secret_trigger_delivery_key("affinity_trigger", {}, b"{}", {}) is None


# ---------------------------------------------------------------------------
# Provider-specific contract tests
# ---------------------------------------------------------------------------


def test_kit_accepts_any_v1_candidate_during_secret_rotation():
    timestamp = int(NOW)
    body = _json_bytes({"id": "evt_kit_1"})
    old_signature = hmac.new(
        b"old-kit-secret", f"{timestamp}.".encode() + body, hashlib.sha256
    ).hexdigest()
    new_signature = hmac.new(
        b"new-kit-secret", f"{timestamp}.".encode() + body, hashlib.sha256
    ).hexdigest()
    case = Case(
        body=body,
        headers={"x-kit-signature": f"t={timestamp},v1={new_signature},v1={old_signature}"},
        params={"secret": "old-kit-secret"},
    )
    get_secret_trigger("convert_kit_trigger").verify(_ctx(case))


def test_kit_stale_timestamp_is_rejected():
    case = _case_convert_kit(timestamp=int(NOW - 10_000))
    with pytest.raises(SecretTriggerVerificationError):
        get_secret_trigger("convert_kit_trigger").verify(_ctx(case))


def test_kit_tampered_body_is_rejected():
    case = _case_convert_kit()
    tampered = replace(case, body=case.body + b" ")
    with pytest.raises(SecretTriggerVerificationError):
        get_secret_trigger("convert_kit_trigger").verify(_ctx(tampered))


def test_trello_signature_is_bound_to_the_registered_callback_url():
    case = _case_trello()
    spec = get_secret_trigger("trello_trigger")
    spec.verify(_ctx(case, url=TRELLO_CALLBACK))
    without_override = {key: value for key, value in case.params.items() if key != "callback_url"}
    with pytest.raises(SecretTriggerVerificationError):
        spec.verify(
            _ctx(
                case,
                url="https://example.test/hooks/other",
                params=without_override,
            )
        )


def test_trello_callback_url_override_is_honored():
    other_callback = "https://example.test/hooks/other"
    case = _case_trello(callback=other_callback)
    get_secret_trigger("trello_trigger").verify(
        _ctx(case, url="https://internal.test/rewritten", params=case.params)
    )


def test_get_response_accepts_a_custom_query_parameter_name():
    case = _case_get_response(secret_param="token")
    get_secret_trigger("get_response_trigger").verify(_ctx(case))

    wrong = _case_get_response(secret_param="token")
    wrong.query = {"secret": "gr-secret"}
    with pytest.raises(SecretTriggerVerificationError):
        get_secret_trigger("get_response_trigger").verify(_ctx(wrong))


def test_invoice_ninja_requires_the_configured_header_name():
    case = _case_invoice_ninja(header="x-custom-secret")
    get_secret_trigger("invoice_ninja_trigger").verify(_ctx(case))

    wrong = _case_invoice_ninja(header="x-custom-secret")
    wrong.headers = {"x-webhook-secret": "in-secret"}
    with pytest.raises(SecretTriggerVerificationError):
        get_secret_trigger("invoice_ninja_trigger").verify(_ctx(wrong))


def test_copper_accepts_a_custom_secret_field_name():
    case = _case_copper(secret="copper-secret", secret_key="auth")
    get_secret_trigger("copper_trigger").verify(_ctx(case))

    wrong = _case_copper(secret="copper-secret", secret_key="auth")
    wrong.body = _json_bytes(
        {"ids": [1], "type": "person", "event": "update", "secret": "copper-secret"}
    )
    with pytest.raises(SecretTriggerVerificationError):
        get_secret_trigger("copper_trigger").verify(_ctx(wrong))


def test_formstack_accepts_json_and_form_encoded_submissions():
    spec = get_secret_trigger("formstack_trigger")
    spec.verify(_ctx(_case_formstack(body_format="json")))
    spec.verify(_ctx(_case_formstack(body_format="form")))


def test_wufoo_accepts_form_and_json_submissions():
    spec = get_secret_trigger("wufoo_trigger")
    spec.verify(_ctx(_case_wufoo(body_format="form")))
    spec.verify(_ctx(_case_wufoo(body_format="json")))


def test_basic_auth_rejects_wrong_scheme_and_malformed_header():
    case = _case_form_io()
    spec = get_secret_trigger("form_io_trigger")

    bearer = replace(case, headers={"authorization": "Bearer formio-pass"})
    with pytest.raises(SecretTriggerVerificationError):
        spec.verify(_ctx(bearer))

    malformed = replace(case, headers={"authorization": "Basic not-base64!"})
    with pytest.raises(SecretTriggerVerificationError):
        spec.verify(_ctx(malformed))

    no_colon = replace(
        case,
        headers={"authorization": "Basic " + base64.b64encode(b"useronly").decode()},
    )
    with pytest.raises(SecretTriggerVerificationError):
        spec.verify(_ctx(no_colon))


def test_wrong_hmac_digest_with_correct_shape_is_rejected():
    case = _case_taiga()
    headers = dict(case.headers)
    headers["x-taiga-webhook-signature"] = "0" * len(headers["x-taiga-webhook-signature"])
    with pytest.raises(SecretTriggerVerificationError):
        get_secret_trigger("taiga_trigger").verify(_ctx(replace(case, headers=headers)))


def test_survey_monkey_requires_client_id_and_api_secret():
    case = _case_survey_monkey()
    spec = get_secret_trigger("survey_monkey_trigger")
    spec.verify(_ctx(case))
    for params in ({"client_id": "client-id"}, {"api_secret": "api-secret"}):
        with pytest.raises(SecretTriggerVerificationError):
            spec.verify(_ctx(case, params=params))


# ---------------------------------------------------------------------------
# Runtime adapter compatibility
# ---------------------------------------------------------------------------


def test_verifiers_accept_native_verification_context():
    from app.triggers.native_providers import build_verification_context

    for node_type in (
        "autopilot_trigger",
        "convert_kit_trigger",
        "formstack_trigger",
        "get_response_trigger",
        "survey_monkey_trigger",
        "trello_trigger",
    ):
        case = VALID_CASES[node_type]()
        spec = IMPLEMENTED_SECRET_TRIGGERS[node_type]
        native_ctx = build_verification_context(
            raw_body=case.body,
            headers=case.headers,
            method="POST",
            url=TRELLO_CALLBACK,
            query=case.query or {},
            params=case.params,
            now=NOW,
        )
        spec.verify(native_ctx)


def test_native_spec_adapter_kwargs_and_mapping():
    for spec in IMPLEMENTED_SECRET_TRIGGERS.values():
        kwargs = spec.native_spec_kwargs()
        assert kwargs["node_type"] == spec.node_type
        assert kwargs["class_name"] == spec.class_name
        assert kwargs["signature_scheme"] == spec.auth_scheme
        assert kwargs["verifier"] is spec.verifier
        assert kwargs["event_id"] is spec.event_id
        assert kwargs["challenge"] is None
        assert kwargs["icon"] == "webhook"

    adapted = secret_trigger_native_specs()
    assert set(adapted) == set(IMPLEMENTED_SECRET_TRIGGERS)
    assert adapted["trello_trigger"].verifier is get_secret_trigger("trello_trigger").verifier
