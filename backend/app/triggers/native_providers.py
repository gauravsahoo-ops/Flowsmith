"""Native provider webhook trigger specifications (Phase 41 + Phase 44/45).

The first wave covers vendors whose inbound webhook authentication is
documented and can be verified with the raw request bytes.  The Phase 44
presets from :mod:`app.triggers.native_webhook_presets` and the Phase 45
shared-secret presets from :mod:`app.triggers.native_secret_triggers` are
adapted through :func:`preset_native_provider_specs` so the node factory and
runtime lookup treat every wave the same way.  Each
:class:`NativeProviderSpec` binds:

* the trigger node type/metadata,
* the signature scheme and a constant-time verifier,
* the optional GET challenge handshake,
* a stable provider event id for delivery idempotency.

This module contains no FastAPI or node imports so both the public webhook
receiver and the node registration module can import it without cycles.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Callable, Mapping
from urllib.parse import parse_qsl

__all__ = [
    "IMPLEMENTED_PROVIDERS",
    "NATIVE_PROVIDER_NODE_TYPES",
    "NativeProviderSpec",
    "NativeProviderVerificationError",
    "UNSUPPORTED_NATIVE_PROVIDER_KEYS",
    "VerificationContext",
    "build_verification_context",
    "create_native_trigger_node_class",
    "get_native_provider",
    "get_preset_native_provider",
    "handshake_native_provider_specs",
    "native_provider_delivery_key",
    "preset_native_provider_specs",
]


class NativeProviderVerificationError(ValueError):
    """A native provider webhook failed authentication or replay checks."""


@dataclass(frozen=True)
class VerificationContext:
    """Raw request data passed to a provider verifier.

    ``headers`` must be lower-cased by :func:`build_verification_context`.
    ``params`` are the trigger node parameters plus the resolved secret.
    """

    raw_body: bytes
    headers: Mapping[str, str]
    method: str
    url: str
    query: Mapping[str, str]
    params: Mapping[str, Any]
    now: float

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
            raise NativeProviderVerificationError(
                "Webhook body must be UTF-8 form data."
            ) from exc
        fields: dict[str, str] = {}
        for key, value in parse_qsl(text, keep_blank_values=True):
            fields.setdefault(key, value)
        return fields


Verifier = Callable[[VerificationContext], None]
EventIdExtractor = Callable[
    [Mapping[str, str], bytes, Mapping[str, Any]], str | None
]
ChallengeVerifier = Callable[[Mapping[str, str], Mapping[str, Any]], str]


@dataclass(frozen=True)
class NativeProviderSpec:
    """Everything the shared runtime needs to treat a vendor as native."""

    node_type: str
    display_name: str
    description: str
    signature_scheme: str
    verifier: Verifier
    event_id: EventIdExtractor
    challenge: ChallengeVerifier | None = None
    class_name: str = ""
    icon: str = "webhook"
    # Documented replay window; node params may override it.
    default_tolerance_seconds: int = 300


def build_verification_context(
    *,
    raw_body: bytes,
    headers: Mapping[str, str],
    method: str,
    url: str,
    query: Mapping[str, str],
    params: Mapping[str, Any],
    now: float | None = None,
) -> VerificationContext:
    return VerificationContext(
        raw_body=raw_body,
        headers={str(k).lower(): str(v) for k, v in headers.items()},
        method=str(method or ""),
        url=str(url or ""),
        query={str(k): str(v) for k, v in query.items()},
        params=dict(params or {}),
        now=time.time() if now is None else float(now),
    )


def _secret(ctx: VerificationContext, provider: str) -> str:
    value = ctx.param("secret")
    if not value:
        raise NativeProviderVerificationError(
            f"{provider} webhook secret is not configured on the trigger node."
        )
    return value


def _required_header(ctx: VerificationContext, name: str) -> str:
    value = ctx.header(name)
    if not value:
        raise NativeProviderVerificationError(f"Missing {name} header.")
    return value


def _tolerance(ctx: VerificationContext, default: int) -> int:
    raw = ctx.params.get("timestamp_tolerance_seconds")
    if raw is None or str(raw).strip() == "":
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(0, min(value, 86_400))


def _json_value(raw: bytes) -> Any:
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Signature verifiers
# ---------------------------------------------------------------------------


def _verify_meta(ctx: VerificationContext) -> None:
    """Meta (Facebook / WhatsApp): X-Hub-Signature-256 over the raw body."""
    secret = _secret(ctx, "Meta")
    provided = _required_header(ctx, "x-hub-signature-256")
    prefix = "sha256="
    if not provided.lower().startswith(prefix):
        raise NativeProviderVerificationError(
            "Invalid X-Hub-Signature-256 header prefix."
        )
    provided = provided[len(prefix):].strip()
    expected = hmac.new(
        secret.encode("utf-8"), ctx.raw_body, hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected, provided):
        raise NativeProviderVerificationError("Invalid Meta webhook signature.")


def _verify_telegram(ctx: VerificationContext) -> None:
    """Telegram: constant-time check of the bot API secret-token header."""
    secret = _secret(ctx, "Telegram")
    provided = _required_header(ctx, "x-telegram-bot-api-secret-token")
    if not hmac.compare_digest(provided, secret):
        raise NativeProviderVerificationError("Invalid Telegram webhook secret token.")


_HUBSPOT_QUERY_DECODE = (
    ("%3A", ":"),
    ("%2F", "/"),
    ("%3F", "?"),
    ("%40", "@"),
    ("%21", "!"),
    ("%24", "$"),
    ("%27", "'"),
    ("%28", "("),
    ("%29", ")"),
    ("%2A", "*"),
    ("%2C", ","),
    ("%3B", ";"),
)


def _hubspot_signed_uri(url: str) -> str:
    """Drop the fragment and decode HubSpot's documented query escapes."""
    uri = url.split("#", 1)[0]
    marker = uri.find("?")
    if marker == -1:
        return uri
    prefix, query = uri[: marker + 1], uri[marker + 1:]
    for encoded, decoded in _HUBSPOT_QUERY_DECODE:
        query = query.replace(encoded, decoded).replace(encoded.lower(), decoded)
    return prefix + query


