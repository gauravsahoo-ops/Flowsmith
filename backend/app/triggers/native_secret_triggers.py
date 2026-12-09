"""Native trigger presets for shared-secret and custom-header providers (Phase 45, W26).

Phase 44 covered providers whose inbound webhook is authenticated by a
provider-generated signature.  This module covers the remaining vendors whose
documented inbound authentication is instead a **shared secret/token**:

* a static token in a query parameter (GetResponse),
* a static token in a body field (Copper, Formstack, Wufoo),
* HTTP Basic credentials (Autopilot/Ortto, Form.io, KoBoToolbox, Mailjet),
* an operator-configured custom header (Invoice Ninja), or
* a documented HMAC shared secret (Kit, Mautic, SurveyMonkey, Taiga, Trello).

Each :class:`SecretTriggerSpec` binds the trigger node type and catalog
metadata to:

* the exact token location (header/query/body),
* the credential/config fields the verifier needs,
* a constant-time verifier that fails closed when the configured secret or the
  submitted token is missing, and
* a stable delivery/event id extractor where the provider documents one.

There is deliberately no ``trust_all``, ``skip_verification`` or
``endpoint_url`` path in this module.  A provider with no documented secret
contract is listed in :data:`UNSUPPORTED_SECRET_TRIGGERS` with a concrete
reason instead of being silently accepted.

Integration order for a receiver:

1. Call :func:`handle_secret_trigger` with the raw request bytes before JSON
   parsing or queueing an execution.
2. On :class:`SecretTriggerVerificationError`, answer 401 and do not execute.
3. Use ``result.delivery_key`` for idempotency.  It always falls back to a raw
   body hash when the provider has no stable event id, so a request can never
   become an unkeyed replay.

The context is duck-typed for ``app.triggers.native_providers.VerificationContext``
and ``app.triggers.native_webhook_presets.WebhookPresetContext``.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Mapping

if TYPE_CHECKING:
    from app.triggers.native_providers import NativeProviderVerificationError as _NativeVerificationError
else:
    try:  # Keep the exception catchable by the native runtime.
        from app.triggers.native_providers import (
            NativeProviderVerificationError as _NativeVerificationError,
        )
    except Exception:  # pragma: no cover - defensive during parallel workstreams
        _NativeVerificationError = ValueError
from urllib.parse import parse_qsl

__all__ = [
    "ALL_SECRET_TRIGGER_KEYS",
    "IMPLEMENTED_SECRET_TRIGGERS",
    "UNSUPPORTED_SECRET_TRIGGERS",
    "SecretCredentialField",
    "SecretTriggerContext",
    "SecretTriggerResult",
    "SecretTriggerSpec",
    "SecretTriggerVerificationError",
    "get_secret_trigger",
    "handle_secret_trigger",
    "secret_trigger_delivery_key",
    "secret_trigger_native_specs",
]


class SecretTriggerVerificationError(_NativeVerificationError):
    """A shared-secret/header trigger failed authentication or shape checks."""


# ---------------------------------------------------------------------------
# Catalog keys
# ---------------------------------------------------------------------------

ALL_SECRET_TRIGGER_KEYS: tuple[str, ...] = (
    "affinity_trigger",
    "autopilot_trigger",
    "convert_kit_trigger",
    "copper_trigger",
    "emelia_trigger",
    "eventbrite_trigger",
    "form_io_trigger",
    "formstack_trigger",
    "get_response_trigger",
    "invoice_ninja_trigger",
    "jot_form_trigger",
    "ko_bo_toolbox_trigger",
    "lone_scale_trigger",
    "mailjet_trigger",
    "mautic_trigger",
    "pushcut_trigger",
    "survey_monkey_trigger",
    "taiga_trigger",
    "the_hive_project_trigger",
    "the_hive_trigger",
    "trello_trigger",
    "wufoo_trigger",
)


# ---------------------------------------------------------------------------
# Context / result types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SecretTriggerContext:
    """Raw request data handed to a shared-secret verifier.

    ``headers`` must be lower-cased by the caller.  ``params`` are the trigger
    node parameters (including the configured expected secret), while ``query``
    contains only the request query string.
    """

    raw_body: bytes
    headers: Mapping[str, str]
    method: str = "POST"
    url: str = ""
    query: Mapping[str, str] = field(default_factory=dict)
    params: Mapping[str, Any] = field(default_factory=dict)
    now: float = field(default_factory=time.time)

    def header(self, name: str) -> str:
        return str(self.headers.get(name.lower()) or "").strip()

    def param(self, name: str) -> str:
        value = self.params.get(name)
        return str(value).strip() if value is not None else ""

    def json(self) -> Any:
        try:
            return json.loads(self.raw_body)
        except (TypeError, ValueError):
            return None

    def form(self) -> dict[str, str]:
        try:
            text = self.raw_body.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise SecretTriggerVerificationError(
                "Webhook body must be UTF-8 form data."
            ) from exc
        fields: dict[str, str] = {}
        for key, value in parse_qsl(text, keep_blank_values=True):
            fields.setdefault(key, value)
        return fields


@dataclass(frozen=True)
class SecretCredentialField:
    """A config value the verifier needs, surfaced to the node UI."""

    name: str
    label: str
    required: bool = True
    secret: bool = False
    description: str = ""


@dataclass(frozen=True)
class SecretTriggerResult:
    """Outcome of :func:`handle_secret_trigger`.

    ``challenge`` is always ``None`` (these providers use a normal POST
    delivery, not a handshake) and exists so the result is shape-compatible
    with ``WebhookPresetResult``.
    """

    spec: "SecretTriggerSpec"
    delivery_key: str | None = None
    challenge: None = None

    @property
    def is_challenge(self) -> bool:
        return False


Verifier = Callable[[SecretTriggerContext], None]
EventIdExtractor = Callable[[Mapping[str, str], bytes, Mapping[str, Any]], str | None]


@dataclass(frozen=True)
class SecretTriggerSpec:
    """Everything a receiver needs to treat a vendor alias as native."""

    node_type: str
    display_name: str
    category: str
    description: str
    auth_scheme: str
    token_location: str
    verifier: Verifier
    event_id: EventIdExtractor
    credentials: tuple[SecretCredentialField, ...] = ()
    transport: str = "json"
    default_tolerance_seconds: int = 0
    docs_url: str = ""
    icon: str = "webhook"

    @property
    def class_name(self) -> str:
        return "".join(part.capitalize() for part in self.node_type.split("_")) + "Node"

    def verify(self, ctx: SecretTriggerContext) -> None:
        self.verifier(ctx)

    def delivery_key(self, ctx: SecretTriggerContext) -> str | None:
        return secret_trigger_delivery_key(
            self.node_type, ctx.headers, ctx.raw_body, ctx.params
        )

    def native_spec_kwargs(self) -> dict[str, Any]:
        """Keyword arguments for ``NativeProviderSpec`` (native_providers.py)."""
        return {
            "node_type": self.node_type,
            "display_name": self.display_name,
            "description": self.description,
            "signature_scheme": self.auth_scheme,
            "verifier": self.verifier,
            "event_id": self.event_id,
            "challenge": None,
            "class_name": self.class_name,
            "icon": self.icon,
            "default_tolerance_seconds": self.default_tolerance_seconds,
        }


# ---------------------------------------------------------------------------
# Parsing and constant-time helpers
# ---------------------------------------------------------------------------


def _constant_time(value: str, expected: str) -> bool:
    """Compare two strings without leaking their common prefix length."""
    return hmac.compare_digest(value.encode("utf-8"), expected.encode("utf-8"))


def _json_or_none(raw: bytes) -> Any:
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


def _json_dict(ctx: SecretTriggerContext, provider: str) -> dict[str, Any]:
    data = _json_or_none(ctx.raw_body)
    if not isinstance(data, dict):
        raise SecretTriggerVerificationError(
            f"{provider} webhook body must be a JSON object."
        )
    return data


def _form_or_none(raw: bytes) -> dict[str, str] | None:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not text:
        return None
    fields: dict[str, str] = {}
    for key, value in parse_qsl(text, keep_blank_values=True):
        fields.setdefault(key, value)
    return fields


def _body_fields(ctx: SecretTriggerContext, provider: str) -> dict[str, Any]:
    """Return a JSON object or form fields, never a bare array/string."""
    data = _json_or_none(ctx.raw_body)
    if isinstance(data, dict):
        return data
    if data is not None:
        raise SecretTriggerVerificationError(
            f"{provider} webhook body must be a JSON object or form data."
        )
    fields = _form_or_none(ctx.raw_body)
    if fields is None:
        raise SecretTriggerVerificationError(
            f"{provider} webhook body must be a JSON object or form data."
        )
    return fields


def _required_header(ctx: SecretTriggerContext, name: str) -> str:
    value = ctx.header(name)
    if not value:
        raise SecretTriggerVerificationError(f"Missing {name} header.")
    return value


def _required_param(ctx: SecretTriggerContext, name: str, provider: str) -> str:
    value = ctx.param(name)
    if not value:
        raise SecretTriggerVerificationError(
            f"{provider} webhook parameter '{name}' is required."
        )
    return value


def _secret(ctx: SecretTriggerContext, provider: str) -> str:
    value = ctx.param("secret")
    if not value:
        raise SecretTriggerVerificationError(
            f"{provider} webhook secret is not configured on the trigger node."
        )
    return value


def _tolerance(ctx: SecretTriggerContext, default: int) -> int:
    raw = ctx.params.get("timestamp_tolerance_seconds")
    if raw is None or str(raw).strip() == "":
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(0, min(value, 86_400))


def _check_epoch(
    ctx: SecretTriggerContext,
    value: str | int,
    tolerance: int,
    provider: str,
) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise SecretTriggerVerificationError(
            f"Invalid {provider} webhook timestamp."
        ) from exc
    if tolerance > 0 and abs(ctx.now - parsed) > tolerance:
        raise SecretTriggerVerificationError(
            f"{provider} webhook timestamp expired (replay protection)."
        )
    return parsed


def _verify_basic_auth(ctx: SecretTriggerContext, provider: str) -> None:
    """Verify HTTP Basic credentials, comparing username and password in constant time."""
    username = _required_param(ctx, "username", provider)
    password = _required_param(ctx, "password", provider)
    provided = _required_header(ctx, "authorization")
    if not provided.lower().startswith("basic "):
        raise SecretTriggerVerificationError(
            f"Invalid {provider} webhook authorization scheme."
        )
    try:
        decoded = base64.b64decode(provided[6:].strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
        raise SecretTriggerVerificationError(
            f"Invalid {provider} webhook authorization header."
        ) from exc
    received_user, separator, received_password = decoded.partition(":")
    if not separator:
        raise SecretTriggerVerificationError(
            f"Invalid {provider} webhook authorization header."
        )
    user_ok = _constant_time(received_user, username)
    password_ok = _constant_time(received_password, password)
    if not (user_ok & password_ok):
        raise SecretTriggerVerificationError(
            f"Invalid {provider} webhook credentials."
        )


def _verify_query_secret(
    ctx: SecretTriggerContext,
    provider: str,
    *,
    default_param: str = "secret",
) -> None:
    """Verify a static token from a query parameter chosen at registration."""
    expected = _secret(ctx, provider)
    name = ctx.param("secret_param") or default_param
    provided = str(ctx.query.get(name) or "").strip()
    if not provided:
        raise SecretTriggerVerificationError(
            f"Missing {provider} webhook query token '{name}'."
        )
    if not _constant_time(provided, expected):
        raise SecretTriggerVerificationError(
            f"Invalid {provider} webhook query token."
        )


def _verify_custom_header(ctx: SecretTriggerContext, provider: str) -> None:
    """Verify a static token in an operator-configured custom header."""
    expected = _secret(ctx, provider)
    name = ctx.param("secret_header")
    if not name:
        raise SecretTriggerVerificationError(
            f"{provider} webhook header name is not configured on the trigger node."
        )
    provided = ctx.header(name)
    if not provided:
        raise SecretTriggerVerificationError(f"Missing {name} header.")
    if not _constant_time(provided, expected):
        raise SecretTriggerVerificationError(
            f"Invalid {provider} webhook header token."
        )


def _verify_body_field(
    ctx: SecretTriggerContext,
    provider: str,
    field_name: str,
) -> None:
    """Verify a static token echoed in a documented body field."""
    expected = _secret(ctx, provider)
    fields = _body_fields(ctx, provider)
    provided = fields.get(field_name)
    if provided is None or str(provided) == "":
        raise SecretTriggerVerificationError(
            f"Missing {provider} webhook {field_name} field."
        )
    if not _constant_time(str(provided), expected):
        raise SecretTriggerVerificationError(
            f"Invalid {provider} webhook {field_name} field."
        )


# ---------------------------------------------------------------------------
# Static shared-secret verifiers
# ---------------------------------------------------------------------------


def _verify_autopilot(ctx: SecretTriggerContext) -> None:
    """Autopilot/Ortto: HTTP Basic credentials configured on the Webhook action."""
    _verify_basic_auth(ctx, "Autopilot")


def _verify_copper(ctx: SecretTriggerContext) -> None:
    """Copper: user-defined secret object is echoed as top-level body fields."""
    expected = _secret(ctx, "Copper")
    key = ctx.param("secret_key") or "secret"
    data = _json_dict(ctx, "Copper")
    provided = data.get(key)
    if provided is None or str(provided) == "":
        raise SecretTriggerVerificationError(
            f"Missing Copper webhook secret field '{key}'."
        )
    if isinstance(provided, (dict, list)):
        raise SecretTriggerVerificationError(
            f"Copper webhook secret field '{key}' must be a scalar value."
        )
    if not _constant_time(str(provided), expected):
        raise SecretTriggerVerificationError("Invalid Copper webhook secret.")


def _verify_form_io(ctx: SecretTriggerContext) -> None:
    """Form.io: Basic Access Authentication configured on the Webhook action."""
    _verify_basic_auth(ctx, "Form.io")


def _verify_formstack(ctx: SecretTriggerContext) -> None:
    """Formstack: shared secret is echoed in the submission's HandshakeKey field."""
    _verify_body_field(ctx, "Formstack", "HandshakeKey")


