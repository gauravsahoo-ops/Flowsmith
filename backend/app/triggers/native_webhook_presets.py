"""Native webhook trigger presets for the remaining provider aliases (Phase 44, W22).

This module is deliberately independent of FastAPI and of the node registry so
that the public webhook receiver and node registration code can import it
without cycles.  Each :class:`WebhookPresetSpec` binds:

* the trigger node type and catalog metadata,
* a verifier for the provider's documented signature/token contract,
* the credential/config fields the verifier needs,
* an extractor for the provider's stable delivery/event id, and
* an optional handshake/challenge response.

The verifier accepts any context object exposing the same attributes as
:class:`WebhookPresetContext` (``raw_body``, ``headers``, ``method``, ``url``,
``query``, ``params``, ``now``, ``header()`` and ``param()``).  That makes it
compatible with ``app.triggers.native_providers.VerificationContext`` and the
existing native runtime.

Integration order for a receiver:

1. If ``spec.challenge_response(ctx)`` returns a challenge, answer it and do
   not start an execution.  A challenge may also ask the runtime to store the
   handshake secret (Asana/Notion).
2. Otherwise call ``spec.verify(ctx)``.  It raises
   :class:`WebhookPresetVerificationError` for missing/invalid credentials,
   missing signatures, stale timestamps, or malformed payloads.
3. Use ``spec.delivery_key(ctx)`` for idempotency.  It always falls back to a
   body hash when the provider has no stable event id, so a request can never
   become an unkeyed replay.

There is no ``trust_all``/``skip_verification`` option anywhere in this module.
A provider without a documented signature or token contract is listed in
:data:`UNSUPPORTED_WEBHOOK_PRESETS` with a concrete reason.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
import time
import zlib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Callable, Mapping

if TYPE_CHECKING:
    from cryptography.hazmat.primitives.asymmetric import rsa
from urllib.parse import parse_qsl, urlparse

__all__ = [
    "ALL_WEBHOOK_PRESET_KEYS",
    "IMPLEMENTED_WEBHOOK_PRESETS",
    "PRESET_KEYS_SKIPPED_BY_NATIVE_PROVIDERS",
    "PRIORITY_WEBHOOK_PRESET_KEYS",
    "UNSUPPORTED_WEBHOOK_PRESETS",
    "VENDOR_WEBHOOK_PRESET_KEYS",
    "PresetCredentialField",
    "WebhookChallenge",
    "WebhookPresetContext",
    "WebhookPresetResult",
    "WebhookPresetSpec",
    "WebhookPresetVerificationError",
    "get_webhook_preset",
    "handle_webhook_preset",
    "webhook_preset_delivery_key",
]


if TYPE_CHECKING:
    from app.triggers.native_providers import NativeProviderVerificationError as _NativeVerificationError
else:
    try:  # Keep the exception catchable by the native runtime.
        from app.triggers.native_providers import (
            NativeProviderVerificationError as _NativeVerificationError,
        )
    except Exception:  # pragma: no cover - defensive during parallel workstreams
        _NativeVerificationError = ValueError


class WebhookPresetVerificationError(_NativeVerificationError):
    """A preset webhook failed authentication, freshness, or shape checks."""


# ---------------------------------------------------------------------------
# Keys and provider metadata
# ---------------------------------------------------------------------------

PRIORITY_WEBHOOK_PRESET_KEYS: tuple[str, ...] = (
    "asana_trigger",
    "aws_sns_trigger",
    "databricks_trigger",
    "jira_trigger",
    "netlify_trigger",
    "pay_pal_trigger",
    "venafi_tls_protect_cloud_trigger",
    "webflow_trigger",
    "wise_trigger",
)

VENDOR_WEBHOOK_PRESET_KEYS: tuple[str, ...] = (
    "active_campaign_trigger",
    "acuity_scheduling_trigger",
    "affinity_trigger",
    "autopilot_trigger",
    "bitbucket_trigger",
    "brevo_trigger",
    "cal_trigger",
    "chargebee_trigger",
    "cisco_webex_trigger",
    "click_up_trigger",
    "clockify_trigger",
    "convert_kit_trigger",
    "copper_trigger",
    "customer_io_trigger",
    "emelia_trigger",
    "eventbrite_trigger",
    "figma_trigger",
    "flow_trigger",
    "form_io_trigger",
    "formstack_trigger",
    "get_response_trigger",
    "gumroad_trigger",
    "help_scout_trigger",
    "invoice_ninja_trigger",
    "jot_form_trigger",
    "keap_trigger",
    "ko_bo_toolbox_trigger",
    "lemlist_trigger",
    "linear_trigger",
    "lone_scale_trigger",
    "mailchimp_trigger",
    "mailer_lite_trigger",
    "mailjet_trigger",
    "mautic_trigger",
    "notion_trigger",
    "onfleet_trigger",
    "pipedrive_trigger",
    "postmark_trigger",
    "pushcut_trigger",
    "sea_table_trigger",
    "strava_trigger",
    "survey_monkey_trigger",
    "taiga_trigger",
    "the_hive_project_trigger",
    "the_hive_trigger",
    "toggl_trigger",
    "trello_trigger",
    "woo_commerce_trigger",
    "workable_trigger",
    "wufoo_trigger",
    "zendesk_trigger",
)

ALL_WEBHOOK_PRESET_KEYS: tuple[str, ...] = PRIORITY_WEBHOOK_PRESET_KEYS + VENDOR_WEBHOOK_PRESET_KEYS
_ALL_KEY_SET = frozenset(ALL_WEBHOOK_PRESET_KEYS)

try:  # Read-only collision guard; another workstream owns this module.
    from app.triggers.native_providers import (  # type: ignore
        IMPLEMENTED_PROVIDERS as _NATIVE_IMPLEMENTED_PROVIDERS,
    )
except Exception:  # pragma: no cover - defensive during parallel workstreams
    _NATIVE_IMPLEMENTED_PROVIDERS = {}


# ---------------------------------------------------------------------------
# Context and result types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WebhookPresetContext:
    """Raw request data handed to a preset verifier."""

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
            raise WebhookPresetVerificationError("Webhook body must be UTF-8 form data.") from exc
        fields: dict[str, str] = {}
        for key, value in parse_qsl(text, keep_blank_values=True):
            fields.setdefault(key, value)
        return fields


@dataclass(frozen=True)
class WebhookChallenge:
    """A handshake response the receiver must send without executing work."""

    status_code: int = 200
    body: str = ""
    headers: Mapping[str, str] = field(default_factory=dict)
    content_type: str = "text/plain; charset=utf-8"
    store_secret: str | None = None
    action_url: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PresetCredentialField:
    """A config value the verifier needs, surfaced to the node UI."""

    name: str
    label: str
    required: bool = True
    secret: bool = False
    description: str = ""


@dataclass(frozen=True)
class WebhookPresetResult:
    """Outcome of :func:`handle_webhook_preset`."""

    spec: "WebhookPresetSpec"
    challenge: WebhookChallenge | None = None
    delivery_key: str | None = None

    @property
    def is_challenge(self) -> bool:
        return self.challenge is not None


Verifier = Callable[[WebhookPresetContext], None]
EventIdExtractor = Callable[[Mapping[str, str], bytes, Mapping[str, Any]], str | None]
ChallengeVerifier = Callable[[WebhookPresetContext], WebhookChallenge | None]
GetChallengeVerifier = Callable[[Mapping[str, str], Mapping[str, Any]], str]


@dataclass(frozen=True)
class WebhookPresetSpec:
    """Everything a receiver needs to treat a vendor alias as native."""

    node_type: str
    display_name: str
    category: str
    description: str
    signature_scheme: str
    verifier: Verifier
    event_id: EventIdExtractor
    credentials: tuple[PresetCredentialField, ...] = ()
    challenge: ChallengeVerifier | None = None
    get_challenge: GetChallengeVerifier | None = None
    transport: str = "json"
    default_tolerance_seconds: int = 300
    docs_url: str = ""
    icon: str = "webhook"

    @property
    def class_name(self) -> str:
        return "".join(part.capitalize() for part in self.node_type.split("_")) + "Node"

    def native_spec_kwargs(self) -> dict[str, Any]:
        """Keyword arguments for ``NativeProviderSpec`` (native_providers.py).

        The native GET challenge contract is query-only, so only providers with
        a GET handshake expose a ``challenge`` here.  POST handshakes (Asana,
        Notion, WooCommerce, Toggl, SNS confirmation) must be handled by
        ``challenge_response(ctx)`` before verification in the POST receiver.
        """
        return {
            "node_type": self.node_type,
            "display_name": self.display_name,
            "description": self.description,
            "signature_scheme": self.signature_scheme,
            "verifier": self.verifier,
            "event_id": self.event_id,
            "challenge": self.get_challenge,
            "class_name": self.class_name,
            "icon": self.icon,
            "default_tolerance_seconds": self.default_tolerance_seconds,
        }

    def verify(self, ctx: WebhookPresetContext) -> None:
        self.verifier(ctx)

    def challenge_response(self, ctx: WebhookPresetContext) -> WebhookChallenge | None:
        if self.challenge is None:
            return None
        return self.challenge(ctx)

    def delivery_key(self, ctx: WebhookPresetContext) -> str | None:
        return webhook_preset_delivery_key(self.node_type, ctx.headers, ctx.raw_body, ctx.params)


# ---------------------------------------------------------------------------
# Small parsing helpers
# ---------------------------------------------------------------------------


def _json_dict(ctx: WebhookPresetContext, provider: str) -> dict[str, Any]:
    data = _json_or_none(ctx.raw_body)
    if not isinstance(data, dict):
        raise WebhookPresetVerificationError(f"{provider} webhook body must be a JSON object.")
    return data


def _secret(ctx: WebhookPresetContext, provider: str) -> str:
    value = ctx.param("secret")
    if not value:
        raise WebhookPresetVerificationError(f"{provider} webhook secret is not configured on the trigger node.")
    return value


def _required_param(ctx: WebhookPresetContext, name: str, provider: str) -> str:
    value = ctx.param(name)
    if not value:
        raise WebhookPresetVerificationError(f"{provider} webhook parameter '{name}' is required.")
    return value


def _required_header(ctx: WebhookPresetContext, name: str) -> str:
    value = ctx.header(name)
    if not value:
        raise WebhookPresetVerificationError(f"Missing {name} header.")
    return value


def _tolerance(ctx: WebhookPresetContext, default: int) -> int:
    raw = ctx.params.get("timestamp_tolerance_seconds")
    if raw is None or str(raw).strip() == "":
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(0, min(value, 86_400))


def _check_epoch(
    ctx: WebhookPresetContext,
    value: str | int,
    tolerance: int,
    provider: str,
    *,
    unit: str = "s",
) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise WebhookPresetVerificationError(f"Invalid {provider} webhook timestamp.") from exc
    if tolerance <= 0:
        return parsed
    now = ctx.now * 1000 if unit == "ms" else ctx.now
    limit = tolerance * 1000 if unit == "ms" else tolerance
    if abs(now - parsed) > limit:
        raise WebhookPresetVerificationError(f"{provider} webhook timestamp expired (replay protection).")
    return parsed


def _parse_iso8601(value: str, provider: str) -> float:
    text = str(value or "").strip()
    if not text:
        raise WebhookPresetVerificationError(f"Missing {provider} webhook timestamp.")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise WebhookPresetVerificationError(f"Invalid {provider} webhook timestamp.") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


def _check_iso8601(
    ctx: WebhookPresetContext,
    value: str,
    tolerance: int,
    provider: str,
) -> float:
    parsed = _parse_iso8601(value, provider)
    if tolerance > 0 and abs(ctx.now - parsed) > tolerance:
        raise WebhookPresetVerificationError(f"{provider} webhook timestamp expired (replay protection).")
    return parsed


def _constant_time(value: str, expected: str) -> bool:
    return hmac.compare_digest(value.encode("utf-8"), expected.encode("utf-8"))


def _b64url_decode(value: str) -> bytes:
    text = str(value or "").strip().replace("-", "+").replace("_", "/")
    text += "=" * (-len(text) % 4)
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise WebhookPresetVerificationError("Invalid base64url value.") from exc


def _b64url_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _strip_hash_prefix(value: str, *, allowed: tuple[str, ...] = ("sha1", "sha256")) -> tuple[str, str]:
    """Return ``(method, digest)`` for WebSub-style ``method=digest`` headers."""
    text = value.strip()
    method, sep, digest = text.partition("=")
    if sep and method.lower() in allowed:
        return method.lower(), digest.strip()
    return "sha256", text


def _hmac_hex(secret: str, body: bytes, algorithm: str = "sha256", *, key: bytes | None = None) -> str:
    hash_fn = {
        "sha1": hashlib.sha1,
        "sha256": hashlib.sha256,
        "sha512": hashlib.sha512,
    }[algorithm]
    material = key if key is not None else secret.encode("utf-8")
    return hmac.new(material, body, hash_fn).hexdigest()


def _hmac_b64(secret: str, body: bytes, algorithm: str = "sha256", *, key: bytes | None = None) -> str:
    hash_fn = {
        "sha1": hashlib.sha1,
        "sha256": hashlib.sha256,
        "sha512": hashlib.sha512,
    }[algorithm]
    material = key if key is not None else secret.encode("utf-8")
    return base64.b64encode(hmac.new(material, body, hash_fn).digest()).decode("ascii")


def _verify_hex_hmac(
    ctx: WebhookPresetContext,
    provider: str,
    header: str,
    *,
    algorithm: str = "sha256",
    prefix: str | None = None,
    over: bytes | None = None,
    key: bytes | None = None,
) -> None:
    secret = _secret(ctx, provider)
    provided = _required_header(ctx, header)
    if prefix:
        if not provided.startswith(prefix):
            raise WebhookPresetVerificationError(f"Invalid {header} prefix for {provider}.")
        provided = provided[len(prefix) :]
    else:
        method, digest = _strip_hash_prefix(provided)
        algorithm = method if method in {"sha1", "sha256"} else algorithm
        provided = digest
    expected = _hmac_hex(secret, over if over is not None else ctx.raw_body, algorithm, key=key)
    if not hmac.compare_digest(expected, provided.strip().lower()):
        raise WebhookPresetVerificationError(f"Invalid {provider} webhook signature.")


def _verify_b64_hmac(
    ctx: WebhookPresetContext,
    provider: str,
    header: str,
    *,
    algorithm: str = "sha256",
    over: bytes | None = None,
) -> None:
    secret = _secret(ctx, provider)
    provided = _required_header(ctx, header)
    expected = _hmac_b64(secret, over if over is not None else ctx.raw_body, algorithm)
    if not hmac.compare_digest(expected, provided.strip()):
        raise WebhookPresetVerificationError(f"Invalid {provider} webhook signature.")


def _basic_auth_parts(ctx: WebhookPresetContext, provider: str) -> tuple[str, str]:
    username = _required_param(ctx, "username", provider)
    password = _required_param(ctx, "password", provider)
    return username, password


def _verify_basic_auth(ctx: WebhookPresetContext, provider: str) -> None:
    username, password = _basic_auth_parts(ctx, provider)
    provided = _required_header(ctx, "authorization")
    if not provided.lower().startswith("basic "):
        raise WebhookPresetVerificationError(f"Invalid {provider} webhook authorization scheme.")
    try:
        decoded = base64.b64decode(provided[6:].strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError) as exc:
        raise WebhookPresetVerificationError(f"Invalid {provider} webhook authorization header.") from exc
    received_user, separator, received_password = decoded.partition(":")
    if not separator:
        raise WebhookPresetVerificationError(f"Invalid {provider} webhook authorization header.")
    if not (hmac.compare_digest(received_user, username) and hmac.compare_digest(received_password, password)):
        raise WebhookPresetVerificationError(f"Invalid {provider} webhook credentials.")


def _verify_chargebee(ctx: WebhookPresetContext) -> None:
    _verify_basic_auth(ctx, "Chargebee")


def _verify_pipedrive(ctx: WebhookPresetContext) -> None:
    _verify_basic_auth(ctx, "Pipedrive")


def _verify_postmark(ctx: WebhookPresetContext) -> None:
    _verify_basic_auth(ctx, "Postmark")


# ---------------------------------------------------------------------------
# Signature verifiers
# ---------------------------------------------------------------------------


def _verify_asana(ctx: WebhookPresetContext) -> None:
    """Asana: hex HMAC-SHA256 over the raw body using X-Hook-Secret."""
    secret = _secret(ctx, "Asana")
    provided = _required_header(ctx, "x-hook-signature")
    expected = hmac.new(secret.encode("utf-8"), ctx.raw_body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, provided.strip().lower()):
        raise WebhookPresetVerificationError("Invalid Asana webhook signature.")


def _verify_databricks(ctx: WebhookPresetContext) -> None:
    """Databricks Model Registry: hex HMAC-SHA256 in X-Databricks-Signature."""
    _verify_hex_hmac(ctx, "Databricks", "x-databricks-signature")


def _verify_jira(ctx: WebhookPresetContext) -> None:
    """Jira admin webhooks: WebSub ``sha256=<hex>`` over the raw body."""
    _verify_hex_hmac(ctx, "Jira", "x-hub-signature")


def _verify_bitbucket(ctx: WebhookPresetContext) -> None:
    """Bitbucket Cloud: WebSub ``sha256=<hex>`` over the raw body."""
    _verify_hex_hmac(ctx, "Bitbucket", "x-hub-signature")


def _verify_notion(ctx: WebhookPresetContext) -> None:
    """Notion: ``sha256=<hex>`` HMAC keyed by the verification_token."""
    _verify_hex_hmac(ctx, "Notion", "x-notion-signature")


def _verify_seatable(ctx: WebhookPresetContext) -> None:
    """SeaTable: ``sha256=<hex>`` HMAC over the raw body."""
    _verify_hex_hmac(ctx, "SeaTable", "x-seatable-signature")


def _verify_toggl(ctx: WebhookPresetContext) -> None:
    """Toggl: ``sha256=<hex>`` HMAC over the raw body plus timestamp check."""
    _verify_hex_hmac(ctx, "Toggl", "x-webhook-signature-256")
    data = _json_or_none(ctx.raw_body)
    if not isinstance(data, dict):
        raise WebhookPresetVerificationError("Toggl webhook body must be a JSON object.")
    timestamp = data.get("timestamp")
    if timestamp not in (None, ""):
        _check_iso8601(ctx, str(timestamp), _tolerance(ctx, 60), "Toggl")
    elif _tolerance(ctx, 60) > 0:
        raise WebhookPresetVerificationError("Missing Toggl webhook timestamp.")


def _verify_cal(ctx: WebhookPresetContext) -> None:
    """Cal.com: bare lowercase hex HMAC-SHA256 in x-cal-signature-256."""
    _verify_hex_hmac(ctx, "Cal.com", "x-cal-signature-256")


def _verify_clickup(ctx: WebhookPresetContext) -> None:
    """ClickUp: bare hex HMAC-SHA256 in X-Signature."""
    _verify_hex_hmac(ctx, "ClickUp", "x-signature")


def _verify_linear(ctx: WebhookPresetContext) -> None:
    """Linear: bare hex HMAC-SHA256 plus signed webhookTimestamp replay check."""
    _verify_hex_hmac(ctx, "Linear", "linear-signature")
    data = _json_or_none(ctx.raw_body)
    if not isinstance(data, dict):
        raise WebhookPresetVerificationError("Linear webhook body must be a JSON object.")
    timestamp = data.get("webhookTimestamp")
    if timestamp is None:
        raise WebhookPresetVerificationError("Missing Linear webhookTimestamp.")
    _check_epoch(ctx, timestamp, _tolerance(ctx, 60), "Linear", unit="ms")


def _verify_workable(ctx: WebhookPresetContext) -> None:
    """Workable: bare hex HMAC-SHA256 in X-Workable-Signature."""
    _verify_hex_hmac(ctx, "Workable", "x-workable-signature")


def _verify_acuity(ctx: WebhookPresetContext) -> None:
    """Acuity: base64 HMAC-SHA256 in x-acuity-signature."""
    _verify_b64_hmac(ctx, "Acuity", "x-acuity-signature")


def _verify_help_scout(ctx: WebhookPresetContext) -> None:
    """Help Scout: base64 HMAC-SHA1 in X-HelpScout-Signature."""
    _verify_b64_hmac(ctx, "Help Scout", "x-helpscout-signature", algorithm="sha1")


def _verify_woo(ctx: WebhookPresetContext) -> None:
    """WooCommerce: base64 HMAC-SHA256 in X-WC-Webhook-Signature."""
    _verify_b64_hmac(ctx, "WooCommerce", "x-wc-webhook-signature")


def _verify_zendesk(ctx: WebhookPresetContext) -> None:
    """Zendesk: base64 HMAC-SHA256 over timestamp + raw body."""
    secret = _secret(ctx, "Zendesk")
    signature = _required_header(ctx, "x-zendesk-webhook-signature")
    timestamp = _required_header(ctx, "x-zendesk-webhook-signature-timestamp")
    _check_iso8601(ctx, timestamp, _tolerance(ctx, 300), "Zendesk")
    expected = base64.b64encode(
        hmac.new(
            secret.encode("utf-8"),
            timestamp.encode("utf-8") + ctx.raw_body,
            hashlib.sha256,
        ).digest()
    ).decode("ascii")
    if not hmac.compare_digest(expected, signature):
        raise WebhookPresetVerificationError("Invalid Zendesk webhook signature.")


def _verify_customer_io(ctx: WebhookPresetContext) -> None:
    """Customer.io: hex HMAC-SHA256 over ``v0:<timestamp>:<body>``."""
    secret = _secret(ctx, "Customer.io")
    signature = _required_header(ctx, "x-cio-signature")
    timestamp = _required_header(ctx, "x-cio-timestamp")
    _check_epoch(ctx, timestamp, _tolerance(ctx, 300), "Customer.io")
    material = f"v0:{timestamp}:".encode("utf-8") + ctx.raw_body
    expected = hmac.new(secret.encode("utf-8"), material, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature.strip().lower()):
        raise WebhookPresetVerificationError("Invalid Customer.io webhook signature.")


def _verify_gumroad(ctx: WebhookPresetContext) -> None:
    """Gumroad: ``t=<unix>,v1=<hex>`` HMAC-SHA256 over ``t.body``."""
    _verify_timestamped_v1(ctx, "Gumroad", "x-gumroad-signature")


def _verify_mailchimp(ctx: WebhookPresetContext) -> None:
    """Mailchimp: ``t=<unix>,v1=<hex>`` HMAC-SHA256 over ``t.body``."""
    _verify_timestamped_v1(ctx, "Mailchimp", "x-mailchimp-signature")


def _verify_timestamped_v1(
    ctx: WebhookPresetContext,
    provider: str,
    header: str,
) -> None:
    secret = _secret(ctx, provider)
    provided = _required_header(ctx, header)
    parts: dict[str, str] = {}
    for piece in provided.split(","):
        key, separator, value = piece.partition("=")
        if separator:
            parts.setdefault(key.strip(), value.strip())
    timestamp = parts.get("t", "")
    signature = parts.get("v1", "")
    if not timestamp or not signature:
        raise WebhookPresetVerificationError(f"Invalid {header} header for {provider}.")
    _check_epoch(ctx, timestamp, _tolerance(ctx, 300), provider)
    material = f"{timestamp}.".encode("utf-8") + ctx.raw_body
    expected = hmac.new(secret.encode("utf-8"), material, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature.lower()):
        raise WebhookPresetVerificationError(f"Invalid {provider} webhook signature.")


def _verify_mailer_lite(ctx: WebhookPresetContext) -> None:
    """MailerLite v2 (Signature, hex) or classic (X-MailerLite-Signature, b64)."""
    secret = _secret(ctx, "MailerLite")
    modern = ctx.header("signature")
    legacy = ctx.header("x-mailerlite-signature")
    if modern:
        expected = hmac.new(secret.encode("utf-8"), ctx.raw_body, hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected, modern.lower()):
            return
        raise WebhookPresetVerificationError("Invalid MailerLite webhook signature.")
    if legacy:
        expected = base64.b64encode(hmac.new(secret.encode("utf-8"), ctx.raw_body, hashlib.sha256).digest()).decode(
            "ascii"
        )
        if hmac.compare_digest(expected, legacy):
            return
        raise WebhookPresetVerificationError("Invalid MailerLite webhook signature.")
    raise WebhookPresetVerificationError("Missing Signature or X-MailerLite-Signature header.")


def _verify_onfleet(ctx: WebhookPresetContext) -> None:
    """Onfleet: hex HMAC-SHA512 keyed by the hex-decoded secret."""
    secret_hex = _secret(ctx, "Onfleet")
    try:
        key = bytes.fromhex(secret_hex)
    except ValueError as exc:
        raise WebhookPresetVerificationError("Onfleet webhook secret must be a hexadecimal string.") from exc
    if not key or len(secret_hex) % 2:
        raise WebhookPresetVerificationError("Onfleet webhook secret must be a non-empty hexadecimal string.")
    provided = _required_header(ctx, "x-onfleet-signature")
    expected = hmac.new(key, ctx.raw_body, hashlib.sha512).hexdigest()
    if not hmac.compare_digest(expected, provided.strip().lower()):
        raise WebhookPresetVerificationError("Invalid Onfleet webhook signature.")


def _verify_webex(ctx: WebhookPresetContext) -> None:
    """Webex: prefer X-Webex-Signature SHA-256/512, fall back to SHA-1 header."""
    secret = _secret(ctx, "Webex")
    modern = ctx.header("x-webex-signature")
    if modern:
        pairs: dict[str, str] = {}
        for piece in modern.split(","):
            key, separator, value = piece.partition("=")
            if separator:
                pairs[key.strip().upper()] = value.strip().lower()
        for label, algorithm in (("SHA-256", "sha256"), ("SHA-512", "sha512")):
            provided = pairs.get(label, "")
            if not provided:
                continue
            expected = _hmac_hex(secret, ctx.raw_body, algorithm)
            if hmac.compare_digest(expected, provided):
                break
        else:
            raise WebhookPresetVerificationError("Invalid Webex webhook signature.")
    else:
        provided = _required_header(ctx, "x-spark-signature")
        expected = _hmac_hex(secret, ctx.raw_body, "sha1")
        if not hmac.compare_digest(expected, provided.strip().lower()):
            raise WebhookPresetVerificationError("Invalid Webex webhook signature.")
    data = _json_or_none(ctx.raw_body)
    if isinstance(data, dict) and data.get("timestamp"):
        _check_iso8601(ctx, str(data["timestamp"]), _tolerance(ctx, 300), "Webex")


def _verify_active_campaign(ctx: WebhookPresetContext) -> None:
    """ActiveCampaign: user-configured custom signature header (HMAC-SHA256)."""
    secret = _secret(ctx, "ActiveCampaign")
    header = _required_param(ctx, "signature_header", "ActiveCampaign")
    provided = ctx.header(header)
    if not provided:
        raise WebhookPresetVerificationError(f"Missing {header} header for ActiveCampaign.")
    digest = hmac.new(secret.encode("utf-8"), ctx.raw_body, hashlib.sha256).digest()
    if hmac.compare_digest(digest.hex(), provided.strip().lower()):
        return
    encoded = base64.b64encode(digest).decode("ascii")
    if hmac.compare_digest(encoded, provided.strip()):
        return
    raise WebhookPresetVerificationError("Invalid ActiveCampaign webhook signature.")


def _verify_brevo(ctx: WebhookPresetContext) -> None:
    """Brevo: Bearer token or HTTP Basic credentials configured at registration."""
    token = ctx.param("auth_token")
    if token:
        provided = _required_header(ctx, "authorization")
        if not provided.lower().startswith("bearer "):
            raise WebhookPresetVerificationError("Invalid Brevo webhook authorization scheme.")
        if not hmac.compare_digest(provided[7:].strip(), token):
            raise WebhookPresetVerificationError("Invalid Brevo webhook token.")
        return
    _verify_basic_auth(ctx, "Brevo")


def _verify_figma(ctx: WebhookPresetContext) -> None:
    """Figma: passcode echoed in the JSON body (documented verification)."""
    expected = _required_param(ctx, "passcode", "Figma")
    data = _json_dict(ctx, "Figma")
    provided = data.get("passcode")
    if provided is None:
        raise WebhookPresetVerificationError("Missing Figma webhook passcode.")
    if not _constant_time(str(provided), expected):
        raise WebhookPresetVerificationError("Invalid Figma webhook passcode.")


def _verify_lemlist(ctx: WebhookPresetContext) -> None:
    """Lemlist: shared secret echoed in the JSON body."""
    expected = _secret(ctx, "Lemlist")
    data = _json_dict(ctx, "Lemlist")
    provided = data.get("secret")
    if provided is None:
        raise WebhookPresetVerificationError("Missing Lemlist webhook secret.")
    if not _constant_time(str(provided), expected):
        raise WebhookPresetVerificationError("Invalid Lemlist webhook secret.")


def _verify_netlify(ctx: WebhookPresetContext) -> None:
    """Netlify: HS256 JWS with iss=netlify and a SHA-256 body claim."""
    secret = _secret(ctx, "Netlify")
    token = _required_header(ctx, "x-webhook-signature")
    parts = token.split(".")
    if len(parts) != 3:
        raise WebhookPresetVerificationError("Invalid Netlify webhook JWS format.")
    header_b64, payload_b64, signature_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected = _b64url_encode(hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest())
    if not hmac.compare_digest(expected, signature_b64):
        raise WebhookPresetVerificationError("Invalid Netlify webhook signature.")
    try:
        header = json.loads(_b64url_decode(header_b64))
        payload = json.loads(_b64url_decode(payload_b64))
    except (ValueError, TypeError, UnicodeDecodeError) as exc:
        raise WebhookPresetVerificationError("Invalid Netlify webhook JWS payload.") from exc
    if not isinstance(header, dict) or header.get("alg") != "HS256":
        raise WebhookPresetVerificationError("Netlify webhook JWS must use HS256.")
    if not isinstance(payload, dict):
        raise WebhookPresetVerificationError("Invalid Netlify webhook JWS payload.")
    if payload.get("iss") != "netlify":
        raise WebhookPresetVerificationError("Invalid Netlify webhook JWS issuer.")
    expected_digest = hashlib.sha256(ctx.raw_body).hexdigest()
    claim = str(payload.get("sha256") or "").lower()
    if not hmac.compare_digest(expected_digest, claim):
        raise WebhookPresetVerificationError("Netlify webhook body hash does not match its JWS claim.")


def _load_public_key(pem: str) -> rsa.RSAPublicKey:
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    raw = pem.encode("utf-8")
    key: Any = None
    try:
        certificate = x509.load_pem_x509_certificate(raw)
        key = certificate.public_key()
    except ValueError:
        pass
    if key is None:
        try:
            key = serialization.load_pem_public_key(raw)
        except ValueError as exc:
            raise WebhookPresetVerificationError("Configured certificate/public key is not valid PEM.") from exc
    if not isinstance(key, rsa.RSAPublicKey):
        raise WebhookPresetVerificationError("Configured certificate/public key must be an RSA key.")
    return key


_CERT_CACHE: dict[str, str] = {}


def _fetch_certificate(
    url: str,
    host_check: Callable[[str], bool],
    provider: str,
) -> str:
    """Fetch a provider certificate over HTTPS with an explicit host check."""
    import urllib.request
    from urllib.error import URLError

    parsed = urlparse(str(url or ""))
    if parsed.scheme != "https" or not host_check(parsed.hostname or ""):
        raise WebhookPresetVerificationError(f"{provider} certificate URL is not an allowed HTTPS host.")
    cache_key = parsed.geturl()
    cached = _CERT_CACHE.get(cache_key)
    if cached is not None:
        return cached
    request = urllib.request.Request(
        cache_key,
        headers={"User-Agent": "Flowsmith-Webhook-Verifier/1.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            final = urlparse(response.geturl())
            if final.scheme != "https" or not host_check(final.hostname or ""):
                raise WebhookPresetVerificationError(f"{provider} certificate URL redirected to an untrusted host.")
            data = response.read(65_537)
    except WebhookPresetVerificationError:
        raise
    except (URLError, OSError, ValueError) as exc:
        raise WebhookPresetVerificationError(f"Could not download {provider} signing certificate.") from exc
    if len(data) > 65_536:
        raise WebhookPresetVerificationError(f"{provider} signing certificate is too large.")
    try:
        pem = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise WebhookPresetVerificationError(f"{provider} signing certificate is not UTF-8 PEM.") from exc
    if len(_CERT_CACHE) >= 32:
        _CERT_CACHE.clear()
    _CERT_CACHE[cache_key] = pem
    return pem


def _sns_cert_host(hostname: str) -> bool:
    return bool(re.fullmatch(r"sns\.[a-zA-Z0-9\-]{3,}\.amazonaws\.com(\.cn)?", hostname or ""))


_PAYPAL_CERT_HOSTS = frozenset(
    {
        "api.paypal.com",
        "api.sandbox.paypal.com",
        "api-m.paypal.com",
        "api-m.sandbox.paypal.com",
    }
)


def _paypal_cert_host(hostname: str) -> bool:
    return (hostname or "").lower() in _PAYPAL_CERT_HOSTS


def _sns_canonical(data: Mapping[str, Any]) -> bytes:
    message_type = str(data.get("Type") or "")
    if message_type == "Notification":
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
        if key not in data or data[key] is None:
            continue
        parts.append(key)
        parts.append(str(data[key]))
    return ("\n".join(parts) + "\n").encode("utf-8")


def _verify_sns(ctx: WebhookPresetContext) -> None:
    """AWS SNS: RSA signature over the canonical message field set."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    data = _json_dict(ctx, "AWS SNS")
    topic_arn = _required_param(ctx, "topic_arn", "AWS SNS")
    if str(data.get("TopicArn") or "") != topic_arn:
        raise WebhookPresetVerificationError("AWS SNS TopicArn does not match the configured topic_arn.")
    message_type = str(data.get("Type") or "")
    if message_type not in {
        "Notification",
        "SubscriptionConfirmation",
        "UnsubscribeConfirmation",
    }:
        raise WebhookPresetVerificationError("Unsupported AWS SNS message Type.")
    version = str(data.get("SignatureVersion") or "")
    if version not in {"1", "2"}:
        raise WebhookPresetVerificationError("AWS SNS SignatureVersion must be 1 or 2.")
    signature = str(data.get("Signature") or "").strip()
    if not signature:
        raise WebhookPresetVerificationError("Missing AWS SNS Signature.")
    pem = ctx.param("signing_certificate_pem") or ctx.param("certificate_pem")
    if not pem:
        cert_url = str(data.get("SigningCertURL") or "").strip()
        if not cert_url:
            raise WebhookPresetVerificationError("Missing AWS SNS SigningCertURL.")
        pem = _fetch_certificate(cert_url, _sns_cert_host, "AWS SNS")
    public_key = _load_public_key(pem)
    algorithm = hashes.SHA1() if version == "1" else hashes.SHA256()
    try:
        public_key.verify(
            base64.b64decode(signature.encode("ascii"), validate=True),
            _sns_canonical(data),
            padding.PKCS1v15(),
            algorithm,
        )
    except (InvalidSignature, binascii.Error, ValueError) as exc:
        raise WebhookPresetVerificationError("Invalid AWS SNS message signature.") from exc
    tolerance = _tolerance(ctx, 0)
    if tolerance > 0:
        _check_iso8601(ctx, str(data.get("Timestamp") or ""), tolerance, "AWS SNS")