def _verify_hubspot(ctx: VerificationContext) -> None:
    """HubSpot v3: HMAC-SHA256(method + URI + raw body + ms timestamp)."""
    secret = _secret(ctx, "HubSpot")
    provided = _required_header(ctx, "x-hubspot-signature-v3")
    timestamp = _required_header(ctx, "x-hubspot-request-timestamp")
    try:
        timestamp_ms = int(timestamp)
    except ValueError as exc:
        raise NativeProviderVerificationError(
            "Invalid X-HubSpot-Request-Timestamp header."
        ) from exc
    tolerance = _tolerance(ctx, 300)
    if abs(int(ctx.now * 1000) - timestamp_ms) > tolerance * 1000:
        raise NativeProviderVerificationError(
            "HubSpot webhook timestamp expired (replay protection)."
        )

    uri = ctx.param("signature_uri") or _hubspot_signed_uri(ctx.url)
    material = (
        ctx.method.upper().encode("utf-8")
        + uri.encode("utf-8")
        + ctx.raw_body
        + timestamp.encode("utf-8")
    )
    expected = base64.b64encode(
        hmac.new(secret.encode("utf-8"), material, hashlib.sha256).digest()
    ).decode("ascii")
    if not hmac.compare_digest(expected, provided):
        raise NativeProviderVerificationError("Invalid HubSpot webhook signature.")