def _verify_get_response(ctx: SecretTriggerContext) -> None:
    """GetResponse: static token appended to the registered webhook URL."""
    _verify_query_secret(ctx, "GetResponse", default_param="secret")


def _verify_invoice_ninja(ctx: SecretTriggerContext) -> None:
    """Invoice Ninja: operator-configured header/value pair on the webhook."""
    _verify_custom_header(ctx, "Invoice Ninja")


def _verify_ko_bo_toolbox(ctx: SecretTriggerContext) -> None:
    """KoBoToolbox: REST Service Basic Authentication credentials."""
    _verify_basic_auth(ctx, "KoBoToolbox")


def _verify_mailjet(ctx: SecretTriggerContext) -> None:
    """Mailjet: Basic credentials embedded in the registered webhook URL."""
    _verify_basic_auth(ctx, "Mailjet")


def _verify_wufoo(ctx: SecretTriggerContext) -> None:
    """Wufoo: shared secret is echoed in the submission's HandshakeKey field."""
    _verify_body_field(ctx, "Wufoo", "HandshakeKey")


# ---------------------------------------------------------------------------
# HMAC shared-secret verifiers
# ---------------------------------------------------------------------------


def _verify_convert_kit(ctx: SecretTriggerContext) -> None:
    """Kit/ConvertKit: X-Kit-Signature ``t=<unix>,v1=<hex>`` over ``t.body``."""
    expected = _secret(ctx, "Kit")
    provided = _required_header(ctx, "x-kit-signature")
    timestamp = ""
    candidates: list[str] = []
    for piece in provided.split(","):
        key, separator, value = piece.strip().partition("=")
        if not separator:
            continue
        if key == "t":
            timestamp = value.strip()
        elif key == "v1":
            candidate = value.strip()
            if candidate:
                candidates.append(candidate)
    if not timestamp or not candidates:
        raise SecretTriggerVerificationError(
            "Invalid X-Kit-Signature header."
        )
    _check_epoch(ctx, timestamp, _tolerance(ctx, 300), "Kit")
    material = f"{timestamp}.".encode("utf-8") + ctx.raw_body
    expected_signature = hmac.new(
        expected.encode("utf-8"), material, hashlib.sha256
    ).hexdigest()
    matched = False
    for candidate in candidates:
        # Check every candidate so secret rotation does not short-circuit.
        matched = _constant_time(candidate, expected_signature) or matched
    if not matched:
        raise SecretTriggerVerificationError("Invalid Kit webhook signature.")