def _verify_paypal(ctx: WebhookPresetContext) -> None:
    """PayPal: RSA-SHA256 over transmissionId|time|webhookId|crc32."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    webhook_id = _required_param(ctx, "webhook_id", "PayPal")
    transmission_id = _required_header(ctx, "paypal-transmission-id")
    transmission_time = _required_header(ctx, "paypal-transmission-time")
    signature = _required_header(ctx, "paypal-transmission-sig")
    auth_algo = ctx.header("paypal-auth-algo")
    if auth_algo and auth_algo.lower() != "sha256withrsa":
        raise WebhookPresetVerificationError("Unsupported PayPal webhook auth algorithm.")
    _check_iso8601(ctx, transmission_time, _tolerance(ctx, 300), "PayPal")
    pem = ctx.param("certificate_pem") or ctx.param("paypal_certificate_pem")
    if not pem:
        cert_url = _required_header(ctx, "paypal-cert-url")
        pem = _fetch_certificate(cert_url, _paypal_cert_host, "PayPal")
    public_key = _load_public_key(pem)
    checksum = zlib.crc32(ctx.raw_body) & 0xFFFFFFFF
    material = (f"{transmission_id}|{transmission_time}|{webhook_id}|{checksum}").encode("utf-8")
    try:
        public_key.verify(
            base64.b64decode(signature.encode("ascii"), validate=True),
            material,
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
    except (InvalidSignature, binascii.Error, ValueError) as exc:
        raise WebhookPresetVerificationError("Invalid PayPal webhook transmission signature.") from exc


def _verify_venafi(ctx: WebhookPresetContext) -> None:
    """Venafi: base64url ``t:<unix>,s:`` prefix plus raw HMAC-SHA256 digest."""
    secret = _secret(ctx, "Venafi")
    header = _required_header(ctx, "vaas-signature")
    decoded = _b64url_decode(header)
    match = re.match(rb"^t:(\d+),s:", decoded)
    if not match:
        raise WebhookPresetVerificationError("Invalid VaaS-Signature prefix.")
    timestamp = int(match.group(1))
    _check_epoch(ctx, timestamp, _tolerance(ctx, 0), "Venafi")
    provided = decoded[match.end() :]
    expected = hmac.new(secret.encode("utf-8"), ctx.raw_body, hashlib.sha256).digest()
    if not hmac.compare_digest(provided, expected):
        raise WebhookPresetVerificationError("Invalid Venafi webhook signature.")


def _verify_webflow(ctx: WebhookPresetContext) -> None:
    """Webflow: hex HMAC-SHA256 over ``timestamp:raw_body`` (ms timestamp)."""
    secret = _secret(ctx, "Webflow")
    timestamp = _required_header(ctx, "x-webflow-timestamp")
    signature = _required_header(ctx, "x-webflow-signature")
    _check_epoch(ctx, timestamp, _tolerance(ctx, 300), "Webflow", unit="ms")
    material = f"{timestamp}:".encode("utf-8") + ctx.raw_body
    expected = hmac.new(secret.encode("utf-8"), material, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature.strip().lower()):
        raise WebhookPresetVerificationError("Invalid Webflow webhook signature.")


def _verify_wise(ctx: WebhookPresetContext) -> None:
    """Wise: RSA-SHA256 base64 signature over the raw body."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    signature = _required_header(ctx, "x-signature-sha256")
    pem = ctx.param("public_key_pem")
    if not pem:
        environment = (ctx.param("environment") or "production").lower()
        pem = WISE_SANDBOX_PUBLIC_KEY if environment in {"sandbox", "test"} else WISE_PRODUCTION_PUBLIC_KEY
    public_key = _load_public_key(pem)
    try:
        public_key.verify(
            base64.b64decode(signature.encode("ascii"), validate=True),
            ctx.raw_body,
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
    except (InvalidSignature, binascii.Error, ValueError) as exc:
        raise WebhookPresetVerificationError("Invalid Wise webhook signature.") from exc


# ---------------------------------------------------------------------------
# Challenge / handshake handlers
# ---------------------------------------------------------------------------


def _asana_challenge(ctx: WebhookPresetContext) -> WebhookChallenge | None:
    handshake = ctx.header("x-hook-secret")
    if not handshake or ctx.header("x-hook-signature"):
        return None
    return WebhookChallenge(
        status_code=200,
        body="",
        headers={"X-Hook-Secret": handshake},
        store_secret=handshake if not ctx.param("secret") else None,
        metadata={"provider": "asana", "handshake": True},
    )


def _notion_challenge(ctx: WebhookPresetContext) -> WebhookChallenge | None:
    if ctx.header("x-notion-signature"):
        return None
    data = _json_or_none(ctx.raw_body)
    if not isinstance(data, dict):
        return None
    token = data.get("verification_token")
    if not isinstance(token, str) or not token.strip():
        return None
    if len(token) > 4096:
        raise WebhookPresetVerificationError("Notion verification_token is too long.")
    return WebhookChallenge(
        status_code=200,
        body="",
        store_secret=None if ctx.param("secret") else token,
        metadata={"provider": "notion", "handshake": True},
    )


def _onfleet_challenge(ctx: WebhookPresetContext) -> WebhookChallenge | None:
    if str(ctx.method or "").upper() != "GET":
        return None
    check = str(ctx.query.get("check") or "").strip()
    if not check:
        return None
    if len(check) > 4096:
        raise WebhookPresetVerificationError("Onfleet validation check is too long.")
    return WebhookChallenge(
        status_code=200,
        body=check,
        content_type="text/plain; charset=utf-8",
        metadata={"provider": "onfleet", "handshake": True},
    )


def _onfleet_get_challenge(query: Mapping[str, str], params: Mapping[str, Any]) -> str:
    """Adapter for the native runtime's GET challenge route."""
    check = str(query.get("check") or "").strip()
    if not check:
        raise WebhookPresetVerificationError("Missing Onfleet validation check.")
    if len(check) > 4096:
        raise WebhookPresetVerificationError("Onfleet validation check is too long.")
    return check


def _woo_challenge(ctx: WebhookPresetContext) -> WebhookChallenge | None:
    if ctx.header("x-wc-webhook-signature"):
        return None
    fields = _form_or_none(ctx.raw_body)
    if not fields or set(fields) - {"webhook_id"}:
        return None
    if not str(fields.get("webhook_id") or "").strip():
        return None
    return WebhookChallenge(
        status_code=200,
        body="OK",
        metadata={"provider": "woocommerce", "handshake": True},
    )


def _toggl_challenge(ctx: WebhookPresetContext) -> WebhookChallenge | None:
    data = _json_or_none(ctx.raw_body)
    if not isinstance(data, dict):
        return None
    code = data.get("validation_code")
    if not isinstance(code, str) or not code.strip():
        return None
    _verify_toggl(ctx)
    return WebhookChallenge(
        status_code=200,
        body=json.dumps({"validation_code": code}),
        content_type="application/json; charset=utf-8",
        metadata={"provider": "toggl", "handshake": True},
    )


def _sns_challenge(ctx: WebhookPresetContext) -> WebhookChallenge | None:
    data = _json_or_none(ctx.raw_body)
    if not isinstance(data, dict):
        return None
    message_type = str(data.get("Type") or "")
    if message_type not in {"SubscriptionConfirmation", "UnsubscribeConfirmation"}:
        return None
    _verify_sns(ctx)
    subscribe_url = str(data.get("SubscribeURL") or "").strip()
    parsed = urlparse(subscribe_url)
    if parsed.scheme != "https" or not _sns_cert_host(parsed.hostname or ""):
        raise WebhookPresetVerificationError("AWS SNS SubscribeURL is not an allowed AWS host.")
    return WebhookChallenge(
        status_code=200,
        body="",
        action_url=subscribe_url,
        metadata={"provider": "aws_sns", "type": message_type},
    )


# ---------------------------------------------------------------------------
# Event id extractors
# ---------------------------------------------------------------------------


def _json_or_none(raw: bytes) -> Any:
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


def _form_or_none(raw: bytes) -> dict[str, str] | None:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not text:
        return None
    return dict(parse_qsl(text, keep_blank_values=True))


def _asana_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    events = data.get("events")
    if not isinstance(events, list) or not events:
        return None
    first = events[0]
    if isinstance(first, dict) and first.get("gid") is not None:
        return f"event:{first['gid']}"
    return None


def _sns_event_id(headers, raw, params):  # noqa: ANN001
    message_id = str(headers.get("x-amz-sns-message-id") or "").strip()
    if message_id:
        return f"message:{message_id}"
    data = _json_or_none(raw)
    if isinstance(data, dict) and data.get("MessageId"):
        return f"message:{data['MessageId']}"
    return None


def _databricks_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    parts = [
        data.get("webhook_id"),
        data.get("event"),
        data.get("event_timestamp"),
        data.get("model_name"),
        data.get("version"),
    ]
    if any(part is not None for part in parts):
        return "event:" + ":".join(str(part) for part in parts)
    return None


def _jira_event_id(headers, raw, params):  # noqa: ANN001
    value = str(headers.get("x-atlassian-webhook-identifier") or "").strip()
    return f"delivery:{value}" if value else None


def _netlify_event_id(headers, raw, params):  # noqa: ANN001
    event = str(headers.get("x-netlify-event") or "").strip()
    data = _json_or_none(raw)
    if isinstance(data, dict):
        for key in ("id", "deploy_id", "submission_id", "site_id"):
            if data.get(key) is not None:
                return f"{event or 'event'}:{data[key]}"
    return f"event:{event}" if event else None


def _paypal_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if isinstance(data, dict) and data.get("id"):
        return f"event:{data['id']}"
    value = str(headers.get("paypal-transmission-id") or "").strip()
    return f"transmission:{value}" if value else None


def _venafi_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    events = data.get("events")
    if not isinstance(events, list) or not events:
        return None
    first = events[0]
    if isinstance(first, dict):
        for key in ("eventId", "id"):
            if first.get(key) is not None:
                return f"event:{first[key]}"
    return None


def _webflow_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    event = str(data.get("triggerType") or "").strip()
    payload = data.get("payload")
    payload = payload if isinstance(payload, dict) else {}
    for key in ("id", "_id", "orderId", "formId"):
        if payload.get(key) is not None:
            return f"{event or 'event'}:{payload[key]}"
    return f"event:{event}" if event else None


def _wise_event_id(headers, raw, params):  # noqa: ANN001
    value = str(headers.get("x-delivery-id") or "").strip()
    if value:
        return f"delivery:{value}"
    data = _json_or_none(raw)
    if isinstance(data, dict) and data.get("event_type"):
        return f"event:{data['event_type']}:{data.get('sent_at', '')}:{data.get('subscription_id', '')}"
    return None


def _active_campaign_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    fields = data if isinstance(data, dict) else _form_or_none(raw) or {}
    event = str(fields.get("type") or fields.get("event") or "").strip()
    subject = fields.get("contact[id]") or fields.get("contact_id") or fields.get("subscriber_id") or fields.get("id")
    stamp = fields.get("date_time") or fields.get("timestamp") or ""
    if event or subject:
        return f"{event}:{subject}:{stamp}"
    return None


def _acuity_event_id(headers, raw, params):  # noqa: ANN001
    fields = _form_or_none(raw) or {}
    action = str(fields.get("action") or "").strip()
    identifier = fields.get("id")
    if action or identifier:
        return f"{action}:{identifier}"
    return None


def _bitbucket_event_id(headers, raw, params):  # noqa: ANN001
    value = str(headers.get("x-request-uuid") or "").strip()
    return f"delivery:{value}" if value else None


def _brevo_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    event = str(data.get("event") or data.get("event_name") or "").strip()
    if data.get("id") is not None:
        return f"{event}:{data['id']}"
    message_id = data.get("message-id")
    if message_id:
        return f"{event}:{message_id}"
    return None


def _cal_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    event = str(data.get("triggerEvent") or "").strip()
    payload = data.get("payload")
    payload = payload if isinstance(payload, dict) else {}
    for key in ("uid", "bookingId", "id"):
        if payload.get(key) is not None:
            return f"{event}:{payload[key]}"
    return f"event:{event}" if event else None


def _chargebee_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if isinstance(data, dict) and data.get("id"):
        return f"event:{data['id']}"
    return None


def _webex_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    if data.get("id") is not None:
        return f"event:{data['id']}"
    inner = data.get("data")
    inner = inner if isinstance(inner, dict) else {}
    if inner.get("id") is not None:
        return f"{data.get('resource', '')}:{data.get('event', '')}:{inner['id']}"
    return None


def _clickup_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    webhook_id = data.get("webhook_id")
    history = data.get("history_items")
    if isinstance(history, list) and history and isinstance(history[0], dict):
        if webhook_id is not None and history[0].get("id") is not None:
            return f"{webhook_id}:{history[0]['id']}"
    if webhook_id is not None:
        return f"webhook:{webhook_id}:{data.get('event', '')}:{data.get('task_id', '')}"
    return None


def _customer_io_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    if data.get("event_id"):
        return f"event:{data['event_id']}"
    inner = data.get("data")
    if isinstance(inner, dict) and inner.get("delivery_id"):
        return f"delivery:{inner['delivery_id']}"
    return None


def _figma_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    event = str(data.get("event_type") or "").strip()
    stamp = data.get("timestamp", "")
    webhook_id = data.get("webhook_id", "")
    if event:
        return f"{webhook_id}:{event}:{stamp}:{data.get('file_key', '')}"
    return None


def _gumroad_event_id(headers, raw, params):  # noqa: ANN001
    fields = _form_or_none(raw) or {}
    sale_id = fields.get("sale_id")
    resource = fields.get("resource_name") or fields.get("resource")
    if sale_id:
        return f"{sale_id}:{resource or 'sale'}"
    return None


def _help_scout_event_id(headers, raw, params):  # noqa: ANN001
    event = str(headers.get("x-helpscout-event") or "").strip()
    data = _json_or_none(raw)
    identifier = None
    if isinstance(data, dict):
        identifier = data.get("id")
        conversation = data.get("conversation")
        if identifier is None and isinstance(conversation, dict):
            identifier = conversation.get("id")
    if event or identifier is not None:
        return f"{event}:{identifier}"
    return None


def _lemlist_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    for key in ("_id", "id"):
        if data.get(key) is not None:
            return f"activity:{data[key]}"
    return None


def _linear_event_id(headers, raw, params):  # noqa: ANN001
    value = str(headers.get("linear-delivery") or "").strip()
    return f"delivery:{value}" if value else None


def _mailchimp_event_id(headers, raw, params):  # noqa: ANN001
    fields = _form_or_none(raw) or {}
    event = str(fields.get("type") or "").strip()
    subject = fields.get("data[id]") or fields.get("data[email]") or fields.get("data[list_id]")
    if event or subject:
        return f"{event}:{subject}"
    return None


def _mailer_lite_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    event = str(data.get("event") or "").strip()
    inner = data.get("data")
    inner = inner if isinstance(inner, dict) else {}
    identifier = data.get("id") or inner.get("id") or inner.get("subscriber_id")
    if event or identifier is not None:
        return f"{event}:{identifier}"
    return None


def _notion_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    if data.get("id") is not None:
        return f"event:{data['id']}"
    if data.get("type"):
        return f"{data['type']}:{data.get('timestamp', '')}"
    return None


def _onfleet_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    trigger = data.get("triggerId")
    stamp = data.get("time", "")
    subject = data.get("taskId") or data.get("workerId") or data.get("id")
    if trigger is not None or subject is not None:
        return f"{trigger}:{stamp}:{subject}"
    return None


def _pipedrive_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    meta = data.get("meta")
    meta = meta if isinstance(meta, dict) else {}
    parts = (meta.get("webhook_id"), meta.get("id"), meta.get("timestamp"))
    if any(part is not None for part in parts):
        return "event:" + ":".join(str(part) for part in parts)
    return None


def _postmark_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    parts = (data.get("MessageID"), data.get("RecordType"), data.get("ReceivedAt"))
    if any(part is not None for part in parts):
        return "event:" + ":".join(str(part) for part in parts)
    return None


def _seatable_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    inner = data.get("data")
    inner = inner if isinstance(inner, dict) else {}
    parts = (data.get("event"), inner.get("row_id"), inner.get("op_time"))
    if any(part is not None for part in parts):
        return "event:" + ":".join(str(part) for part in parts)
    return None


def _toggl_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if isinstance(data, dict) and data.get("event_id") is not None:
        return f"event:{data['event_id']}"
    return None


def _woo_event_id(headers, raw, params):  # noqa: ANN001
    value = str(headers.get("x-wc-webhook-delivery-id") or "").strip()
    topic = str(headers.get("x-wc-webhook-topic") or "").strip()
    if value:
        # WooCommerce's delivery id is a hash of the webhook id and the current
        # second, so two events in the same second can share it.  Bind the
        # exact body as well; retries of one delivery keep the same bytes.
        digest = hashlib.sha256(raw).hexdigest()[:16]
        return f"delivery:{value}:{topic}:{digest}"
    return None


def _workable_event_id(headers, raw, params):  # noqa: ANN001
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    parts = (data.get("event_type"), data.get("id"), data.get("fired_at"))
    if any(part is not None for part in parts):
        return "event:" + ":".join(str(part) for part in parts)
    return None


def _zendesk_event_id(headers, raw, params):  # noqa: ANN001
    value = str(headers.get("x-zendesk-webhook-invocation-id") or "").strip()
    if value:
        return f"invocation:{value}"
    data = _json_or_none(raw)
    if isinstance(data, dict):
        if data.get("id") is not None:
            return f"event:{data['id']}"
        inner = data.get("event")
        if isinstance(inner, dict) and inner.get("id") is not None:
            return f"event:{inner['id']}"
    return None


# ---------------------------------------------------------------------------
# Credential field helpers
# ---------------------------------------------------------------------------


def _secret_field(label: str = "Webhook signing secret", *, required: bool = True) -> PresetCredentialField:
    return PresetCredentialField(
        name="secret",
        label=label,
        required=required,
        secret=True,
        description="Provider signing secret or shared token; never logged.",
    )


def _basic_fields() -> tuple[PresetCredentialField, PresetCredentialField]:
    return (
        PresetCredentialField(
            name="username",
            label="Basic auth username",
            secret=False,
            description="Username configured on the provider webhook.",
        ),
        PresetCredentialField(
            name="password",
            label="Basic auth password",
            secret=True,
            description="Password configured on the provider webhook.",
        ),
    )


def _tolerance_field(default: int) -> PresetCredentialField:
    return PresetCredentialField(
        name="timestamp_tolerance_seconds",
        label="Replay window (seconds)",
        required=False,
        secret=False,
        description=f"Maximum timestamp skew; default {default}s. 0 disables the check.",
    )


# ---------------------------------------------------------------------------
# Implemented specs
# ---------------------------------------------------------------------------


def _spec(
    node_type: str,
    display_name: str,
    category: str,
    description: str,
    signature_scheme: str,
    verifier: Verifier,
    event_id: EventIdExtractor,
    *,
    credentials: tuple[PresetCredentialField, ...] = (),
    challenge: ChallengeVerifier | None = None,
    get_challenge: GetChallengeVerifier | None = None,
    transport: str = "json",
    tolerance: int = 300,
    docs_url: str = "",
) -> WebhookPresetSpec:
    return WebhookPresetSpec(
        node_type=node_type,
        display_name=display_name,
        category=category,
        description=description,
        signature_scheme=signature_scheme,
        verifier=verifier,
        event_id=event_id,
        credentials=credentials,
        challenge=challenge,
        get_challenge=get_challenge,
        transport=transport,
        default_tolerance_seconds=tolerance,
        docs_url=docs_url,
    )


_SPECS: tuple[WebhookPresetSpec, ...] = (
    # Priority providers -----------------------------------------------------
    _spec(
        "asana_trigger",
        "Asana Trigger",
        "Productivity",
        "Receive Asana webhook events after the X-Hook-Secret handshake.",
        "Asana X-Hook-Signature (HMAC-SHA256 hex over the raw body)",
        _verify_asana,
        _asana_event_id,
        credentials=(_secret_field("X-Hook-Secret"),),
        challenge=_asana_challenge,
        docs_url="https://developers.asana.com/docs/webhooks-guide",
    ),
    _spec(
        "aws_sns_trigger",
        "AWS SNS Trigger",
        "Cloud",
        "Receive AWS SNS notifications and subscription confirmations.",
        "AWS SNS RSA-SHA1/SHA256 over the canonical message fields",
        _verify_sns,
        _sns_event_id,
        credentials=(
            PresetCredentialField(
                name="topic_arn",
                label="SNS topic ARN",
                secret=False,
                description="Exact TopicArn accepted by this trigger.",
            ),
            PresetCredentialField(
                name="signing_certificate_pem",
                label="Signing certificate PEM (optional)",
                required=False,
                secret=False,
                description="Offline certificate override; otherwise fetched from SigningCertURL.",
            ),
            _tolerance_field(0),
        ),
        challenge=_sns_challenge,
        transport="json-envelope",
        tolerance=0,
        docs_url="https://docs.aws.amazon.com/sns/latest/dg/sns-verify-signature-of-message.html",
    ),
    _spec(
        "databricks_trigger",
        "Databricks Trigger",
        "Data & Analytics",
        "Receive Databricks Model Registry webhook events.",
        "Databricks X-Databricks-Signature (HMAC-SHA256 hex over the raw body)",
        _verify_databricks,
        _databricks_event_id,
        credentials=(_secret_field("Databricks webhook shared secret"),),
        docs_url="https://docs.databricks.com/aws/en/mlflow/model-registry-webhooks",
    ),
    _spec(
        "jira_trigger",
        "Jira Trigger",
        "Project Management",
        "Receive signed Jira admin webhook deliveries.",
        "Jira X-Hub-Signature (WebSub sha256=<hex> HMAC-SHA256)",
        _verify_jira,
        _jira_event_id,
        credentials=(_secret_field("Jira webhook secret"),),
        docs_url="https://developer.atlassian.com/cloud/jira/platform/webhooks/",
    ),
    _spec(
        "netlify_trigger",
        "Netlify Trigger",
        "Developer Tools",
        "Receive Netlify deploy or organization webhooks.",
        "Netlify X-Webhook-Signature (HS256 JWS with iss=netlify and sha256 claim)",
        _verify_netlify,
        _netlify_event_id,
        credentials=(_secret_field("Netlify JWS secret"),),
        transport="jws",
        docs_url="https://docs.netlify.com/deploy/deploy-notifications/",
    ),
    _spec(
        "pay_pal_trigger",
        "PayPal Trigger",
        "Payments",
        "Receive PayPal REST webhook events.",
        "PayPal RSA-SHA256 over transmissionId|time|webhookId|crc32",
        _verify_paypal,
        _paypal_event_id,
        credentials=(
            PresetCredentialField(
                name="webhook_id",
                label="PayPal webhook ID",
                secret=False,
                description="Webhook ID assigned when the listener URL was subscribed.",
            ),
            PresetCredentialField(
                name="certificate_pem",
                label="Certificate PEM (optional)",
                required=False,
                secret=False,
                description="Offline certificate override; otherwise fetched from paypal-cert-url.",
            ),
            _tolerance_field(300),
        ),
        docs_url="https://developer.paypal.com/api/rest/webhooks/rest/",
    ),
    _spec(
        "venafi_tls_protect_cloud_trigger",
        "Venafi TLS Protect Cloud Trigger",
        "Security",
        "Receive Venafi TLS Protect Cloud connector webhooks.",
        "Venafi VaaS-Signature (base64url t:<unix>,s: + HMAC-SHA256 digest; the timestamp prefix is not authenticated)",
        _verify_venafi,
        _venafi_event_id,
        credentials=(_secret_field("Venafi connector secret"),),
        tolerance=0,
        docs_url="https://developer.venafi.com/tlsprotectcloud/docs/control-plane-forwarding-logged-events",
    ),
    _spec(
        "webflow_trigger",
        "Webflow Trigger",
        "CMS",
        "Receive Webflow webhook events.",
        "Webflow x-webflow-signature (HMAC-SHA256 hex over timestamp:raw body)",
        _verify_webflow,
        _webflow_event_id,
        credentials=(_secret_field("Webflow webhook secret"), _tolerance_field(300)),
        docs_url="https://developers.webflow.com/data/docs/working-with-webhooks",
    ),
    _spec(
        "wise_trigger",
        "Wise Trigger",
        "Payments",
        "Receive Wise webhook events.",
        "Wise X-Signature-SHA256 (RSA-SHA256 base64 over the raw body)",
        _verify_wise,
        _wise_event_id,
        credentials=(
            PresetCredentialField(
                name="public_key_pem",
                label="Wise public key PEM",
                required=False,
                secret=False,
                description="Optional override; bundled production/sandbox keys are used by default.",
            ),
            PresetCredentialField(
                name="environment",
                label="Environment",
                required=False,
                secret=False,
                description="production or sandbox (selects the bundled Wise public key).",
            ),
        ),
        docs_url="https://docs.wise.com/guides/developer/webhooks/event-handling",
    ),
    # Vendor presets ---------------------------------------------------------
    _spec(
        "active_campaign_trigger",
        "ActiveCampaign Trigger",
        "Marketing",
        "Receive ActiveCampaign platform webhooks with a signed custom header.",
        "ActiveCampaign custom signature header (HMAC-SHA256 over the raw body)",
        _verify_active_campaign,
        _active_campaign_event_id,
        credentials=(
            _secret_field("Signature header secret"),
            PresetCredentialField(
                name="signature_header",
                label="Signed header name",
                secret=False,
                description="Header name configured with is_signature=true in ActiveCampaign.",
            ),
        ),
        transport="form",
        docs_url="https://developers.activecampaign.com/reference/webhooks",
    ),
    _spec(
        "acuity_scheduling_trigger",
        "Acuity Scheduling Trigger",
        "Scheduling",
        "Receive Acuity appointment and order webhooks.",
        "Acuity x-acuity-signature (base64 HMAC-SHA256 over the raw body)",
        _verify_acuity,
        _acuity_event_id,
        credentials=(_secret_field("Acuity API key"),),
        transport="form",
        docs_url="https://developers.acuityscheduling.com/docs/webhooks",
    ),
    _spec(
        "bitbucket_trigger",
        "Bitbucket Trigger",
        "Developer Tools",
        "Receive Bitbucket Cloud repository webhooks.",
        "Bitbucket X-Hub-Signature (WebSub sha256=<hex> HMAC-SHA256)",
        _verify_bitbucket,
        _bitbucket_event_id,
        credentials=(_secret_field("Bitbucket webhook secret"),),
        docs_url="https://support.atlassian.com/bitbucket-cloud/docs/manage-webhooks/",
    ),
    _spec(
        "brevo_trigger",
        "Brevo Trigger",
        "Marketing",
        "Receive Brevo transactional or marketing webhooks.",
        "Brevo Authorization Bearer token or HTTP Basic credentials",
        _verify_brevo,
        _brevo_event_id,
        credentials=(
            PresetCredentialField(
                name="auth_token",
                label="Bearer token",
                required=False,
                secret=True,
                description="Configure either a bearer token or username/password on the webhook.",
            ),
            PresetCredentialField(
                name="username",
                label="Basic auth username",
                required=False,
                secret=False,
                description="Basic auth mode alternative to auth_token.",
            ),
            PresetCredentialField(
                name="password",
                label="Basic auth password",
                required=False,
                secret=True,
                description="Basic auth mode alternative to auth_token.",
            ),
        ),
        docs_url="https://developers.brevo.com/docs/secured-webhooks",
    ),
    _spec(
        "cal_trigger",
        "Cal.com Trigger",
        "Scheduling",
        "Receive Cal.com booking and workflow webhooks.",
        "Cal.com x-cal-signature-256 (HMAC-SHA256 hex over the raw body)",
        _verify_cal,
        _cal_event_id,
        credentials=(_secret_field("Cal.com webhook secret"),),
        docs_url="https://cal.com/docs/features/workflow-webhooks",
    ),
    _spec(
        "chargebee_trigger",
        "Chargebee Trigger",
        "Payments",
        "Receive Chargebee billing webhooks.",
        "Chargebee HTTP Basic authentication",
        _verify_chargebee,
        _chargebee_event_id,
        credentials=_basic_fields(),
        docs_url="https://www.chargebee.com/docs/billing/2.0/site-configuration/webhook_settings",
    ),
    _spec(
        "cisco_webex_trigger",
        "Webex Trigger",
        "Communication",
        "Receive Cisco Webex webhook events.",
        "Webex X-Spark-Signature (HMAC-SHA1 hex) or X-Webex-Signature (SHA-256/512)",
        _verify_webex,
        _webex_event_id,
        credentials=(_secret_field("Webex webhook secret"), _tolerance_field(300)),
        docs_url="https://developer.webex.com/messaging/docs/receive-and-verify-webhooks",
    ),
    _spec(
        "click_up_trigger",
        "ClickUp Trigger",
        "Project Management",
        "Receive ClickUp task and list webhooks.",
        "ClickUp X-Signature (HMAC-SHA256 hex over the raw body)",
        _verify_clickup,
        _clickup_event_id,
        credentials=(_secret_field("ClickUp webhook secret"),),
        docs_url="https://developer.clickup.com/docs/webhooksignature",
    ),
    _spec(
        "customer_io_trigger",
        "Customer.io Trigger",
        "Marketing",
        "Receive Customer.io reporting or workflow webhooks.",
        "Customer.io X-CIO-Signature (HMAC-SHA256 hex over v0:timestamp:body)",
        _verify_customer_io,
        _customer_io_event_id,
        credentials=(_secret_field("Customer.io signing key"), _tolerance_field(300)),
        docs_url="https://docs.customer.io/integrations/data-out/connections/webhooks/",
    ),
    _spec(
        "figma_trigger",
        "Figma Trigger",
        "Design",
        "Receive Figma webhook events.",
        "Figma passcode echoed in the JSON body (constant-time comparison)",
        _verify_figma,
        _figma_event_id,
        credentials=(
            PresetCredentialField(
                name="passcode",
                label="Webhook passcode",
                secret=True,
                description="Passcode supplied when the Figma webhook was created.",
            ),
        ),
        docs_url="https://developers.figma.com/docs/rest-api/webhooks-security/",
    ),
    _spec(
        "gumroad_trigger",
        "Gumroad Trigger",
        "E-commerce",
        "Receive Gumroad ping notifications.",
        "Gumroad X-Gumroad-Signature (v1 HMAC-SHA256 over t.body)",
        _verify_gumroad,
        _gumroad_event_id,
        credentials=(_secret_field("Gumroad ping secret"), _tolerance_field(300)),
        transport="form",
        docs_url="https://gumroad.com/ping",
    ),
    _spec(
        "help_scout_trigger",
        "Help Scout Trigger",
        "Support",
        "Receive Help Scout mailbox webhooks.",
        "Help Scout X-HelpScout-Signature (base64 HMAC-SHA1 over the raw body)",
        _verify_help_scout,
        _help_scout_event_id,
        credentials=(_secret_field("Help Scout webhook secret"),),
        docs_url="https://developer.helpscout.com/webhooks/",
    ),
    _spec(
        "lemlist_trigger",
        "Lemlist Trigger",
        "Marketing",
        "Receive Lemlist activity webhooks.",
        "Lemlist shared secret echoed in the JSON body (constant-time comparison)",
        _verify_lemlist,
        _lemlist_event_id,
        credentials=(_secret_field("Lemlist webhook secret"),),
        docs_url="https://developer.lemlist.com/api-reference/endpoints/webhooks/add-webhook",
    ),
    _spec(
        "linear_trigger",
        "Linear Trigger",
        "Project Management",
        "Receive Linear issue, project, and comment webhooks.",
        "Linear-Signature (HMAC-SHA256 hex over the raw body)",
        _verify_linear,
        _linear_event_id,
        credentials=(_secret_field("Linear webhook secret"), _tolerance_field(60)),
        tolerance=60,
        docs_url="https://linear.app/developers/webhooks",
    ),
    _spec(
        "mailchimp_trigger",
        "Mailchimp Trigger",
        "Marketing",
        "Receive Mailchimp audience webhooks.",
        "Mailchimp X-Mailchimp-Signature (v1 HMAC-SHA256 over t.body)",
        _verify_mailchimp,
        _mailchimp_event_id,
        credentials=(_secret_field("Mailchimp signing secret"), _tolerance_field(300)),
        transport="form",
        docs_url="https://mailchimp.com/developer/marketing/api-concepts/webhooks",
    ),
    _spec(
        "mailer_lite_trigger",
        "MailerLite Trigger",
        "Marketing",
        "Receive MailerLite subscriber and campaign webhooks.",
        "MailerLite Signature (HMAC-SHA256 hex) or X-MailerLite-Signature (base64)",
        _verify_mailer_lite,
        _mailer_lite_event_id,
        credentials=(_secret_field("MailerLite webhook secret"),),
        docs_url="https://developers.mailerlite.com/api/webhooks",
    ),
    _spec(
        "notion_trigger",
        "Notion Trigger",
        "Productivity",
        "Receive Notion connection webhook events.",
        "Notion X-Notion-Signature (sha256=<hex> HMAC-SHA256) with verification_token handshake",
        _verify_notion,
        _notion_event_id,
        credentials=(_secret_field("Notion verification_token"),),
        challenge=_notion_challenge,
        docs_url="https://developers.notion.com/reference/webhooks",
    ),
    _spec(
        "onfleet_trigger",
        "Onfleet Trigger",
        "Logistics",
        "Receive Onfleet task and worker webhooks.",
        "Onfleet X-Onfleet-Signature (HMAC-SHA512 hex, hex-decoded secret)",
        _verify_onfleet,
        _onfleet_event_id,
        credentials=(_secret_field("Onfleet hexadecimal webhook secret"),),
        challenge=_onfleet_challenge,
        get_challenge=_onfleet_get_challenge,
        docs_url="https://docs.onfleet.com/reference/secrets",
    ),
    _spec(
        "pipedrive_trigger",
        "Pipedrive Trigger",
        "CRM",
        "Receive Pipedrive deal, person, and activity webhooks.",
        "Pipedrive HTTP Basic authentication",
        _verify_pipedrive,
        _pipedrive_event_id,
        credentials=_basic_fields(),
        docs_url="https://pipedrive.readme.io/docs/guide-for-webhooks",
    ),
    _spec(
        "postmark_trigger",
        "Postmark Trigger",
        "Email",
        "Receive Postmark delivery, bounce, and engagement webhooks.",
        "Postmark HTTP Basic authentication",
        _verify_postmark,
        _postmark_event_id,
        credentials=_basic_fields(),
        docs_url="https://postmarkapp.com/developer/webhooks/webhooks-overview",
    ),
    _spec(
        "sea_table_trigger",
        "SeaTable Trigger",
        "Data & Analytics",
        "Receive SeaTable row-change webhooks.",
        "SeaTable X-Seatable-Signature (sha256=<hex> HMAC-SHA256)",
        _verify_seatable,
        _seatable_event_id,
        credentials=(_secret_field("SeaTable webhook secret"),),
        docs_url="https://seatable.com/help/webhook-secret-key-seatable/",
    ),
    _spec(
        "toggl_trigger",
        "Toggl Trigger",
        "Productivity",
        "Receive Toggl Track webhook events.",
        "Toggl X-Webhook-Signature-256 (sha256=<hex> HMAC-SHA256)",
        _verify_toggl,
        _toggl_event_id,
        credentials=(_secret_field("Toggl subscription secret"), _tolerance_field(60)),
        challenge=_toggl_challenge,
        tolerance=60,
        docs_url="https://engineering.toggl.com/docs/track/webhooks_start/validating_received_events/",
    ),
    _spec(
        "woo_commerce_trigger",
        "WooCommerce Trigger",
        "E-commerce",
        "Receive WooCommerce order, product, and customer webhooks.",
        "WooCommerce X-WC-Webhook-Signature (base64 HMAC-SHA256 over the raw body)",
        _verify_woo,
        _woo_event_id,
        credentials=(_secret_field("WooCommerce webhook secret"),),
        challenge=_woo_challenge,
        docs_url="https://developer.woocommerce.com/docs/apis/rest-api/v2/webhooks",
    ),
    _spec(
        "workable_trigger",
        "Workable Trigger",
        "HR",
        "Receive Workable candidate and employee webhooks.",
        "Workable X-Workable-Signature (HMAC-SHA256 hex over the raw body)",
        _verify_workable,
        _workable_event_id,
        credentials=(_secret_field("Workable API token or OAuth client secret"),),
        docs_url="https://workable.readme.io/reference/webhook-subscriptions-candidates-employees",
    ),
    _spec(
        "zendesk_trigger",
        "Zendesk Trigger",
        "Support",
        "Receive Zendesk event and trigger webhooks.",
        "Zendesk X-Zendesk-Webhook-Signature (base64 HMAC-SHA256 over timestamp+body)",
        _verify_zendesk,
        _zendesk_event_id,
        credentials=(_secret_field("Zendesk webhook signing secret"), _tolerance_field(300)),
        docs_url="https://developer.zendesk.com/documentation/webhooks/verifying/",
    ),
)

_IMPLEMENTED_RAW: dict[str, WebhookPresetSpec] = {spec.node_type: spec for spec in _SPECS}

PRESET_KEYS_SKIPPED_BY_NATIVE_PROVIDERS: frozenset[str] = frozenset(_ALL_KEY_SET & set(_NATIVE_IMPLEMENTED_PROVIDERS))

IMPLEMENTED_WEBHOOK_PRESETS: dict[str, WebhookPresetSpec] = {
    key: spec for key, spec in _IMPLEMENTED_RAW.items() if key not in PRESET_KEYS_SKIPPED_BY_NATIVE_PROVIDERS
}


# ---------------------------------------------------------------------------
# Unsupported catalog
# ---------------------------------------------------------------------------

_UNSUPPORTED_REASONS: dict[str, str] = {
    "affinity_trigger": (
        "Affinity documents no webhook signature or shared-token contract; its "
        "webhooks are delivered to a secret URL only, so deliveries cannot be "
        "authenticated."
    ),
    "autopilot_trigger": (
        "Autopilot documents no inbound webhook signature or shared-token "
        "verification scheme; a URL-only receiver would be unauthenticated."
    ),
    "clockify_trigger": (
        "Clockify add-on webhooks authenticate with an RS256 JWT in the "
        "clockify-signature header and require verification of Clockify's public "
        "key plus add-on/workspace claims; this preset does not perform JWT "
        "verification."
    ),
    "convert_kit_trigger": (
        "ConvertKit/Kit does not sign webhook deliveries and documents no shared "
        "token header; only the callback URL is secret."
    ),
    "copper_trigger": (
        "Copper documents no webhook signature or shared-token verification "
        "scheme; deliveries are authenticated only by their URL."
    ),
    "emelia_trigger": (
        "Emelia documents no webhook signature or shared-token verification scheme for inbound campaign events."
    ),
    "eventbrite_trigger": (
        "Eventbrite webhook POSTs carry no signature or token; Eventbrite "
        "documents only a private endpoint URL and api_url domain validation."
    ),
    "flow_trigger": (
        "Flow documents no inbound webhook signature or shared-token contract that can be verified from the request."
    ),
    "form_io_trigger": (
        "Form.io webhooks have no documented provider signature contract; any "
        "authentication would be a user-defined custom header, not a Form.io "
        "scheme."
    ),
    "formstack_trigger": ("Formstack documents no webhook signature or shared-token verification scheme."),
    "get_response_trigger": ("GetResponse documents no webhook signature or shared-token verification scheme."),
    "invoice_ninja_trigger": ("Invoice Ninja documents no webhook signature or shared-token verification scheme."),
    "jot_form_trigger": (
        "Jotform does not sign webhook deliveries and documents no shared-secret "
        "header; only the endpoint URL is secret."
    ),
    "keap_trigger": (
        "Keap REST Hooks use an X-Hook-Secret verification handshake but document "
        "no signature or token for subsequent event deliveries, so deliveries "
        "cannot be authenticated."
    ),
    "ko_bo_toolbox_trigger": ("KoBoToolbox documents no webhook signature or shared-token verification scheme."),
    "lone_scale_trigger": ("LoneScale documents no webhook signature or shared-token verification scheme."),
    "mailjet_trigger": ("Mailjet documents no webhook signature or shared-token verification scheme."),
    "mautic_trigger": ("Mautic webhooks have no documented signature or shared-token scheme; deliveries are URL-only."),
    "pushcut_trigger": ("Pushcut documents no webhook signature or shared-token verification scheme."),
    "strava_trigger": (
        "Strava's subscription handshake uses hub.verify_token, but event POSTs "
        "carry no signature or token; the handshake alone cannot authenticate "
        "deliveries."
    ),
    "survey_monkey_trigger": ("SurveyMonkey documents no webhook signature or shared-token verification scheme."),
    "taiga_trigger": ("Taiga documents no webhook signature or shared-token verification scheme."),
    "the_hive_project_trigger": ("TheHive 5 documents no webhook signature or shared-token verification scheme."),
    "the_hive_trigger": ("TheHive documents no webhook signature or shared-token verification scheme."),
    "trello_trigger": (
        "Trello webhooks are unsigned and carry no signature header; only a "
        "secret URL/query token is available, which is not a documented "
        "provider verification scheme."
    ),
    "wufoo_trigger": ("Wufoo documents no webhook signature or shared-token verification scheme."),
}

UNSUPPORTED_WEBHOOK_PRESETS: dict[str, str] = {
    key: _UNSUPPORTED_REASONS[key]
    for key in ALL_WEBHOOK_PRESET_KEYS
    if key not in IMPLEMENTED_WEBHOOK_PRESETS and key not in PRESET_KEYS_SKIPPED_BY_NATIVE_PROVIDERS
}

_MISSING_REASONS = (
    _ALL_KEY_SET
    - set(IMPLEMENTED_WEBHOOK_PRESETS)
    - set(UNSUPPORTED_WEBHOOK_PRESETS)
    - set(PRESET_KEYS_SKIPPED_BY_NATIVE_PROVIDERS)
)
if _MISSING_REASONS:  # pragma: no cover - catalog construction guard
    raise RuntimeError(f"Webhook preset catalog is missing unsupported reasons for: {sorted(_MISSING_REASONS)}")


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------


def get_webhook_preset(node_type: str) -> WebhookPresetSpec | None:
    return IMPLEMENTED_WEBHOOK_PRESETS.get(str(node_type or ""))


def webhook_preset_delivery_key(
    node_type: str,
    headers: Mapping[str, str],
    raw: bytes,
    params: Mapping[str, Any],
) -> str | None:
    """Stable idempotency value for a preset delivery, or None if unsupported."""
    spec = IMPLEMENTED_WEBHOOK_PRESETS.get(str(node_type or ""))
    if spec is None:
        return None
    normalized = {str(k).lower(): str(v) for k, v in headers.items()}
    try:
        value = spec.event_id(normalized, raw, params)
    except Exception:
        value = None
    if not value:
        value = "body-sha256:" + hashlib.sha256(raw).hexdigest()
    key = f"preset:{spec.node_type}:{value}"
    if len(key) > 128:
        key = f"preset:{spec.node_type}:" + hashlib.sha256(key.encode("utf-8")).hexdigest()
    return key


def handle_webhook_preset(
    node_type: str,
    ctx: WebhookPresetContext,
) -> WebhookPresetResult:
    """Verify a request or return its handshake response.

    Callers must answer ``result.challenge`` without starting an execution.
    On a normal delivery the result carries a non-empty ``delivery_key``.
    """
    spec = get_webhook_preset(node_type)
    if spec is None:
        raise WebhookPresetVerificationError(f"Unknown or unsupported webhook preset: {node_type!r}.")
    challenge = spec.challenge_response(ctx)
    if challenge is not None:
        return WebhookPresetResult(spec=spec, challenge=challenge)
    spec.verify(ctx)
    return WebhookPresetResult(spec=spec, delivery_key=spec.delivery_key(ctx))


# Documented Wise public keys.  They are used only when the node does not
# provide a ``public_key_pem`` override; RSA verification is still mandatory.
WISE_PRODUCTION_PUBLIC_KEY = """-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAvO8vXV+JksBzZAY6GhSO
XdoTCfhXaaiZ+qAbtaDBiu2AGkGVpmEygFmWP4Li9m5+Ni85BhVvZOodM9epgW3F
bA5Q1SexvAF1PPjX4JpMstak/QhAgl1qMSqEevL8cmUeTgcMuVWCJmlge9h7B1CS
D4rtlimGZozG39rUBDg6Qt2K+P4wBfLblL0k4C4YUdLnpGYEDIth+i8XsRpFlogx
CAFyH9+knYsDbR43UJ9shtc42Ybd40Afihj8KnYKXzchyQ42aC8aZ/h5hyZ28yVy
Oj3Vos0VdBIs/gAyJ/4yyQFCXYte64I7ssrlbGRaco4nKF3HmaNhxwyKyJafz19e
HwIDAQAB
-----END PUBLIC KEY-----"""

WISE_SANDBOX_PUBLIC_KEY = """-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAwpb91cEYuyJNQepZAVfP
ZIlPZfNUefH+n6w9SW3fykqKu938cR7WadQv87oF2VuT+fDt7kqeRziTmPSUhqPU
ys/V2Q1rlfJuXbE+Gga37t7zwd0egQ+KyOEHQOpcTwKmtZ81ieGHynAQzsn1We3j
wt760MsCPJ7GMT141ByQM+yW1Bx+4SG3IGjXWyqOWrcXsxAvIXkpUD/jK/L958Cg
nZEgz0BSEh0QxYLITnW1lLokSx/dTianWPFEhMC9BgijempgNXHNfcVirg1lPSyg
z7KqoKUN0oHqWLr2U1A+7kqrl6O2nx3CKs1bj1hToT1+p4kcMoHXA7kA+VBLUpEs
VwIDAQAB
-----END PUBLIC KEY-----"""
