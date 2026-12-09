"""Tests for the Phase 44 W22 native webhook preset catalog."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import zlib
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Callable
from urllib.parse import parse_qsl, urlencode

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from app.triggers.native_webhook_presets import (
    ALL_WEBHOOK_PRESET_KEYS,
    IMPLEMENTED_WEBHOOK_PRESETS,
    PRESET_KEYS_SKIPPED_BY_NATIVE_PROVIDERS,
    UNSUPPORTED_WEBHOOK_PRESETS,
    WebhookPresetContext,
    WebhookPresetVerificationError,
    get_webhook_preset,
    handle_webhook_preset,
    webhook_preset_delivery_key,
)

NOW = 1_800_000_000.0
ISO_NOW = datetime.fromtimestamp(NOW, UTC).isoformat().replace("+00:00", "Z")
ISO_OLD = datetime.fromtimestamp(NOW - 10_000, UTC).isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# Fixtures and request builders
# ---------------------------------------------------------------------------


@dataclass
class Case:
    body: bytes
    headers: dict[str, str]
    params: dict[str, object]
    signature_header: str | None = None
    signature_body_field: str | None = None
    body_format: str = "json"


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()


def _form_bytes(value: dict[str, object]) -> bytes:
    return urlencode(value, doseq=True).encode()


def _ctx(case: Case, *, now: float = NOW, params: dict[str, object] | None = None):
    return WebhookPresetContext(
        raw_body=case.body,
        headers={key.lower(): value for key, value in case.headers.items()},
        method="POST",
        url="https://example.test/hooks/provider",
        query={},
        params=case.params if params is None else params,
        now=now,
    )


def _hex_case(
    body: bytes,
    header: str,
    secret: str,
    *,
    prefix: str = "",
    algorithm=hashlib.sha256,
    params: dict[str, object] | None = None,
    extra_headers: dict[str, str] | None = None,
    body_format: str = "json",
) -> Case:
    signature = hmac.new(secret.encode(), body, algorithm).hexdigest()
    headers = {header: prefix + signature}
    headers.update(extra_headers or {})
    return Case(
        body=body,
        headers=headers,
        params=params if params is not None else {"secret": secret},
        signature_header=header,
        body_format=body_format,
    )


def _b64_case(
    body: bytes,
    header: str,
    secret: str,
    *,
    algorithm=hashlib.sha256,
    params: dict[str, object] | None = None,
    extra_headers: dict[str, str] | None = None,
    body_format: str = "json",
) -> Case:
    signature = base64.b64encode(hmac.new(secret.encode(), body, algorithm).digest()).decode()
    headers = {header: signature}
    headers.update(extra_headers or {})
    return Case(
        body=body,
        headers=headers,
        params=params if params is not None else {"secret": secret},
        signature_header=header,
        body_format=body_format,
    )


_PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_PUBLIC_PEM = (
    _PRIVATE_KEY.public_key()
    .public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    .decode()
)


def _rsa_sign(material: bytes) -> str:
    return base64.b64encode(_PRIVATE_KEY.sign(material, padding.PKCS1v15(), hashes.SHA256())).decode()


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


# ---------------------------------------------------------------------------
# Per-provider valid cases
# ---------------------------------------------------------------------------


def _case_asana() -> Case:
    body = _json_bytes({"events": [{"gid": "evt_1", "action": "changed", "resource": {"gid": "t1"}}]})
    return _hex_case(body, "x-hook-signature", "asana-secret")


def _sns_canonical(data: dict[str, object]) -> bytes:
    if data["Type"] == "Notification":
        keys = ("Message", "MessageId", "Subject", "Timestamp", "TopicArn", "Type")
    else:
        keys = (
            "Message",
            "MessageId",
            "SubscribeURL",
            "Timestamp",
            "Token",
            "TopicArn",
            "Type",
        )
    parts: list[str] = []
    for key in keys:
        if key in data and data[key] is not None:
            parts.append(key)
            parts.append(str(data[key]))
    return ("\n".join(parts) + "\n").encode()


def _case_sns(*, timestamp: str = ISO_NOW, confirmation: bool = False) -> Case:
    data: dict[str, object] = {
        "Type": "SubscriptionConfirmation" if confirmation else "Notification",
        "MessageId": "sns-message-1",
        "TopicArn": "arn:aws:sns:us-east-1:123456789012:flowsmith",
        "Message": "hello",
        "Timestamp": timestamp,
        "SignatureVersion": "2",
        "SigningCertURL": "https://sns.us-east-1.amazonaws.com/cert.pem",
    }
    if confirmation:
        data["SubscribeURL"] = "https://sns.us-east-1.amazonaws.com/?Action=ConfirmSubscription&Token=t"
        data["Token"] = "token-1"
    else:
        data["Subject"] = "subject"
    data["Signature"] = _rsa_sign(_sns_canonical(data))
    body = _json_bytes(data)
    return Case(
        body=body,
        headers={"x-amz-sns-message-id": "sns-message-1"},
        params={
            "topic_arn": "arn:aws:sns:us-east-1:123456789012:flowsmith",
            "signing_certificate_pem": _PUBLIC_PEM,
        },
        signature_body_field="Signature",
    )


def _case_databricks() -> Case:
    body = _json_bytes(
        {
            "event": "MODEL_VERSION_TRANSITIONED_STAGE",
            "webhook_id": "dbx-wh-1",
            "event_timestamp": int(NOW * 1000),
            "model_name": "model",
            "version": "8",
        }
    )
    return _hex_case(body, "x-databricks-signature", "databricks-secret")


def _case_jira() -> Case:
    body = _json_bytes({"webhookEvent": "jira:issue_created", "timestamp": int(NOW * 1000)})
    return _hex_case(
        body,
        "x-hub-signature",
        "jira-secret",
        prefix="sha256=",
        extra_headers={"x-atlassian-webhook-identifier": "jira-delivery-1"},
    )


def _case_netlify() -> Case:
    body = _json_bytes({"id": "deploy-1", "state": "ready"})
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "iss": "netlify",
        "sha256": hashlib.sha256(body).hexdigest(),
    }
    signing_input = (f"{_b64url(_json_bytes(header))}.{_b64url(_json_bytes(payload))}").encode()
    signature = _b64url(hmac.new(b"netlify-secret", signing_input, hashlib.sha256).digest())
    return Case(
        body=body,
        headers={"x-webhook-signature": f"{signing_input.decode()}.{signature}"},
        params={"secret": "netlify-secret"},
        signature_header="x-webhook-signature",
    )


def _case_paypal(*, timestamp: str = ISO_NOW) -> Case:
    body = _json_bytes({"id": "WH-EVENT-1", "event_type": "PAYMENT.CAPTURE.COMPLETED"})
    checksum = zlib.crc32(body) & 0xFFFFFFFF
    material = f"tx-1|{timestamp}|WH-1|{checksum}".encode()
    signature = _rsa_sign(material)
    return Case(
        body=body,
        headers={
            "paypal-transmission-id": "tx-1",
            "paypal-transmission-time": timestamp,
            "paypal-transmission-sig": signature,
            "paypal-auth-algo": "SHA256withRSA",
            "paypal-cert-url": "https://api.paypal.com/v1/notifications/certs/cert.pem",
        },
        params={"webhook_id": "WH-1", "certificate_pem": _PUBLIC_PEM},
        signature_header="paypal-transmission-sig",
    )


def _case_venafi(*, timestamp: int = int(NOW)) -> Case:
    body = _json_bytes({"events": [{"eventName": "certificateExpiring", "message": "expires"}]})
    digest = hmac.new(b"venafi-secret", body, hashlib.sha256).digest()
    token = base64.urlsafe_b64encode(f"t:{timestamp},s:".encode() + digest).decode()
    return Case(
        body=body,
        headers={"vaas-signature": token},
        params={"secret": "venafi-secret"},
        signature_header="vaas-signature",
    )


def _case_webflow(*, timestamp_ms: int = int(NOW * 1000)) -> Case:
    body = _json_bytes({"triggerType": "form_submission", "payload": {"id": "sub_1"}})
    material = f"{timestamp_ms}:".encode() + body
    signature = hmac.new(b"webflow-secret", material, hashlib.sha256).hexdigest()
    return Case(
        body=body,
        headers={
            "x-webflow-timestamp": str(timestamp_ms),
            "x-webflow-signature": signature,
        },
        params={"secret": "webflow-secret"},
        signature_header="x-webflow-signature",
    )


def _case_wise() -> Case:
    body = _json_bytes({"event_type": "balances#update", "sent_at": ISO_NOW, "subscription_id": "s1"})
    return Case(
        body=body,
        headers={
            "x-signature-sha256": _rsa_sign(body),
            "x-delivery-id": "wise-delivery-1",
        },
        params={"public_key_pem": _PUBLIC_PEM},
        signature_header="x-signature-sha256",
    )


def _case_active_campaign() -> Case:
    body = _form_bytes({"type": "subscribe", "contact[id]": "1", "date_time": ISO_NOW})
    return _hex_case(
        body,
        "x-ac-signature",
        "ac-secret",
        params={"secret": "ac-secret", "signature_header": "x-ac-signature"},
        body_format="form",
    )


def _case_acuity() -> Case:
    body = _form_bytes({"action": "scheduled", "id": "1", "calendarID": "2", "appointmentTypeID": "3"})
    return _b64_case(body, "x-acuity-signature", "acuity-key", body_format="form")


def _case_bitbucket() -> Case:
    body = _json_bytes({"repository": {"full_name": "o/r"}})
    return _hex_case(
        body,
        "x-hub-signature",
        "bitbucket-secret",
        prefix="sha256=",
        extra_headers={"x-request-uuid": "bb-delivery-1"},
    )


def _case_brevo() -> Case:
    body = _json_bytes({"id": 1, "event": "sent"})
    return Case(
        body=body,
        headers={"authorization": "Bearer brevo-token"},
        params={"auth_token": "brevo-token"},
        signature_header="authorization",
    )


def _case_cal() -> Case:
    body = _json_bytes({"triggerEvent": "BOOKING_CREATED", "payload": {"uid": "uid1"}})
    return _hex_case(body, "x-cal-signature-256", "cal-secret")


def _case_chargebee() -> Case:
    body = _json_bytes({"id": "ev_1", "event_type": "subscription_activated"})
    token = base64.b64encode(b"user:pass").decode()
    return Case(
        body=body,
        headers={"authorization": f"Basic {token}"},
        params={"username": "user", "password": "pass"},
        signature_header="authorization",
    )


def _case_webex(*, timestamp: str = ISO_NOW) -> Case:
    body = _json_bytes(
        {
            "id": "evt_1",
            "resource": "messages",
            "event": "created",
            "timestamp": timestamp,
            "data": {"id": "msg_1"},
        }
    )
    signature = hmac.new(b"webex-secret", body, hashlib.sha1).hexdigest()
    return Case(
        body=body,
        headers={"x-spark-signature": signature},
        params={"secret": "webex-secret"},
        signature_header="x-spark-signature",
    )


def _case_clickup() -> Case:
    body = _json_bytes(
        {
            "webhook_id": "wh_1",
            "event": "taskCreated",
            "task_id": "task_1",
            "history_items": [{"id": "h_1"}],
        }
    )
    return _hex_case(body, "x-signature", "clickup-secret")


def _case_customer_io(*, timestamp: int = int(NOW)) -> Case:
    body = _json_bytes({"event_id": "evt_1", "metric": "sent"})
    material = f"v0:{timestamp}:".encode() + body
    signature = hmac.new(b"cio-secret", material, hashlib.sha256).hexdigest()
    return Case(
        body=body,
        headers={
            "x-cio-timestamp": str(timestamp),
            "x-cio-signature": signature,
        },
        params={"secret": "cio-secret"},
        signature_header="x-cio-signature",
    )


def _case_figma() -> Case:
    body = _json_bytes(
        {
            "event_type": "FILE_UPDATE",
            "passcode": "figma-pass",
            "webhook_id": "wh",
            "timestamp": ISO_NOW,
            "file_key": "fk",
        }
    )
    return Case(
        body=body,
        headers={},
        params={"passcode": "figma-pass"},
        signature_body_field="passcode",
    )


def _case_gumroad(*, timestamp: int = int(NOW)) -> Case:
    body = _form_bytes({"sale_id": "sale_1", "resource_name": "sale"})
    material = f"{timestamp}.".encode() + body
    signature = hmac.new(b"gumroad-secret", material, hashlib.sha256).hexdigest()
    return Case(
        body=body,
        headers={"x-gumroad-signature": f"t={timestamp},v1={signature}"},
        params={"secret": "gumroad-secret"},
        signature_header="x-gumroad-signature",
        body_format="form",
    )


def _case_help_scout() -> Case:
    body = _json_bytes({"id": 123, "conversation": {"id": 456}})
    return _b64_case(
        body,
        "x-helpscout-signature",
        "hs-secret",
        algorithm=hashlib.sha1,
        extra_headers={"x-helpscout-event": "convo.created"},
    )


def _case_lemlist() -> Case:
    body = _json_bytes({"_id": "act_1", "type": "emailsSent", "secret": "lemlist-secret"})
    return Case(
        body=body,
        headers={},
        params={"secret": "lemlist-secret"},
        signature_body_field="secret",
    )


def _case_linear(*, timestamp_ms: int = int(NOW * 1000)) -> Case:
    body = _json_bytes(
        {
            "action": "create",
            "type": "Issue",
            "webhookTimestamp": timestamp_ms,
            "data": {"id": "iss_1"},
        }
    )
    return _hex_case(
        body,
        "linear-signature",
        "linear-secret",
        extra_headers={"linear-delivery": "lin-delivery-1"},
    )


def _case_mailchimp(*, timestamp: int = int(NOW)) -> Case:
    body = _form_bytes(
        {
            "type": "subscribe",
            "data[id]": "1",
            "data[email]": "a@example.com",
            "data[list_id]": "l1",
        }
    )
    material = f"{timestamp}.".encode() + body
    signature = hmac.new(b"mailchimp-secret", material, hashlib.sha256).hexdigest()
    return Case(
        body=body,
        headers={"x-mailchimp-signature": f"t={timestamp},v1={signature}"},
        params={"secret": "mailchimp-secret"},
        signature_header="x-mailchimp-signature",
        body_format="form",
    )


def _case_mailer_lite() -> Case:
    body = _json_bytes({"event": "subscriber.created", "data": {"id": "sub_1"}})
    return _hex_case(body, "signature", "ml-secret")


def _case_notion() -> Case:
    body = _json_bytes({"id": "evt_1", "type": "page.content_updated", "timestamp": ISO_NOW})
    return _hex_case(body, "x-notion-signature", "notion-token", prefix="sha256=")


def _case_onfleet() -> Case:
    secret_hex = "6f6e666c6565742d746573742d7365637265742d6b6579"
    body = _json_bytes(
        {
            "triggerId": 6,
            "triggerName": "taskCreated",
            "taskId": "task_1",
            "time": int(NOW * 1000),
        }
    )
    signature = hmac.new(bytes.fromhex(secret_hex), body, hashlib.sha512).hexdigest()
    return Case(
        body=body,
        headers={"x-onfleet-signature": signature},
        params={"secret": secret_hex},
        signature_header="x-onfleet-signature",
    )


def _case_pipedrive() -> Case:
    body = _json_bytes(
        {
            "meta": {"webhook_id": 1, "id": 2, "timestamp": int(NOW)},
            "data": {"id": 3},
        }
    )
    token = base64.b64encode(b"pd-user:pd-pass").decode()
    return Case(
        body=body,
        headers={"authorization": f"Basic {token}"},
        params={"username": "pd-user", "password": "pd-pass"},
        signature_header="authorization",
    )


def _case_postmark() -> Case:
    body = _json_bytes({"MessageID": "msg-1", "RecordType": "Delivery", "ReceivedAt": ISO_NOW})
    token = base64.b64encode(b"pm-user:pm-pass").decode()
    return Case(
        body=body,
        headers={"authorization": f"Basic {token}"},
        params={"username": "pm-user", "password": "pm-pass"},
        signature_header="authorization",
    )


def _case_seatable() -> Case:
    body = _json_bytes({"event": "update", "data": {"row_id": "r1", "op_time": NOW}})
    return _hex_case(body, "x-seatable-signature", "seatable-secret", prefix="sha256=")


def _case_toggl(*, timestamp: str = ISO_NOW) -> Case:
    body = _json_bytes({"event_id": 1, "timestamp": timestamp, "payload": "ping"})
    return _hex_case(
        body,
        "x-webhook-signature-256",
        "toggl-secret",
        prefix="sha256=",
    )


def _case_woo() -> Case:
    body = _json_bytes({"id": 1, "status": "processing"})
    return _b64_case(
        body,
        "x-wc-webhook-signature",
        "woo-secret",
        extra_headers={
            "x-wc-webhook-delivery-id": "woo-delivery-1",
            "x-wc-webhook-topic": "order.updated",
        },
    )


def _case_workable() -> Case:
    body = _json_bytes({"event_type": "candidate_created", "id": "c1", "fired_at": ISO_NOW})
    return _hex_case(body, "x-workable-signature", "workable-token")


def _case_zendesk(*, timestamp: str = ISO_NOW) -> Case:
    body = _json_bytes({"id": "evt_1", "type": "zen:event-type:ticket.created"})
    material = timestamp.encode() + body
    signature = base64.b64encode(hmac.new(b"zendesk-secret", material, hashlib.sha256).digest()).decode()
    return Case(
        body=body,
        headers={
            "x-zendesk-webhook-signature": signature,
            "x-zendesk-webhook-signature-timestamp": timestamp,
            "x-zendesk-webhook-invocation-id": "zd-inv-1",
        },
        params={"secret": "zendesk-secret"},
        signature_header="x-zendesk-webhook-signature",
    )


VALID_CASES: dict[str, Callable[[], Case]] = {
    "asana_trigger": _case_asana,
    "aws_sns_trigger": _case_sns,
    "databricks_trigger": _case_databricks,
    "jira_trigger": _case_jira,
    "netlify_trigger": _case_netlify,
    "pay_pal_trigger": _case_paypal,
    "venafi_tls_protect_cloud_trigger": _case_venafi,
    "webflow_trigger": _case_webflow,
    "wise_trigger": _case_wise,
    "active_campaign_trigger": _case_active_campaign,
    "acuity_scheduling_trigger": _case_acuity,
    "bitbucket_trigger": _case_bitbucket,
    "brevo_trigger": _case_brevo,
    "cal_trigger": _case_cal,
    "chargebee_trigger": _case_chargebee,
    "cisco_webex_trigger": _case_webex,
    "click_up_trigger": _case_clickup,
    "customer_io_trigger": _case_customer_io,
    "figma_trigger": _case_figma,
    "gumroad_trigger": _case_gumroad,
    "help_scout_trigger": _case_help_scout,
    "lemlist_trigger": _case_lemlist,
    "linear_trigger": _case_linear,
    "mailchimp_trigger": _case_mailchimp,
    "mailer_lite_trigger": _case_mailer_lite,
    "notion_trigger": _case_notion,
    "onfleet_trigger": _case_onfleet,
    "pipedrive_trigger": _case_pipedrive,
    "postmark_trigger": _case_postmark,
    "sea_table_trigger": _case_seatable,
    "toggl_trigger": _case_toggl,
    "woo_commerce_trigger": _case_woo,
    "workable_trigger": _case_workable,
    "zendesk_trigger": _case_zendesk,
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
    if case.signature_header:
        headers[case.signature_header] = "x"
    elif case.signature_body_field:
        body = _mutate_body_field(case, case.signature_body_field, "wrong")
    return replace(case, headers=headers, body=body)


def _missing_case(case: Case) -> Case:
    headers = dict(case.headers)
    body = case.body
    if case.signature_header:
        headers.pop(case.signature_header, None)
    elif case.signature_body_field:
        body = _mutate_body_field(case, case.signature_body_field, None)
    return replace(case, headers=headers, body=body)


# ---------------------------------------------------------------------------
# Catalog tests
# ---------------------------------------------------------------------------


def test_catalog_partition_is_complete_and_specific():
    all_keys = set(ALL_WEBHOOK_PRESET_KEYS)
    implemented = set(IMPLEMENTED_WEBHOOK_PRESETS)
    unsupported = set(UNSUPPORTED_WEBHOOK_PRESETS)
    skipped = set(PRESET_KEYS_SKIPPED_BY_NATIVE_PROVIDERS)

    assert len(all_keys) == 60
    assert not (implemented & unsupported)
    assert not (implemented & skipped)
    assert not (unsupported & skipped)
    assert implemented | unsupported | skipped == all_keys

    for key, reason in UNSUPPORTED_WEBHOOK_PRESETS.items():
        assert key not in implemented
        assert isinstance(reason, str) and len(reason) >= 40, key
        assert "trust" not in reason.lower()

    for spec in IMPLEMENTED_WEBHOOK_PRESETS.values():
        assert spec.node_type in all_keys
        assert spec.display_name
        assert spec.category
        assert spec.description
        assert spec.signature_scheme
        assert spec.verifier is not None
        assert spec.event_id is not None
        assert spec.credentials, spec.node_type
        assert spec.docs_url.startswith("https://"), spec.node_type


def test_native_provider_overlap_is_skipped():
    for node_type in PRESET_KEYS_SKIPPED_BY_NATIVE_PROVIDERS:
        assert node_type in ALL_WEBHOOK_PRESET_KEYS
        assert node_type not in IMPLEMENTED_WEBHOOK_PRESETS
        assert node_type not in UNSUPPORTED_WEBHOOK_PRESETS


def test_valid_case_coverage_matches_implemented_presets():
    # A key implemented by native_providers.py is intentionally skipped here;
    # its local fixture may remain unused.
    assert set(IMPLEMENTED_WEBHOOK_PRESETS) <= set(VALID_CASES)


def test_unsupported_keys_have_concrete_reasons():
    assert "clockify_trigger" in UNSUPPORTED_WEBHOOK_PRESETS
    assert "JWT" in UNSUPPORTED_WEBHOOK_PRESETS["clockify_trigger"]
    assert "handshake" in UNSUPPORTED_WEBHOOK_PRESETS["strava_trigger"]
    assert "handshake" in UNSUPPORTED_WEBHOOK_PRESETS["keap_trigger"]
    assert "signature" in UNSUPPORTED_WEBHOOK_PRESETS["eventbrite_trigger"]
    assert "signature" in UNSUPPORTED_WEBHOOK_PRESETS["trello_trigger"]


def test_all_presets_accept_valid_and_reject_bad_requests():
    failures: list[str] = []
    for node_type, spec in IMPLEMENTED_WEBHOOK_PRESETS.items():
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
            except WebhookPresetVerificationError:
                pass
            except Exception as exc:  # noqa: BLE001
                failures.append(f"{node_type}: {label} raised the wrong error: {exc!r}")
            else:
                failures.append(f"{node_type}: {label} signature was accepted")

        try:
            spec.verify(_ctx(case, params={}))
        except WebhookPresetVerificationError:
            pass
        except Exception as exc:  # noqa: BLE001
            failures.append(f"{node_type}: missing credentials raised the wrong error: {exc!r}")
        else:
            failures.append(f"{node_type}: missing credentials were accepted")

    assert not failures, "\n".join(failures)


def test_verifiers_accept_native_verification_context():
    """The verifiers are duck-typed for native_providers.VerificationContext."""
    from app.triggers.native_providers import build_verification_context

    for node_type in (
        "asana_trigger",
        "aws_sns_trigger",
        "figma_trigger",
        "linear_trigger",
        "woo_commerce_trigger",
        "onfleet_trigger",
    ):
        spec = get_webhook_preset(node_type)
        assert spec is not None
        case = VALID_CASES[node_type]()
        native_ctx = build_verification_context(
            raw_body=case.body,
            headers=case.headers,
            method="POST",
            url="https://example.test/hooks/provider",
            query={},
            params=case.params,
            now=NOW,
        )
        spec.verify(native_ctx)


def test_native_runtime_adapter_kwargs():
    for spec in IMPLEMENTED_WEBHOOK_PRESETS.values():
        kwargs = spec.native_spec_kwargs()
        assert kwargs["node_type"] == spec.node_type
        assert kwargs["class_name"] == spec.class_name
        assert kwargs["verifier"] is spec.verifier
        assert kwargs["event_id"] is spec.event_id
        assert kwargs["challenge"] is spec.get_challenge
        assert kwargs["icon"] == "webhook"

    onfleet = get_webhook_preset("onfleet_trigger")
    assert onfleet is not None
    assert onfleet.get_challenge is not None
    assert onfleet.get_challenge({"check": "abc"}, {}) == "abc"


def test_bundled_wise_public_keys_are_valid_pem():
    from app.triggers.native_webhook_presets import (
        WISE_PRODUCTION_PUBLIC_KEY,
        WISE_SANDBOX_PUBLIC_KEY,
        _load_public_key,
    )

    assert _load_public_key(WISE_PRODUCTION_PUBLIC_KEY) is not None
    assert _load_public_key(WISE_SANDBOX_PUBLIC_KEY) is not None


# ---------------------------------------------------------------------------
# Replay / timestamp tests
# ---------------------------------------------------------------------------


def test_stale_timestamped_presets_are_rejected():
    stale_cases = {
        "webflow_trigger": lambda: _case_webflow(timestamp_ms=int(NOW - 10_000) * 1000),
        "linear_trigger": lambda: _case_linear(timestamp_ms=int(NOW - 10_000) * 1000),
        "customer_io_trigger": lambda: _case_customer_io(timestamp=int(NOW - 10_000)),
        "gumroad_trigger": lambda: _case_gumroad(timestamp=int(NOW - 10_000)),
        "mailchimp_trigger": lambda: _case_mailchimp(timestamp=int(NOW - 10_000)),
        "zendesk_trigger": lambda: _case_zendesk(timestamp=ISO_OLD),
        "pay_pal_trigger": lambda: _case_paypal(timestamp=ISO_OLD),
        "toggl_trigger": lambda: _case_toggl(timestamp=ISO_OLD),
        "cisco_webex_trigger": lambda: _case_webex(timestamp=ISO_OLD),
    }
    failures: list[str] = []
    for node_type, builder in stale_cases.items():
        spec = get_webhook_preset(node_type)
        assert spec is not None
        try:
            spec.verify(_ctx(builder()))
        except WebhookPresetVerificationError:
            continue
        except Exception as exc:  # noqa: BLE001
            failures.append(f"{node_type}: wrong error {exc!r}")
        else:
            failures.append(f"{node_type}: stale delivery was accepted")
    assert not failures, "\n".join(failures)


def test_sns_timestamp_check_is_opt_in():
    stale = _case_sns(timestamp=ISO_OLD)
    spec = get_webhook_preset("aws_sns_trigger")
    assert spec is not None
    # Default SNS mode does not enforce freshness because SNS retries preserve
    # the original Timestamp; the signature and MessageId are the security
    # boundary.
    spec.verify(_ctx(stale))
    stale.params = {**stale.params, "timestamp_tolerance_seconds": 300}
    with pytest.raises(WebhookPresetVerificationError):
        spec.verify(_ctx(stale))


# ---------------------------------------------------------------------------
# Event id / dedupe tests
# ---------------------------------------------------------------------------


def test_delivery_keys_are_stable_for_every_preset():
    for node_type, spec in IMPLEMENTED_WEBHOOK_PRESETS.items():
        case = VALID_CASES[node_type]()
        first = spec.delivery_key(_ctx(case))
        second = spec.delivery_key(_ctx(case))
        assert first == second
        assert first.startswith(f"preset:{node_type}:")
        assert len(first) <= 128


def test_delivery_key_uses_provider_event_ids():
    expected = {
        "asana_trigger": "event:evt_1",
        "jira_trigger": "delivery:jira-delivery-1",
        "bitbucket_trigger": "delivery:bb-delivery-1",
        "linear_trigger": "delivery:lin-delivery-1",
        "wise_trigger": "delivery:wise-delivery-1",
        "zendesk_trigger": "invocation:zd-inv-1",
        "woo_commerce_trigger": "delivery:woo-delivery-1:order.updated",
        "netlify_trigger": "event:deploy-1",
        "pay_pal_trigger": "event:WH-EVENT-1",
        "acuity_scheduling_trigger": "scheduled:1",
        "gumroad_trigger": "sale_1:sale",
    }
    for node_type, fragment in expected.items():
        if node_type not in IMPLEMENTED_WEBHOOK_PRESETS:
            continue
        case = VALID_CASES[node_type]()
        key = webhook_preset_delivery_key(node_type, case.headers, case.body, case.params)
        assert key is not None
        assert fragment in key, (node_type, key)


def test_delivery_key_falls_back_to_body_hash():
    case = _case_venafi()
    key = webhook_preset_delivery_key(
        "venafi_tls_protect_cloud_trigger",
        case.headers,
        case.body,
        case.params,
    )
    assert key is not None
    assert "body-sha256:" in key
    assert webhook_preset_delivery_key("affinity_trigger", {}, b"", {}) is None


def test_duplicate_event_id_produces_same_dedupe_key():
    case = _case_jira()
    first = webhook_preset_delivery_key("jira_trigger", case.headers, case.body, case.params)
    second = webhook_preset_delivery_key("jira_trigger", case.headers, case.body, case.params)
    assert first == second
    other = _case_jira()
    other.headers["x-atlassian-webhook-identifier"] = "jira-delivery-2"
    third = webhook_preset_delivery_key("jira_trigger", other.headers, other.body, other.params)
    assert third != first


# ---------------------------------------------------------------------------
# Challenge / handshake tests
# ---------------------------------------------------------------------------


def test_asana_handshake_echoes_and_stores_secret():
    case = Case(
        body=b"",
        headers={"x-hook-secret": "asana-handshake-secret"},
        params={},
    )
    result = handle_webhook_preset("asana_trigger", _ctx(case))
    assert result.is_challenge
    assert result.challenge is not None
    assert result.challenge.status_code == 200
    assert result.challenge.headers["X-Hook-Secret"] == "asana-handshake-secret"
    assert result.challenge.store_secret == "asana-handshake-secret"
    assert result.delivery_key is None


def test_asana_handshake_does_not_overwrite_configured_secret():
    case = Case(
        body=b"",
        headers={"x-hook-secret": "asana-handshake-secret"},
        params={"secret": "already-configured"},
    )
    result = handle_webhook_preset("asana_trigger", _ctx(case))
    assert result.challenge is not None
    assert result.challenge.store_secret is None


def test_notion_handshake_stores_verification_token():
    case = Case(
        body=_json_bytes({"verification_token": "secret_notion_token"}),
        headers={},
        params={},
    )
    result = handle_webhook_preset("notion_trigger", _ctx(case))
    assert result.is_challenge
    assert result.challenge is not None
    assert result.challenge.store_secret == "secret_notion_token"

    configured = handle_webhook_preset(
        "notion_trigger",
        _ctx(replace(case, params={"secret": "already-configured"})),
    )
    assert configured.challenge is not None
    assert configured.challenge.store_secret is None


def test_onfleet_get_validation_echoes_check_value():
    case = Case(body=b"", headers={}, params={})
    ctx = WebhookPresetContext(
        raw_body=b"",
        headers={},
        method="GET",
        query={"check": "onfleet-check-123"},
        params={},
        now=NOW,
    )
    result = handle_webhook_preset("onfleet_trigger", ctx)
    assert result.is_challenge
    assert result.challenge is not None
    assert result.challenge.body == "onfleet-check-123"
    assert result.challenge.status_code == 200


def test_sns_subscription_confirmation_returns_action_url():
    case = _case_sns(confirmation=True)
    result = handle_webhook_preset("aws_sns_trigger", _ctx(case))
    assert result.is_challenge
    assert result.challenge is not None
    assert result.challenge.action_url is not None
    assert result.challenge.action_url.startswith("https://sns.us-east-1.amazonaws.com/")


def test_woocommerce_activation_ping_is_acknowledged_without_execution():
    case = Case(
        body=_form_bytes({"webhook_id": "42"}),
        headers={},
        params={"secret": "woo-secret"},
        body_format="form",
    )
    result = handle_webhook_preset("woo_commerce_trigger", _ctx(case))
    assert result.is_challenge
    assert result.challenge is not None
    assert result.challenge.status_code == 200
    assert result.delivery_key is None


def test_toggl_validation_code_is_echoed():
    body = _json_bytes({"event_id": 1, "timestamp": ISO_NOW, "validation_code": "toggl-code"})
    case = _hex_case(body, "x-webhook-signature-256", "toggl-secret", prefix="sha256=")
    result = handle_webhook_preset("toggl_trigger", _ctx(case))
    assert result.is_challenge
    assert result.challenge is not None
    assert json.loads(result.challenge.body) == {"validation_code": "toggl-code"}


def test_normal_delivery_returns_delivery_key_and_no_challenge():
    case = _case_jira()
    result = handle_webhook_preset("jira_trigger", _ctx(case))
    assert not result.is_challenge
    assert result.delivery_key
    assert result.delivery_key.startswith("preset:jira_trigger:")


def test_unknown_preset_is_rejected():
    with pytest.raises(WebhookPresetVerificationError):
        handle_webhook_preset(
            "not_a_trigger",
            _ctx(Case(body=b"{}", headers={}, params={})),
        )


def test_non_rsa_public_key_rejected_cleanly():
    """Passing an Ed25519 public key into RSA signature verifiers raises WebhookPresetVerificationError."""
    from cryptography.hazmat.primitives.asymmetric import ed25519
    from app.triggers.native_webhook_presets import _load_public_key

    pem = (
        ed25519.Ed25519PrivateKey.generate()
        .public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode("utf-8")
    )
    with pytest.raises(WebhookPresetVerificationError, match="RSA key"):
        _load_public_key(pem)