def _verify_mautic(ctx: SecretTriggerContext) -> None:
    """Mautic: base64 HMAC-SHA256 over the raw body in Webhook-Signature."""
    expected = _secret(ctx, "Mautic")
    provided = _required_header(ctx, "webhook-signature")
    expected_signature = base64.b64encode(
        hmac.new(expected.encode("utf-8"), ctx.raw_body, hashlib.sha256).digest()
    ).decode("ascii")
    if not _constant_time(provided, expected_signature):
        raise SecretTriggerVerificationError("Invalid Mautic webhook signature.")


def _verify_survey_monkey(ctx: SecretTriggerContext) -> None:
    """SurveyMonkey: base64 HMAC-SHA1 keyed by ``client_id&api_secret``."""
    client_id = _required_param(ctx, "client_id", "SurveyMonkey")
    api_secret = _required_param(ctx, "api_secret", "SurveyMonkey")
    provided = _required_header(ctx, "sm-signature")
    key = f"{client_id}&{api_secret}".encode("utf-8")
    expected_signature = base64.b64encode(
        hmac.new(key, ctx.raw_body, hashlib.sha1).digest()
    ).decode("ascii")
    if not _constant_time(provided, expected_signature):
        raise SecretTriggerVerificationError(
            "Invalid SurveyMonkey webhook signature."
        )