def _verify_calendly(ctx: VerificationContext) -> None:
    """Calendly: HMAC-SHA256 hex over ``timestamp.body``."""
    secret = _secret(ctx, "Calendly")
    provided = _required_header(ctx, "calendly-webhook-signature")
    parts: dict[str, str] = {}
    for piece in provided.split(","):
        if "=" not in piece:
            continue
        key, value = piece.split("=", 1)
        parts.setdefault(key.strip(), value.strip())
    timestamp = parts.get("t", "")
    signature = parts.get("v1", "")
    if not timestamp or not signature:
        raise NativeProviderVerificationError(
            "Invalid Calendly-Webhook-Signature header."
        )
    try:
        timestamp_s = int(timestamp)
    except ValueError as exc:
        raise NativeProviderVerificationError(
            "Invalid Calendly webhook timestamp."
        ) from exc
    tolerance = _tolerance(ctx, 180)
    if abs(int(ctx.now) - timestamp_s) > tolerance:
        raise NativeProviderVerificationError(
            "Calendly webhook timestamp expired (replay protection)."
        )
    material = timestamp.encode("utf-8") + b"." + ctx.raw_body
    expected = hmac.new(
        secret.encode("utf-8"), material, hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise NativeProviderVerificationError("Invalid Calendly webhook signature.")


def _verify_twilio(ctx: VerificationContext) -> None:
    """Twilio: HMAC-SHA1 over the full URL plus sorted form parameters."""
    secret = _secret(ctx, "Twilio")
    provided = _required_header(ctx, "x-twilio-signature")
    url = ctx.param("signature_uri") or ctx.url
    try:
        body = ctx.raw_body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise NativeProviderVerificationError(
            "Twilio webhook body must be UTF-8 form data."
        ) from exc
    grouped: dict[str, list[str]] = {}
    for key, value in parse_qsl(body, keep_blank_values=True):
        grouped.setdefault(key, []).append(value)
    material = url
    for key in sorted(grouped):
        for value in sorted(grouped[key]):
            material += key + value
    expected = base64.b64encode(
        hmac.new(secret.encode("utf-8"), material.encode("utf-8"), hashlib.sha1).digest()
    ).decode("ascii")
    if not hmac.compare_digest(expected, provided):
        raise NativeProviderVerificationError("Invalid Twilio webhook signature.")


def _box_timestamp(value: str) -> float:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise NativeProviderVerificationError(
            "Invalid Box-Delivery-Timestamp header."
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


def _verify_box(ctx: VerificationContext) -> None:
    """Box V2: base64 HMAC-SHA256 over raw body + delivery timestamp."""
    primary = ctx.param("secret")
    secondary = ctx.param("secondary_secret")
    if not primary and not secondary:
        raise NativeProviderVerificationError(
            "Box webhook signature keys are not configured on the trigger node."
        )
    timestamp = _required_header(ctx, "box-delivery-timestamp")
    tolerance = _tolerance(ctx, 600)
    if abs(ctx.now - _box_timestamp(timestamp)) > tolerance:
        raise NativeProviderVerificationError(
            "Box webhook timestamp expired (replay protection)."
        )
    material = ctx.raw_body + timestamp.encode("utf-8")
    candidates = (
        (primary, ctx.header("box-signature-primary")),
        (secondary, ctx.header("box-signature-secondary")),
    )
    for key, provided in candidates:
        if not key or not provided:
            continue
        expected = base64.b64encode(
            hmac.new(key.encode("utf-8"), material, hashlib.sha256).digest()
        ).decode("ascii")
        if hmac.compare_digest(expected, provided):
            return
    raise NativeProviderVerificationError("Invalid Box webhook signature.")


def _verify_airtable(ctx: VerificationContext) -> None:
    """Airtable: ``hmac-sha256=<hex>`` keyed by the base64-decoded MAC secret."""
    secret_b64 = _secret(ctx, "Airtable")
    provided = _required_header(ctx, "x-airtable-content-mac")
    try:
        key = base64.b64decode(secret_b64.encode("ascii"), validate=True)
    except (ValueError, UnicodeEncodeError) as exc:
        raise NativeProviderVerificationError(
            "Airtable MAC secret must be base64 encoded."
        ) from exc
    if not key:
        raise NativeProviderVerificationError(
            "Airtable MAC secret must be non-empty."
        )
    expected = "hmac-sha256=" + hmac.new(
        key, ctx.raw_body, hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected, provided):
        raise NativeProviderVerificationError("Invalid Airtable webhook MAC.")


# ---------------------------------------------------------------------------
# GET challenge handshakes
# ---------------------------------------------------------------------------


def _meta_challenge(
    query: Mapping[str, str], params: Mapping[str, Any]
) -> str:
    mode = str(query.get("hub.mode") or "").strip()
    if mode != "subscribe":
        raise NativeProviderVerificationError(
            "Invalid Meta webhook challenge: hub.mode must be 'subscribe'."
        )
    expected = str(params.get("verify_token") or "").strip()
    if not expected:
        raise NativeProviderVerificationError(
            "Meta webhook verify token is not configured on the trigger node."
        )
    provided = str(query.get("hub.verify_token") or "")
    if not provided or not hmac.compare_digest(provided, expected):
        raise NativeProviderVerificationError("Invalid Meta webhook verify token.")
    challenge = query.get("hub.challenge")
    if challenge is None or str(challenge) == "":
        raise NativeProviderVerificationError(
            "Missing hub.challenge in Meta webhook verification request."
        )
    if len(str(challenge)) > 4096:
        raise NativeProviderVerificationError("Meta webhook challenge is too long.")
    return str(challenge)


# ---------------------------------------------------------------------------
# Provider event ids (delivery idempotency)
# ---------------------------------------------------------------------------


def _meta_event_id(
    headers: Mapping[str, str], raw: bytes, params: Mapping[str, Any]
) -> str | None:
    data = _json_value(raw)
    if not isinstance(data, dict):
        return None
    entries = data.get("entry")
    if not isinstance(entries, list):
        return None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        messaging = entry.get("messaging")
        if isinstance(messaging, list):
            for event in messaging:
                if not isinstance(event, dict):
                    continue
                message = event.get("message")
                if isinstance(message, dict) and message.get("mid"):
                    return f"message:{message['mid']}"
                for key in ("post_id", "comment_id", "message_id"):
                    if event.get(key) is not None:
                        return f"{key}:{event[key]}"
        changes = entry.get("changes")
        if not isinstance(changes, list):
            continue
        for change in changes:
            if not isinstance(change, dict):
                continue
            value = change.get("value")
            if not isinstance(value, dict):
                continue
            for key in ("leadgen_id", "post_id", "comment_id", "message_id"):
                if value.get(key) is not None:
                    return f"{key}:{value[key]}"
            for key in ("messages", "statuses"):
                items = value.get(key)
                if not isinstance(items, list):
                    continue
                for item in items:
                    if isinstance(item, dict) and item.get("id"):
                        return f"{key}:{item['id']}"
    return None


def _telegram_event_id(
    headers: Mapping[str, str], raw: bytes, params: Mapping[str, Any]
) -> str | None:
    data = _json_value(raw)
    if isinstance(data, dict) and data.get("update_id") is not None:
        return f"update:{data['update_id']}"
    return None


def _hubspot_event_id(
    headers: Mapping[str, str], raw: bytes, params: Mapping[str, Any]
) -> str | None:
    data = _json_value(raw)
    events: Any = data
    if isinstance(data, dict):
        events = data.get("events", [data])
    if not isinstance(events, list):
        return None
    for event in events:
        if isinstance(event, dict) and event.get("eventId") is not None:
            return f"event:{event['eventId']}"
    for event in events:
        if not isinstance(event, dict):
            continue
        parts = [
            event.get(key)
            for key in ("portalId", "objectId", "subscriptionType", "occurredAt")
        ]
        if any(part is not None for part in parts):
            return "composite:" + ":".join(str(part) for part in parts)
    return None


def _calendly_event_id(
    headers: Mapping[str, str], raw: bytes, params: Mapping[str, Any]
) -> str | None:
    data = _json_value(raw)
    if not isinstance(data, dict):
        return None
    payload = data.get("payload")
    payload = payload if isinstance(payload, dict) else {}
    event_type = data.get("event") or payload.get("event") or ""
    uri = payload.get("uri")
    if uri:
        return f"{event_type}:{uri}" if event_type else str(uri)
    invitee = payload.get("invitee")
    if isinstance(invitee, dict) and invitee.get("uri"):
        return f"{event_type}:{invitee['uri']}"
    return None


def _twilio_event_id(
    headers: Mapping[str, str], raw: bytes, params: Mapping[str, Any]
) -> str | None:
    try:
        body = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    fields: dict[str, str] = {}
    for key, value in parse_qsl(body, keep_blank_values=True):
        fields.setdefault(key, value)
    for key in (
        "MessageSid",
        "SmsSid",
        "CallSid",
        "RecordingSid",
        "TranscriptionSid",
        "EventSid",
        "Sid",
    ):
        if fields.get(key):
            return f"{key}:{fields[key]}"
    return None


def _box_event_id(
    headers: Mapping[str, str], raw: bytes, params: Mapping[str, Any]
) -> str | None:
    data = _json_value(raw)
    if isinstance(data, dict) and data.get("id") is not None:
        return f"event:{data['id']}"
    delivery_id = str(headers.get("box-delivery-id") or "").strip()
    return f"delivery:{delivery_id}" if delivery_id else None


def _airtable_event_id(
    headers: Mapping[str, str], raw: bytes, params: Mapping[str, Any]
) -> str | None:
    data = _json_value(raw)
    if not isinstance(data, dict):
        return None
    webhook = data.get("webhook")
    webhook_id = webhook.get("id") if isinstance(webhook, dict) else None
    timestamp = data.get("timestamp")
    if webhook_id is not None and timestamp is not None:
        return f"{webhook_id}:{timestamp}"
    if webhook_id is not None:
        return str(webhook_id)
    return None


# ---------------------------------------------------------------------------
# Implemented registry
# ---------------------------------------------------------------------------


def _spec(
    node_type: str,
    display_name: str,
    description: str,
    signature_scheme: str,
    verifier: Verifier,
    event_id: EventIdExtractor,
    *,
    challenge: ChallengeVerifier | None = None,
    default_tolerance_seconds: int = 300,
) -> NativeProviderSpec:
    class_name = "".join(part.capitalize() for part in node_type.split("_")) + "Node"
    return NativeProviderSpec(
        node_type=node_type,
        display_name=display_name,
        description=description,
        signature_scheme=signature_scheme,
        verifier=verifier,
        event_id=event_id,
        challenge=challenge,
        class_name=class_name,
        default_tolerance_seconds=default_tolerance_seconds,
    )


_SPECS = (
    _spec(
        "facebook_trigger",
        "Facebook Trigger",
        "Receive Meta/Facebook page webhooks signed with X-Hub-Signature-256.",
        "Meta X-Hub-Signature-256 (HMAC-SHA256 hex over the raw body)",
        _verify_meta,
        _meta_event_id,
        challenge=_meta_challenge,
    ),
    _spec(
        "facebook_lead_ads_trigger",
        "Facebook Lead Ads Trigger",
        "Receive Facebook Lead Ads webhooks signed with X-Hub-Signature-256.",
        "Meta X-Hub-Signature-256 (HMAC-SHA256 hex over the raw body)",
        _verify_meta,
        _meta_event_id,
        challenge=_meta_challenge,
    ),
    _spec(
        "whats_app_trigger",
        "WhatsApp Trigger",
        "Receive WhatsApp Business webhooks signed with X-Hub-Signature-256.",
        "Meta X-Hub-Signature-256 (HMAC-SHA256 hex over the raw body)",
        _verify_meta,
        _meta_event_id,
        challenge=_meta_challenge,
    ),
    _spec(
        "telegram_trigger",
        "Telegram Trigger",
        "Receive Telegram bot updates authenticated by the secret-token header.",
        "X-Telegram-Bot-Api-Secret-Token (constant-time token comparison)",
        _verify_telegram,
        _telegram_event_id,
    ),
    _spec(
        "hubspot_trigger",
        "HubSpot Trigger",
        "Receive HubSpot webhooks signed with X-HubSpot-Signature-v3.",
        "HubSpot v3 (HMAC-SHA256 base64 over method+URI+body+timestamp)",
        _verify_hubspot,
        _hubspot_event_id,
    ),
    _spec(
        "calendly_trigger",
        "Calendly Trigger",
        "Receive Calendly webhooks signed with Calendly-Webhook-Signature.",
        "Calendly v1 (HMAC-SHA256 hex over timestamp.body)",
        _verify_calendly,
        _calendly_event_id,
        default_tolerance_seconds=180,
    ),
    _spec(
        "twilio_trigger",
        "Twilio Trigger",
        "Receive Twilio form webhooks signed with X-Twilio-Signature.",
        "Twilio (HMAC-SHA1 base64 over URL + sorted POST parameters)",
        _verify_twilio,
        _twilio_event_id,
    ),
    _spec(
        "box_trigger",
        "Box Trigger",
        "Receive Box V2 webhooks signed with Box-Signature-Primary.",
        "Box V2 (base64 HMAC-SHA256 over raw body + delivery timestamp)",
        _verify_box,
        _box_event_id,
        default_tolerance_seconds=600,
    ),
    _spec(
        "airtable_trigger",
        "Airtable Trigger",
        "Receive Airtable webhook pings authenticated by X-Airtable-Content-MAC.",
        "Airtable (HMAC-SHA256 hex over raw body, base64-decoded MAC secret)",
        _verify_airtable,
        _airtable_event_id,
    ),
)

IMPLEMENTED_PROVIDERS: dict[str, NativeProviderSpec] = {
    spec.node_type: spec for spec in _SPECS
}
#: The first signed-webhook wave.  The Phase 44/45 presets are merged lazily
#: below so importing this module never starts a circular import with
#: ``native_webhook_presets``/``native_secret_triggers`` (which import this
#: module for the first-wave registry and exception hierarchy).
NATIVE_PROVIDER_NODE_TYPES = frozenset(IMPLEMENTED_PROVIDERS)

_PRESET_PROVIDERS: dict[str, NativeProviderSpec] | None = None


def preset_native_provider_specs() -> dict[str, NativeProviderSpec]:
    """Adapt every Phase 44/45/48 webhook preset to a :class:`NativeProviderSpec`.

    This includes the signed/token presets from
    :mod:`app.triggers.native_webhook_presets`, the shared-secret,
    custom-header, Basic-auth, body-field and HMAC presets from
    :mod:`app.triggers.native_secret_triggers`, and the secret-URL presets from
    :mod:`app.triggers.native_secret_url_triggers`.  The modules are imported
    lazily because they import this module for the first-wave registry; a
    module-level import here would create a cycle.
    """
    global _PRESET_PROVIDERS
    if _PRESET_PROVIDERS is None:
        from app.triggers.native_secret_triggers import (
            secret_trigger_native_specs,
        )
        from app.triggers.native_secret_url_triggers import (
            secret_url_trigger_native_specs,
        )
        from app.triggers.native_webhook_presets import (
            IMPLEMENTED_WEBHOOK_PRESETS,
        )

        specs = {
            preset.node_type: NativeProviderSpec(**preset.native_spec_kwargs())
            for preset in IMPLEMENTED_WEBHOOK_PRESETS.values()
        }
        # Secret presets use the same NativeProviderSpec shape, so the public
        # receiver verifies and deduplicates them through the existing native
        # provider path rather than a parallel trust path.
        specs.update(secret_trigger_native_specs())
        # Phase 48 W31: URL-secrecy presets.  They carry no provider signature
        # and no challenge; the verifier enforces the path secret and the
        # delivery key binds the extracted event id (or raw-body hash).
        specs.update(secret_url_trigger_native_specs())
        _PRESET_PROVIDERS = specs
    return _PRESET_PROVIDERS

#: Trigger keys that cannot use the signed-webhook runtime at all because they
#: require a long-lived consumer, filesystem watcher, or database listener.
#: Reasons are intentionally specific so the catalog does not advertise a fake
#: inbound webhook.
UNSUPPORTED_NATIVE_PROVIDER_KEYS: dict[str, str] = {
    "amqp_trigger": (
        "AMQP requires a broker consumer with queue declaration, delivery "
        "acknowledgement, and reconnect handling, not an inbound HTTP webhook."
    ),
    "kafka_trigger": (
        "Kafka requires a consumer-group subscription loop with offset "
        "checkpointing instead of a signed HTTP delivery."
    ),
    "local_file_trigger": (
        "Local File requires a filesystem watcher (watchdog/inotify) and "
        "add/change/unlink event delivery."
    ),
    "mqtt_trigger": (
        "MQTT requires a long-lived broker connection with topic subscription "
        "and message dispatch."
    ),
    "postgres_trigger": (
        "PostgreSQL requires a LISTEN/NOTIFY listener or change-table cursor, "
        "not an HTTP callback."
    ),
    "rabbit_m_q_trigger": (
        "RabbitMQ requires a queue consumer with delivery acknowledgement and "
        "reconnect handling."
    ),
    "redis_trigger": (
        "Redis requires a pub/sub or keyspace-notification listener rather "
        "than a signed HTTP delivery."
    ),
    "sse_trigger": (
        "SSE requires a long-lived text/event-stream client with reconnect and "
        "cursor handling."
    ),
}


def get_preset_native_provider(node_type: str) -> NativeProviderSpec | None:
    """Return the adapted Phase 44/45 preset spec for ``node_type``, if any."""
    return preset_native_provider_specs().get(str(node_type or ""))


_HANDSHAKE_PROVIDERS: dict[str, NativeProviderSpec] | None = None


def handshake_native_provider_specs() -> dict[str, NativeProviderSpec]:
    """Adapt the Phase 47 handshake presets to :class:`NativeProviderSpec`.

    Keap, Strava and Clockify keep their richer preset contract (POST
    handshake, GET challenge, RS256 JWT) in
    :mod:`app.triggers.native_handshake_triggers`.  The public receiver calls
    that module directly for POST handshakes; this adapter makes the same
    verifier and delivery key visible to ``get_native_provider`` and to the
    node factory without mutating the Phase 44/45 preset catalogs.
    """
    global _HANDSHAKE_PROVIDERS
    if _HANDSHAKE_PROVIDERS is None:
        from app.triggers.native_handshake_triggers import (
            webhook_preset_overrides,
        )

        _HANDSHAKE_PROVIDERS = {
            preset.node_type: NativeProviderSpec(**preset.native_spec_kwargs())
            for preset in webhook_preset_overrides().values()
        }
    return _HANDSHAKE_PROVIDERS


def get_native_provider(node_type: str) -> NativeProviderSpec | None:
    """Look up a first-wave provider, a Phase 44/45 preset or a handshake preset."""
    key = str(node_type or "")
    return (
        IMPLEMENTED_PROVIDERS.get(key)
        or get_preset_native_provider(key)
        or handshake_native_provider_specs().get(key)
    )


def native_provider_delivery_key(
    node_type: str,
    headers: Mapping[str, str],
    raw: bytes,
    params: Mapping[str, Any],
) -> str | None:
    """Stable idempotency value for a provider delivery.

    Prefer the provider's event id.  If the body has none, bind the exact
    request body so a replayed request cannot create a second execution.
    """
    spec = get_native_provider(node_type)
    if spec is None:
        return None
    normalized = {str(k).lower(): str(v) for k, v in headers.items()}
    try:
        value = spec.event_id(normalized, raw, params)
    except Exception:
        value = None
    if value is None:
        value = "body-sha256:" + hashlib.sha256(raw).hexdigest()
    return str(value)


def create_native_trigger_node_class(
    spec: NativeProviderSpec,
    *,
    base_class: type,
    parameters_schema: type,
    module_name: str,
) -> type:
    """Build the node class for a provider spec.

    The generated class is a real ``WebhookTriggerNode`` subclass and runs
    through the existing public webhook receiver/execution pipeline.
    """
    attrs = {
        "node_type": spec.node_type,
        "display_name": spec.display_name,
        "description": spec.description,
        "category": "Triggers",
        "icon": spec.icon,
        "parameters_schema": parameters_schema,
        "__module__": module_name,
        "__doc__": spec.description,
    }
    return type(spec.class_name, (base_class,), attrs)