def _verify_taiga(ctx: SecretTriggerContext) -> None:
    """Taiga: hex HMAC-SHA1 over the raw body in X-TAIGA-WEBHOOK-SIGNATURE."""
    expected = _secret(ctx, "Taiga")
    provided = _required_header(ctx, "x-taiga-webhook-signature")
    expected_signature = hmac.new(
        expected.encode("utf-8"), ctx.raw_body, hashlib.sha1
    ).hexdigest()
    if not _constant_time(provided.lower(), expected_signature):
        raise SecretTriggerVerificationError("Invalid Taiga webhook signature.")


def _verify_trello(ctx: SecretTriggerContext) -> None:
    """Trello: base64 HMAC-SHA1 over the raw body plus the registered callback URL."""
    expected = _secret(ctx, "Trello")
    provided = _required_header(ctx, "x-trello-webhook")
    callback_url = ctx.param("callback_url") or ctx.url
    if not callback_url:
        raise SecretTriggerVerificationError(
            "Trello webhook callback URL is not available for signature verification."
        )
    material = ctx.raw_body + callback_url.encode("utf-8")
    expected_signature = base64.b64encode(
        hmac.new(expected.encode("utf-8"), material, hashlib.sha1).digest()
    ).decode("ascii")
    if not _constant_time(provided, expected_signature):
        raise SecretTriggerVerificationError("Invalid Trello webhook signature.")


# ---------------------------------------------------------------------------
# Event id extractors
# ---------------------------------------------------------------------------


def _autopilot_event_id(headers, raw, params):  # noqa: ANN001
    value = str(headers.get("x-request-id") or "").strip()
    if value:
        return f"request:{value}"
    data = _json_or_none(raw)
    if isinstance(data, dict):
        for key in ("id", "event_id", "request_id"):
            if data.get(key) is not None:
                return f"event:{data[key]}"
    return None


def _convert_kit_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    for key in ("id", "event_id"):
        if data.get(key) is not None:
            return f"event:{data[key]}"
    delivery = data.get("delivery_id")
    if delivery:
        return f"delivery:{delivery}"
    return None


def _copper_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    parts: list[Any] = [data.get("type"), data.get("event"), data.get("timestamp")]
    ids = data.get("ids")
    if isinstance(ids, list):
        parts.append(",".join(str(item) for item in ids))
    if any(part not in (None, "") for part in parts):
        return "event:" + ":".join(str(part) for part in parts)
    return None


def _form_io_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    submission = data.get("submission")
    if isinstance(submission, dict):
        if submission.get("_id") is not None:
            return f"submission:{submission['_id']}"
        inner = submission.get("data")
        if isinstance(inner, dict) and inner.get("_id") is not None:
            return f"submission:{inner['_id']}"
    request = data.get("request")
    if isinstance(request, dict) and request.get("_id") is not None:
        return f"request:{request['_id']}"
    return None


def _formstack_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    fields = data if isinstance(data, dict) else _form_or_none(raw) or {}
    unique = fields.get("UniqueID")
    if unique is not None and str(unique) != "":
        form_id = fields.get("FormID")
        if form_id is not None and str(form_id) != "":
            return f"submission:{form_id}:{unique}"
        return f"submission:{unique}"
    return None


def _get_response_event_id(headers, raw, params):  # noqa: ANN001
    # GetResponse documents no stable delivery/event id; the raw body hash is
    # used by the delivery key so retries still deduplicate exactly.
    return None


def _invoice_ninja_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    event = str(data.get("event") or data.get("_webhookEvent") or "").strip()
    for key in ("id", "_id"):
        if data.get(key) is not None:
            return f"{event}:{data[key]}" if event else f"id:{data[key]}"
    inner = data.get("data")
    if isinstance(inner, dict):
        for key in ("id", "_id"):
            if inner.get(key) is not None:
                return f"{event}:{inner[key]}" if event else f"id:{inner[key]}"
    return None


def _ko_bo_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    for key in ("_uuid", "_id"):
        if data.get(key) is not None:
            return f"submission:{data[key]}"
    return None


def _mailjet_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    event = str(data.get("event") or "").strip()
    guid = data.get("Message_GUID") or data.get("MessageGUID")
    if guid:
        return f"message:{guid}:{event}"
    message_id = data.get("MessageID") or data.get("MessageId")
    if message_id is not None:
        return (
            f"message:{message_id}:{event}:"
            f"{data.get('time', '')}:{data.get('email', '')}"
        )
    return None


def _mautic_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    for event_key, payload in data.items():
        if not str(event_key).startswith("mautic."):
            continue
        item = payload[0] if isinstance(payload, list) and payload else payload
        if not isinstance(item, dict):
            continue
        identifier = item.get("id")
        contact = item.get("contact")
        if identifier is None and isinstance(contact, dict):
            identifier = contact.get("id")
        stamp = (
            item.get("dateAdded")
            or item.get("dateModified")
            or item.get("lastActive")
            or item.get("timestamp")
        )
        if identifier is not None or stamp:
            return f"{event_key}:{identifier}:{stamp}"
    return None


def _survey_monkey_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    event_id = data.get("event_id")
    event_type = data.get("event_type")
    object_id = data.get("object_id")
    stamp = data.get("event_datetime")
    if any(value is not None for value in (event_id, event_type, object_id, stamp)):
        return f"event:{event_id}:{event_type}:{object_id}:{stamp}"
    return None


def _taiga_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    inner = data.get("data")
    inner = inner if isinstance(inner, dict) else {}
    parts = (data.get("type"), inner.get("id"), data.get("date"), data.get("action"))
    if any(part is not None for part in parts):
        return "event:" + ":".join(str(part) for part in parts)
    return None


def _trello_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    action = data.get("action")
    if isinstance(action, dict) and action.get("id") is not None:
        return f"action:{action['id']}"
    if data.get("id") is not None:
        return f"event:{data['id']}"
    return None


def _wufoo_event_id(headers, raw, params):  # noqa: ANN001
    fields = _form_or_none(raw)
    if fields is None:
        data = _json_or_none(raw)
        fields = data if isinstance(data, dict) else {}
    entry = fields.get("EntryId") or fields.get("EntryID")
    form = fields.get("FormId") or fields.get("FormID") or fields.get("FormHash")
    if entry is not None and str(entry) != "":
        if form is not None and str(form) != "":
            return f"entry:{form}:{entry}"
        return f"entry:{entry}"
    return None


# ---------------------------------------------------------------------------
# Credential field helpers
# ---------------------------------------------------------------------------


def _secret_field(label: str) -> SecretCredentialField:
    return SecretCredentialField(
        name="secret",
        label=label,
        secret=True,
        description="Shared secret/token configured on the provider webhook; never logged.",
    )


def _basic_fields() -> tuple[SecretCredentialField, SecretCredentialField]:
    return (
        SecretCredentialField(
            name="username",
            label="Basic auth username",
            secret=False,
            description="Username configured on the provider webhook.",
        ),
        SecretCredentialField(
            name="password",
            label="Basic auth password",
            secret=True,
            description="Password configured on the provider webhook.",
        ),
    )


def _secret_header_field() -> SecretCredentialField:
    return SecretCredentialField(
        name="secret_header",
        label="Secret header name",
        secret=False,
        description=(
            "Header name configured in the provider with the shared secret value "
            "(for example x-webhook-secret)."
        ),
    )


def _secret_param_field() -> SecretCredentialField:
    return SecretCredentialField(
        name="secret_param",
        label="Secret query parameter name",
        required=False,
        secret=False,
        description="Defaults to 'secret'; must match the parameter added to the registered URL.",
    )


def _secret_key_field() -> SecretCredentialField:
    return SecretCredentialField(
        name="secret_key",
        label="Secret body field name",
        required=False,
        secret=False,
        description="Defaults to 'secret'; the top-level field echoed by Copper.",
    )


def _callback_url_field() -> SecretCredentialField:
    return SecretCredentialField(
        name="callback_url",
        label="Registered callback URL (optional)",
        required=False,
        secret=False,
        description=(
            "Exact URL registered with Trello. Defaults to the received request URL; "
            "set this when a reverse proxy rewrites the public URL."
        ),
    )


# ---------------------------------------------------------------------------
# Implemented specs
# ---------------------------------------------------------------------------


def _spec(
    node_type: str,
    display_name: str,
    category: str,
    description: str,
    auth_scheme: str,
    token_location: str,
    verifier: Verifier,
    event_id: EventIdExtractor,
    *,
    credentials: tuple[SecretCredentialField, ...] = (),
    transport: str = "json",
    tolerance: int = 0,
    docs_url: str = "",
) -> SecretTriggerSpec:
    return SecretTriggerSpec(
        node_type=node_type,
        display_name=display_name,
        category=category,
        description=description,
        auth_scheme=auth_scheme,
        token_location=token_location,
        verifier=verifier,
        event_id=event_id,
        credentials=credentials,
        transport=transport,
        default_tolerance_seconds=tolerance,
        docs_url=docs_url,
    )


_SPECS: tuple[SecretTriggerSpec, ...] = (
    _spec(
        "autopilot_trigger",
        "Autopilot Trigger",
        "Marketing",
        "Receive Autopilot/Ortto Webhook actions authenticated with HTTP Basic.",
        "Autopilot/Ortto Webhook action HTTP Basic authentication",
        "header: Authorization (HTTP Basic)",
        _verify_autopilot,
        _autopilot_event_id,
        credentials=_basic_fields(),
        docs_url="https://help.ortto.com/a-306-autopilot-action-webhook",
    ),
    _spec(
        "convert_kit_trigger",
        "ConvertKit Trigger",
        "Marketing",
        "Receive Kit (ConvertKit) webhook events.",
        "Kit X-Kit-Signature (HMAC-SHA256 hex over t.body, multiple v1 candidates)",
        "header: X-Kit-Signature (t=...,v1=...)",
        _verify_convert_kit,
        _convert_kit_event_id,
        credentials=(_secret_field("Kit webhook endpoint secret"),),
        tolerance=300,
        docs_url="https://developers.kit.com/webhooks/verifying-signatures",
    ),
    _spec(
        "copper_trigger",
        "Copper Trigger",
        "CRM",
        "Receive Copper webhook events with an echoed shared-secret field.",
        "Copper webhook secret object echoed as top-level payload fields (constant-time comparison)",
        "body: Copper secret field (default 'secret')",
        _verify_copper,
        _copper_event_id,
        credentials=(_secret_field("Copper webhook secret value"), _secret_key_field()),
        docs_url="https://developer.copper.com/webhooks/overview.html",
    ),
    _spec(
        "form_io_trigger",
        "Form.io Trigger",
        "Forms",
        "Receive Form.io Webhook action submissions.",
        "Form.io Webhook action Basic Access Authentication",
        "header: Authorization (HTTP Basic)",
        _verify_form_io,
        _form_io_event_id,
        credentials=_basic_fields(),
        transport="json-envelope",
        docs_url="https://help.form.io/form-building/actions/webhook-actions",
    ),
    _spec(
        "formstack_trigger",
        "Formstack Trigger",
        "Forms",
        "Receive Formstack form submissions with a Handshake Key.",
        "Formstack shared secret echoed in the HandshakeKey submission field (constant-time comparison)",
        "body: HandshakeKey field",
        _verify_formstack,
        _formstack_event_id,
        credentials=(_secret_field("Formstack Handshake Key"),),
        transport="form",
        docs_url="https://help.formstack.com/hc/en-us/articles/44592535914387-WebHook-Submit-Actions",
    ),
    _spec(
        "get_response_trigger",
        "GetResponse Trigger",
        "Marketing",
        "Receive GetResponse webhook events.",
        "GetResponse static token in a query parameter chosen at registration",
        "query: secret_param (default 'secret')",
        _verify_get_response,
        _get_response_event_id,
        credentials=(_secret_field("GetResponse webhook query secret"), _secret_param_field()),
        transport="json-envelope",
        docs_url="https://apidocs.getresponse.com/v3/webhooks",
    ),
    _spec(
        "invoice_ninja_trigger",
        "Invoice Ninja Trigger",
        "Payments",
        "Receive Invoice Ninja API webhook events.",
        "Invoice Ninja operator-configured header/value pair (constant-time comparison)",
        "header: secret_header (configured custom header)",
        _verify_invoice_ninja,
        _invoice_ninja_event_id,
        credentials=(_secret_field("Invoice Ninja webhook header secret"), _secret_header_field()),
        docs_url="https://invoiceninja.github.io/docs/user-guide/advanced-settings",
    ),
    _spec(
        "ko_bo_toolbox_trigger",
        "KoBoToolbox Trigger",
        "Forms",
        "Receive KoBoToolbox REST Service submissions.",
        "KoBoToolbox REST Service Basic Authentication",
        "header: Authorization (HTTP Basic)",
        _verify_ko_bo_toolbox,
        _ko_bo_event_id,
        credentials=_basic_fields(),
        docs_url="https://support.kobotoolbox.org/rest_services.html",
    ),
    _spec(
        "mailjet_trigger",
        "Mailjet Trigger",
        "Email",
        "Receive Mailjet event API webhooks.",
        "Mailjet Basic credentials embedded in the registered webhook URL",
        "header: Authorization (HTTP Basic from URL userinfo)",
        _verify_mailjet,
        _mailjet_event_id,
        credentials=_basic_fields(),
        docs_url="https://dev.mailjet.com/email/guides/webhooks/",
    ),
    _spec(
        "mautic_trigger",
        "Mautic Trigger",
        "Marketing",
        "Receive Mautic webhook events.",
        "Mautic Webhook-Signature (base64 HMAC-SHA256 over the raw body)",
        "header: Webhook-Signature",
        _verify_mautic,
        _mautic_event_id,
        credentials=(_secret_field("Mautic webhook secret"),),
        docs_url="https://devdocs.mautic.org/en/7.2/webhooks/getting_started.html",
    ),
    _spec(
        "survey_monkey_trigger",
        "SurveyMonkey Trigger",
        "Marketing",
        "Receive SurveyMonkey webhook events.",
        "SurveyMonkey Sm-Signature (base64 HMAC-SHA1 keyed by client_id&api_secret)",
        "header: Sm-Signature",
        _verify_survey_monkey,
        _survey_monkey_event_id,
        credentials=(
            SecretCredentialField(
                name="client_id",
                label="SurveyMonkey client ID",
                secret=False,
                description="Client ID used as the first half of the HMAC key.",
            ),
            SecretCredentialField(
                name="api_secret",
                label="SurveyMonkey API secret",
                secret=True,
                description="API secret used as the second half of the HMAC key.",
            ),
        ),
        docs_url="https://github.com/SurveyMonkey/public_api_docs/blob/main/includes/_webhooks.md",
    ),
    _spec(
        "taiga_trigger",
        "Taiga Trigger",
        "Project Management",
        "Receive Taiga webhook events.",
        "Taiga X-TAIGA-WEBHOOK-SIGNATURE (hex HMAC-SHA1 over the raw body)",
        "header: X-TAIGA-WEBHOOK-SIGNATURE",
        _verify_taiga,
        _taiga_event_id,
        credentials=(_secret_field("Taiga webhook secret key"),),
        docs_url="https://docs.taiga.io/webhooks.html",
    ),
    _spec(
        "trello_trigger",
        "Trello Trigger",
        "Productivity",
        "Receive Trello webhook events.",
        "Trello X-Trello-Webhook (base64 HMAC-SHA1 over raw body + callback URL)",
        "header: X-Trello-Webhook",
        _verify_trello,
        _trello_event_id,
        credentials=(_secret_field("Trello application secret"), _callback_url_field()),
        docs_url="https://developer.atlassian.com/cloud/trello/guides/rest-api/webhooks/",
    ),
    _spec(
        "wufoo_trigger",
        "Wufoo Trigger",
        "Forms",
        "Receive Wufoo form entry webhooks.",
        "Wufoo shared secret echoed in the HandshakeKey submission field (constant-time comparison)",
        "body: HandshakeKey field",
        _verify_wufoo,
        _wufoo_event_id,
        credentials=(_secret_field("Wufoo Handshake Key"),),
        transport="form",
        docs_url="https://www.wufoo.com/docs/integrations/webhooks/",
    ),
)

IMPLEMENTED_SECRET_TRIGGERS: dict[str, SecretTriggerSpec] = {
    spec.node_type: spec for spec in _SPECS
}


# ---------------------------------------------------------------------------
# Unsupported catalog (concrete reasons, never a trust-all preset)
# ---------------------------------------------------------------------------

UNSUPPORTED_SECRET_TRIGGERS: dict[str, str] = {
    "affinity_trigger": (
        "Affinity's webhook subscription object exposes only url, subscriptions, "
        "status, creator and timestamps; the official SDK documentation states "
        "there is no HMAC header, signing secret, or other request-auth mechanism, "
        "so only the endpoint URL is secret."
    ),
    "emelia_trigger": (
        "Emelia documents campaign webhook deliveries as fire-and-forget with no "
        "signature, no authentication header, and no retry, so a delivery cannot "
        "be authenticated."
    ),
    "eventbrite_trigger": (
        "Eventbrite's official webhook documentation defines only the endpoint URL "
        "and JSON POST body; it documents no signature or shared-token header. "
        "Third-party X-Eventbrite-Signature examples are not an official contract."
    ),
    "jot_form_trigger": (
        "Jotform support states that webhooks have no security or authentication "
        "mechanism; users can only add a secret to the URL or a hidden form field, "
        "which is not a provider-verified token."
    ),
    "lone_scale_trigger": (
        "LoneScale's x-api-key authenticates outbound calls to LoneScale; its "
        "webhook notifications carry no documented inbound signature or shared "
        "token, so only the destination URL is secret."
    ),
    "pushcut_trigger": (
        "Pushcut's secret is embedded in Pushcut's own api.pushcut.io URL for "
        "outbound calls to Pushcut; Pushcut documents no inbound webhook "
        "authentication for deliveries sent to Flowsmith."
    ),
    "the_hive_project_trigger": (
        "TheHive 5 webhook endpoints are configured server-side with a url and an "
        "optional outbound auth block; TheHive documents no provider-issued inbound "
        "token or signature that the receiver can verify, so any receiver-side "
        "header would be operator-defined rather than a TheHive contract."
    ),
    "the_hive_trigger": (
        "TheHive 4 uses the same notification.webhook.endpoints configuration with "
        "an optional outbound auth block; it documents no provider-issued inbound "
        "token or signature for the receiving endpoint, so a receiver-side header "
        "would be operator-defined rather than a TheHive contract."
    ),
}

_UNSUPPORTED_KEY_SET = frozenset(ALL_SECRET_TRIGGER_KEYS)
_MISSING_REASONS = (
    _UNSUPPORTED_KEY_SET
    - set(IMPLEMENTED_SECRET_TRIGGERS)
    - set(UNSUPPORTED_SECRET_TRIGGERS)
)
if _MISSING_REASONS:  # pragma: no cover - catalog construction guard
    raise RuntimeError(
        "Secret trigger catalog is missing unsupported reasons for: "
        f"{sorted(_MISSING_REASONS)}"
    )
_OVERLAP = set(IMPLEMENTED_SECRET_TRIGGERS) & set(UNSUPPORTED_SECRET_TRIGGERS)
if _OVERLAP:  # pragma: no cover - catalog construction guard
    raise RuntimeError(
        f"Secret trigger keys cannot be both implemented and unsupported: {sorted(_OVERLAP)}"
    )


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------


def get_secret_trigger(node_type: str) -> SecretTriggerSpec | None:
    return IMPLEMENTED_SECRET_TRIGGERS.get(str(node_type or ""))


def secret_trigger_delivery_key(
    node_type: str,
    headers: Mapping[str, str],
    raw: bytes,
    params: Mapping[str, Any],
) -> str | None:
    """Stable idempotency value for a secret-trigger delivery, or None if unsupported."""
    spec = IMPLEMENTED_SECRET_TRIGGERS.get(str(node_type or ""))
    if spec is None:
        return None
    normalized = {str(key).lower(): str(value) for key, value in headers.items()}
    try:
        value = spec.event_id(normalized, raw, params)
    except Exception:
        value = None
    if not value:
        value = "body-sha256:" + hashlib.sha256(raw).hexdigest()
    key = f"secret:{spec.node_type}:{value}"
    if len(key) > 128:
        key = f"secret:{spec.node_type}:" + hashlib.sha256(key.encode("utf-8")).hexdigest()
    return key


def handle_secret_trigger(
    node_type: str,
    ctx: SecretTriggerContext,
) -> SecretTriggerResult:
    """Verify a request for a shared-secret/custom-header trigger.

    Missing or invalid credentials always raise
    :class:`SecretTriggerVerificationError`; there is no trust-all path.
    """
    spec = get_secret_trigger(node_type)
    if spec is None:
        raise SecretTriggerVerificationError(
            f"Unknown or unsupported secret trigger preset: {node_type!r}."
        )
    spec.verify(ctx)
    return SecretTriggerResult(spec=spec, delivery_key=spec.delivery_key(ctx))


def secret_trigger_native_specs() -> dict[str, Any]:
    """Adapt every implemented secret preset to a ``NativeProviderSpec``.

    ``native_providers`` is imported lazily so importing this module never
    creates a cycle.  The caller should merge the returned mapping into the
    native provider registry after adding the credential fields to
    ``NativeProviderTriggerParams``.
    """
    from app.triggers.native_providers import NativeProviderSpec

    return {
        spec.node_type: NativeProviderSpec(**spec.native_spec_kwargs())
        for spec in IMPLEMENTED_SECRET_TRIGGERS.values()
    }
