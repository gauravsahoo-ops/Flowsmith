"""Native handshake-gated trigger presets (Phase 47, W28).

This module closes the provider aliases whose inbound contract is a handshake
first and a delivery second:

* ``keap_trigger`` -- Keap REST Hooks verify a subscription with a POST that
  carries ``X-Hook-Secret``; the subscriber must echo the header and persist
  the secret.  Keap does not document a delivery signature, so the verifier
  gates deliveries on the persisted handshake secret and validates the
  documented ``event_key``/``object_type``/``object_keys`` envelope.  It does
  not claim delivery signatures.
* ``strava_trigger`` -- Strava verifies a subscription with a GET carrying
  ``hub.mode``, ``hub.verify_token`` and ``hub.challenge``.  Event POSTs carry
  no signature at all, so the verifier validates the documented event shape
  and the configured subscription id and the metadata explicitly reports
  ``delivery_authentication="unsigned"``.
* ``clockify_trigger`` -- Clockify add-on webhooks carry an RS256 JWT in
  ``Clockify-Signature``.  Verification requires a configured Clockify public
  key (or X.509 certificate), the add-on key, and validates the ``iss``,
  ``type``, ``sub``, ``workspaceId``, ``addonId`` and ``exp`` claims.

The spec shape mirrors :mod:`app.triggers.native_webhook_presets` so an
integrating receiver can either call :func:`handle_handshake_trigger` directly
or merge :func:`webhook_preset_overrides` into ``IMPLEMENTED_WEBHOOK_PRESETS``
and reuse the existing public receiver unchanged.  No spec exposes a
``trust_all``/``skip_verification`` switch, and no credential asks for an
external endpoint: every verifier fails closed when its configuration is
missing.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Callable, Mapping

from app.triggers.native_webhook_presets import (
    PresetCredentialField,
    WebhookChallenge,
    WebhookPresetContext,
    WebhookPresetSpec,
    WebhookPresetVerificationError,
)

__all__ = [
    "HANDSHAKE_TRIGGER_KEYS",
    "IMPLEMENTED_HANDSHAKE_TRIGGERS",
    "HandshakeTriggerResult",
    "HandshakeTriggerSpec",
    "TriggerNodeClassMetadata",
    "get_handshake_trigger",
    "handle_handshake_trigger",
    "handshake_trigger_delivery_key",
    "webhook_preset_overrides",
]


Verifier = Callable[[WebhookPresetContext], None]
EventIdExtractor = Callable[[Mapping[str, str], bytes, Mapping[str, Any]], str | None]
ChallengeVerifier = Callable[[WebhookPresetContext], WebhookChallenge | None]
GetChallengeVerifier = Callable[[Mapping[str, str], Mapping[str, Any]], str]

_MAX_CHALLENGE_LENGTH = 4096
_STRAVA_OBJECT_TYPES = frozenset({"activity", "athlete"})
_STRAVA_ASPECT_TYPES = frozenset({"create", "update", "delete"})


@dataclass(frozen=True)
class TriggerNodeClassMetadata:
    """Node-class metadata a future registration layer can materialise.

    The values describe an existing runtime shape rather than a second copy of
    it: ``base_class`` and ``parameters_schema`` name the real classes the
    generated node must subclass/validate against.
    """

    node_type: str
    class_name: str
    display_name: str
    description: str
    category: str
    icon: str
    base_class: str
    parameters_schema: str
    registration_module: str
    delivery_authentication: str
    signature_verified: bool
    handshake: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "node_type": self.node_type,
            "class_name": self.class_name,
            "display_name": self.display_name,
            "description": self.description,
            "category": self.category,
            "icon": self.icon,
            "base_class": self.base_class,
            "parameters_schema": self.parameters_schema,
            "registration_module": self.registration_module,
            "delivery_authentication": self.delivery_authentication,
            "signature_verified": self.signature_verified,
            "handshake": self.handshake,
        }


@dataclass(frozen=True)
class HandshakeTriggerSpec:
    """Everything a receiver needs to treat a handshake alias as native."""

    node_type: str
    display_name: str
    description: str
    category: str
    signature_scheme: str
    delivery_authentication: str
    verifier: Verifier
    event_id: EventIdExtractor
    credentials: tuple[PresetCredentialField, ...] = ()
    challenge: ChallengeVerifier | None = None
    get_challenge: GetChallengeVerifier | None = None
    handshake_kind: str = "none"
    transport: str = "json"
    default_tolerance_seconds: int = 0
    docs_url: str = ""
    icon: str = "webhook"
    authentication_note: str = ""

    @property
    def class_name(self) -> str:
        return "".join(part.capitalize() for part in self.node_type.split("_")) + "Node"

    @property
    def signature_verified(self) -> bool:
        return self.delivery_authentication == "signed"

    @property
    def node_class_metadata(self) -> TriggerNodeClassMetadata:
        return TriggerNodeClassMetadata(
            node_type=self.node_type,
            class_name=self.class_name,
            display_name=self.display_name,
            description=self.description,
            category=self.category,
            icon=self.icon,
            base_class="WebhookTriggerNode",
            parameters_schema="NativeProviderTriggerParams",
            registration_module="app.nodes.native_provider_triggers",
            delivery_authentication=self.delivery_authentication,
            signature_verified=self.signature_verified,
            handshake=self.handshake_kind,
        )

    def verify(self, ctx: WebhookPresetContext) -> None:
        self.verifier(ctx)

    def challenge_response(self, ctx: WebhookPresetContext) -> WebhookChallenge | None:
        if self.challenge is None:
            return None
        return self.challenge(ctx)

    def delivery_key(self, ctx: WebhookPresetContext) -> str | None:
        return handshake_trigger_delivery_key(self.node_type, ctx.headers, ctx.raw_body, ctx.params)

    def to_webhook_preset_spec(self) -> WebhookPresetSpec:
        """Adapt to the existing preset registry without duplicating runtime."""
        return WebhookPresetSpec(
            node_type=self.node_type,
            display_name=self.display_name,
            category=self.category,
            description=self.description,
            signature_scheme=self.signature_scheme,
            verifier=self.verifier,
            event_id=self.event_id,
            credentials=self.credentials,
            challenge=self.challenge,
            get_challenge=self.get_challenge,
            transport=self.transport,
            default_tolerance_seconds=self.default_tolerance_seconds,
            docs_url=self.docs_url,
            icon=self.icon,
        )


@dataclass(frozen=True)
class HandshakeTriggerResult:
    """Outcome of :func:`handle_handshake_trigger`."""

    spec: HandshakeTriggerSpec
    challenge: WebhookChallenge | None = None
    delivery_key: str | None = None

    @property
    def is_challenge(self) -> bool:
        return self.challenge is not None


# ---------------------------------------------------------------------------
# Small parsing helpers
# ---------------------------------------------------------------------------


def _json_or_none(raw: bytes) -> Any:
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


def _json_dict(ctx: WebhookPresetContext, provider: str) -> dict[str, Any]:
    data = _json_or_none(ctx.raw_body)
    if not isinstance(data, dict):
        raise WebhookPresetVerificationError(f"{provider} webhook body must be a JSON object.")
    return data


def _text_field(data: Mapping[str, Any], key: str, provider: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise WebhookPresetVerificationError(f"{provider} webhook field '{key}' is required.")
    return value.strip()


def _required_header(ctx: WebhookPresetContext, name: str) -> str:
    value = ctx.header(name)
    if not value:
        raise WebhookPresetVerificationError(f"Missing {name} header.")
    return value


def _constant_time(value: str, expected: str) -> bool:
    """Compare header/query text without raising on non-ASCII input."""
    return hmac.compare_digest(value.encode("utf-8"), expected.encode("utf-8"))


def _as_int(value: Any, field: str, provider: str) -> int:
    if isinstance(value, bool):
        raise WebhookPresetVerificationError(f"{provider} webhook field '{field}' must be an integer.")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    raise WebhookPresetVerificationError(f"{provider} webhook field '{field}' must be an integer.")


def _iso_timestamp(value: Any, field: str, provider: str) -> float:
    text = str(value or "").strip()
    if not text:
        raise WebhookPresetVerificationError(f"{provider} webhook field '{field}' is required.")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise WebhookPresetVerificationError(f"{provider} webhook field '{field}' must be ISO-8601.") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


def _b64url_decode(value: str) -> bytes:
    text = str(value or "").strip().replace("-", "+").replace("_", "/")
    text += "=" * (-len(text) % 4)
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise WebhookPresetVerificationError("Invalid base64url value.") from exc


def _clockify_leeway(ctx: WebhookPresetContext) -> int:
    raw = ctx.params.get("timestamp_tolerance_seconds")
    if raw is None or str(raw).strip() == "":
        return 60
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 60
    return max(0, min(value, 300))


def _numeric_claim(payload: Mapping[str, Any], name: str) -> float:
    value = payload.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WebhookPresetVerificationError(f"Clockify webhook JWT claim '{name}' must be numeric.")
    return float(value)


def _string_claim(payload: Mapping[str, Any], name: str) -> str:
    value = payload.get(name)
    if not isinstance(value, str) or not value.strip():
        raise WebhookPresetVerificationError(f"Clockify webhook JWT claim '{name}' is required.")
    return value.strip()


def _load_clockify_public_key(pem: str):
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    raw = pem.encode("utf-8")
    try:
        certificate = x509.load_pem_x509_certificate(raw)
        public_key = certificate.public_key()
    except ValueError:
        try:
            public_key = serialization.load_pem_public_key(raw)
        except ValueError as exc:
            raise WebhookPresetVerificationError(
                "Configured Clockify public key/certificate is not valid PEM."
            ) from exc
    if not isinstance(public_key, rsa.RSAPublicKey):
        raise WebhookPresetVerificationError("Clockify webhook verification requires an RSA public key.")
    return public_key


# ---------------------------------------------------------------------------
# Keap: X-Hook-Secret handshake
# ---------------------------------------------------------------------------


def _keap_challenge(ctx: WebhookPresetContext) -> WebhookChallenge | None:
    if str(ctx.method or "").upper() != "POST":
        return None
    incoming = ctx.header("x-hook-secret")
    if not incoming:
        return None
    if len(incoming) > _MAX_CHALLENGE_LENGTH:
        raise WebhookPresetVerificationError("Keap X-Hook-Secret is too long.")
    configured = ctx.param("secret")
    if configured and not _constant_time(incoming, configured):
        raise WebhookPresetVerificationError("Keap X-Hook-Secret does not match the secret stored on this trigger.")
    return WebhookChallenge(
        status_code=200,
        body="",
        headers={"X-Hook-Secret": incoming},
        store_secret=None if configured else incoming,
        metadata={
            "provider": "keap",
            "handshake": True,
            "verification": "x-hook-secret",
        },
    )


def _verify_keap(ctx: WebhookPresetContext) -> None:
    """Validate a Keap delivery envelope.

    Keap does not sign event deliveries.  The only real check is that the
    subscription completed the ``X-Hook-Secret`` handshake (the stored secret)
    plus the documented payload shape.  The spec advertises this as
    ``handshake_only`` instead of pretending the delivery is signed.
    """
    if str(ctx.method or "").upper() != "POST":
        raise WebhookPresetVerificationError("Keap webhook deliveries must use POST.")
    if ctx.header("x-hook-secret"):
        raise WebhookPresetVerificationError("Keap handshake requests must be answered without starting an execution.")
    if not ctx.param("secret"):
        raise WebhookPresetVerificationError(
            "Keap REST Hook is not verified: store the X-Hook-Secret from the "
            "subscription handshake before accepting deliveries."
        )
    data = _json_dict(ctx, "Keap")
    _text_field(data, "event_key", "Keap")
    _text_field(data, "object_type", "Keap")
    object_keys = data.get("object_keys")
    if not isinstance(object_keys, list) or not object_keys:
        raise WebhookPresetVerificationError("Keap webhook field 'object_keys' must be a non-empty array.")
    if len(object_keys) > 1000:
        raise WebhookPresetVerificationError("Keap webhook field 'object_keys' exceeds the documented 1000 item limit.")
    for index, entry in enumerate(object_keys):
        if not isinstance(entry, dict):
            raise WebhookPresetVerificationError(f"Keap webhook object_keys[{index}] must be an object.")
        if entry.get("id") is None or str(entry.get("id")).strip() == "":
            raise WebhookPresetVerificationError(f"Keap webhook object_keys[{index}].id is required.")
        _iso_timestamp(entry.get("timestamp"), f"object_keys[{index}].timestamp", "Keap")


def _keap_event_id(headers: Mapping[str, str], raw: bytes, params: Mapping[str, Any]) -> str | None:
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    event_key = str(data.get("event_key") or "").strip()
    object_keys = data.get("object_keys")
    if not event_key or not isinstance(object_keys, list) or not object_keys:
        return None
    first = object_keys[0] if isinstance(object_keys[0], dict) else {}
    identifier = first.get("id")
    if identifier is None:
        return None
    digest = hashlib.sha256(raw).hexdigest()[:16]
    return f"{event_key}:{data.get('object_type', '')}:{identifier}:{first.get('timestamp', '')}:{digest}"


# ---------------------------------------------------------------------------
# Strava: GET hub.verify_token challenge, unsigned event POSTs
# ---------------------------------------------------------------------------


def _strava_get_challenge(query: Mapping[str, str], params: Mapping[str, Any]) -> str:
    mode = str(query.get("hub.mode") or "").strip()
    if mode != "subscribe":
        raise WebhookPresetVerificationError("Invalid Strava webhook challenge: hub.mode must be 'subscribe'.")
    expected = str(params.get("verify_token") or "").strip()
    if not expected:
        raise WebhookPresetVerificationError("Strava webhook verify token is not configured on the trigger node.")
    provided = str(query.get("hub.verify_token") or "")
    if not provided or not _constant_time(provided, expected):
        raise WebhookPresetVerificationError("Invalid Strava webhook verify token.")
    challenge = query.get("hub.challenge")
    if challenge is None or str(challenge) == "":
        raise WebhookPresetVerificationError("Missing hub.challenge in Strava webhook verification request.")
    if len(str(challenge)) > _MAX_CHALLENGE_LENGTH:
        raise WebhookPresetVerificationError("Strava webhook challenge is too long.")
    return str(challenge)


def _strava_challenge(ctx: WebhookPresetContext) -> WebhookChallenge | None:
    if str(ctx.method or "").upper() != "GET":
        return None
    return WebhookChallenge(
        status_code=200,
        body=_strava_get_challenge(ctx.query, ctx.params),
        content_type="text/plain; charset=utf-8",
        metadata={"provider": "strava", "handshake": True},
    )


def _verify_strava(ctx: WebhookPresetContext) -> None:
    """Validate a Strava event delivery.

    Strava does not sign event POSTs.  The verifier therefore enforces the
    documented event shape and the configured subscription id; it never
    reports a delivery signature.  The handshake verify token is also required
    so a trigger cannot silently lose the only subscription proof it has.
    """
    if str(ctx.method or "").upper() != "POST":
        raise WebhookPresetVerificationError("Strava webhook deliveries must use POST (GET is the challenge).")
    if not ctx.param("verify_token"):
        raise WebhookPresetVerificationError("Strava webhook verify token is not configured on the trigger node.")
    configured_subscription = ctx.param("subscription_id")
    if not configured_subscription:
        raise WebhookPresetVerificationError("Strava subscription id is not configured on the trigger node.")
    data = _json_dict(ctx, "Strava")
    object_type = _text_field(data, "object_type", "Strava")
    if object_type not in _STRAVA_OBJECT_TYPES:
        raise WebhookPresetVerificationError("Strava webhook object_type must be 'activity' or 'athlete'.")
    aspect_type = _text_field(data, "aspect_type", "Strava")
    if aspect_type not in _STRAVA_ASPECT_TYPES:
        raise WebhookPresetVerificationError("Strava webhook aspect_type must be create, update or delete.")
    for field in ("object_id", "event_time", "subscription_id", "owner_id"):
        _as_int(data.get(field), field, "Strava")
    updates = data.get("updates")
    if updates is not None and not isinstance(updates, dict):
        raise WebhookPresetVerificationError("Strava webhook field 'updates' must be an object when present.")
    provided_subscription = str(data.get("subscription_id"))
    if not _constant_time(provided_subscription, configured_subscription):
        raise WebhookPresetVerificationError("Strava webhook subscription_id does not match this trigger.")


def _strava_event_id(headers: Mapping[str, str], raw: bytes, params: Mapping[str, Any]) -> str | None:
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    parts = [
        data.get("object_type"),
        data.get("object_id"),
        data.get("aspect_type"),
        data.get("event_time"),
    ]
    if any(part is None for part in parts):
        return None
    digest = hashlib.sha256(raw).hexdigest()[:16]
    return ":".join(str(part) for part in parts) + f":{digest}"


# ---------------------------------------------------------------------------
# Clockify: RS256 JWT in Clockify-Signature
# ---------------------------------------------------------------------------


def _clockify_jwt_header(token: str) -> dict[str, Any]:
    parts = token.split(".")
    if len(parts) != 3:
        raise WebhookPresetVerificationError("Invalid Clockify-Signature JWT format.")
    try:
        header = json.loads(_b64url_decode(parts[0]))
    except (ValueError, TypeError, UnicodeDecodeError) as exc:
        raise WebhookPresetVerificationError("Invalid Clockify-Signature JWT header.") from exc
    if not isinstance(header, dict):
        raise WebhookPresetVerificationError("Invalid Clockify-Signature JWT header.")
    if str(header.get("alg") or "") != "RS256":
        raise WebhookPresetVerificationError("Clockify-Signature JWT must use the RS256 algorithm.")
    return header


def _verify_clockify(ctx: WebhookPresetContext) -> None:
    if str(ctx.method or "").upper() != "POST":
        raise WebhookPresetVerificationError("Clockify webhook deliveries must use POST.")
    token = _required_header(ctx, "clockify-signature")
    if len(token) > 8192:
        raise WebhookPresetVerificationError("Clockify-Signature is too long.")
    pem = ctx.param("public_key_pem") or ctx.param("clockify_public_key_pem") or ctx.param("certificate_pem")
    if not pem:
        raise WebhookPresetVerificationError(
            "Clockify add-on webhook public key is not configured on the trigger node."
        )
    addon_key = ctx.param("addon_key")
    if not addon_key:
        raise WebhookPresetVerificationError("Clockify add-on key is not configured on the trigger node.")
    _clockify_jwt_header(token)
    public_key = _load_clockify_public_key(pem)
    import jwt as pyjwt

    try:
        payload = pyjwt.decode(
            token,
            public_key,
            algorithms=["RS256"],
            options={
                "verify_exp": False,
                "verify_nbf": False,
                "verify_iat": False,
                "verify_aud": False,
                "verify_iss": False,
                "require": [],
            },
        )
    except (pyjwt.PyJWTError, ValueError, TypeError) as exc:
        raise WebhookPresetVerificationError("Invalid Clockify-Signature JWT signature or structure.") from exc
    if not isinstance(payload, dict):
        raise WebhookPresetVerificationError("Invalid Clockify-Signature JWT payload.")
    for required in ("exp", "iss", "sub", "type"):
        if required not in payload:
            raise WebhookPresetVerificationError(f"Clockify-Signature JWT claim '{required}' is required.")
    if payload.get("iss") != "clockify":
        raise WebhookPresetVerificationError("Clockify-Signature JWT issuer must be 'clockify'.")
    if payload.get("type") != "addon":
        raise WebhookPresetVerificationError("Clockify-Signature JWT type must be 'addon'.")
    subject = payload.get("sub")
    if not isinstance(subject, str) or not _constant_time(subject, addon_key):
        raise WebhookPresetVerificationError("Clockify-Signature JWT sub does not match the configured add-on key.")
    workspace = _string_claim(payload, "workspaceId")
    addon_id = _string_claim(payload, "addonId")
    expected_workspace = ctx.param("workspace_id")
    if expected_workspace and not _constant_time(workspace, expected_workspace):
        raise WebhookPresetVerificationError("Clockify-Signature JWT workspaceId does not match this trigger.")
    expected_addon_id = ctx.param("addon_id")
    if expected_addon_id and not _constant_time(addon_id, expected_addon_id):
        raise WebhookPresetVerificationError("Clockify-Signature JWT addonId does not match this trigger.")
    leeway = _clockify_leeway(ctx)
    expires = _numeric_claim(payload, "exp")
    if ctx.now > expires + leeway:
        raise WebhookPresetVerificationError("Clockify-Signature JWT has expired.")
    not_before = payload.get("nbf")
    if not_before is not None:
        if _numeric_claim(payload, "nbf") > ctx.now + leeway:
            raise WebhookPresetVerificationError("Clockify-Signature JWT is not valid yet.")
    issued_at = payload.get("iat")
    if issued_at is not None and _numeric_claim(payload, "iat") > ctx.now + leeway:
        raise WebhookPresetVerificationError("Clockify-Signature JWT was issued in the future.")


def _clockify_event_id(headers: Mapping[str, str], raw: bytes, params: Mapping[str, Any]) -> str | None:
    data = _json_or_none(raw)
    if not isinstance(data, dict):
        return None
    event = str(headers.get("clockify-webhook-event-type") or "").strip()
    identifier = None
    for key in ("id", "_id", "eventId", "webhookId", "timeEntryId"):
        if data.get(key) is not None:
            identifier = data[key]
            break
    if identifier is None:
        inner = data.get("data")
        if isinstance(inner, dict):
            for key in ("id", "_id", "eventId", "webhookId", "timeEntryId"):
                if inner.get(key) is not None:
                    identifier = inner[key]
                    break
    if identifier is None:
        return None
    return f"{event or 'event'}:{identifier}"


# ---------------------------------------------------------------------------
# Implemented registry
# ---------------------------------------------------------------------------


def _spec(
    node_type: str,
    display_name: str,
    description: str,
    signature_scheme: str,
    delivery_authentication: str,
    verifier: Verifier,
    event_id: EventIdExtractor,
    *,
    credentials: tuple[PresetCredentialField, ...] = (),
    challenge: ChallengeVerifier | None = None,
    get_challenge: GetChallengeVerifier | None = None,
    handshake_kind: str = "none",
    transport: str = "json",
    tolerance: int = 0,
    docs_url: str = "",
    authentication_note: str = "",
) -> HandshakeTriggerSpec:
    return HandshakeTriggerSpec(
        node_type=node_type,
        display_name=display_name,
        description=description,
        category="Triggers",
        signature_scheme=signature_scheme,
        delivery_authentication=delivery_authentication,
        verifier=verifier,
        event_id=event_id,
        credentials=credentials,
        challenge=challenge,
        get_challenge=get_challenge,
        handshake_kind=handshake_kind,
        transport=transport,
        default_tolerance_seconds=tolerance,
        docs_url=docs_url,
        icon="webhook",
        authentication_note=authentication_note,
    )


_SPECS: tuple[HandshakeTriggerSpec, ...] = (
    _spec(
        "clockify_trigger",
        "Clockify Trigger",
        "Receive Clockify add-on webhooks signed with an RS256 JWT.",
        "Clockify-Signature RS256 JWT validated with a configured public key",
        "signed",
        _verify_clockify,
        _clockify_event_id,
        credentials=(
            PresetCredentialField(
                name="public_key_pem",
                label="Clockify public key / certificate PEM",
                secret=False,
                description=(
                    "Clockify add-on signing public key or X.509 certificate. "
                    "Required: the JWT is never accepted without it."
                ),
            ),
            PresetCredentialField(
                name="addon_key",
                label="Clockify add-on key",
                secret=False,
                description=("Add-on manifest key; must equal the JWT 'sub' claim."),
            ),
            PresetCredentialField(
                name="workspace_id",
                label="Workspace id (optional)",
                required=False,
                secret=False,
                description="When set, the JWT workspaceId claim must match.",
            ),
            PresetCredentialField(
                name="addon_id",
                label="Add-on installation id (optional)",
                required=False,
                secret=False,
                description="When set, the JWT addonId claim must match.",
            ),
            PresetCredentialField(
                name="timestamp_tolerance_seconds",
                label="Clock skew (seconds)",
                required=False,
                secret=False,
                description="JWT exp/nbf/iat leeway; default 60s, capped at 300s.",
            ),
        ),
        tolerance=60,
        docs_url="https://dev-docs.marketplace.cake.com/clockify/build/authentication-and-authorization.html",
        authentication_note=(
            "RS256 signature and exp/iss/type/sub/workspaceId/addonId claims are "
            "mandatory. No JWKS URL or external key endpoint is accepted."
        ),
    ),
    _spec(
        "keap_trigger",
        "Keap Trigger",
        "Receive Keap REST Hook events after the X-Hook-Secret handshake.",
        "Keap X-Hook-Secret POST handshake (deliveries are not signed)",
        "handshake_only",
        _verify_keap,
        _keap_event_id,
        credentials=(
            PresetCredentialField(
                name="secret",
                label="Stored X-Hook-Secret",
                required=False,
                secret=True,
                description=(
                    "Persisted from the Keap verification POST; deliveries are rejected until this value exists."
                ),
            ),
        ),
        challenge=_keap_challenge,
        handshake_kind="post",
        docs_url="https://developer.infusionsoft.com/rest-hook-documentation/",
        authentication_note=(
            "The handshake proves endpoint ownership and the stored secret gates "
            "the trigger. Keap does not sign event deliveries, so no delivery "
            "signature is claimed or required."
        ),
    ),
    _spec(
        "strava_trigger",
        "Strava Trigger",
        "Receive Strava activity/athlete events after the GET verify challenge.",
        "Strava hub.verify_token GET challenge (event POSTs are unsigned)",
        "unsigned",
        _verify_strava,
        _strava_event_id,
        credentials=(
            PresetCredentialField(
                name="verify_token",
                label="Strava hub.verify_token",
                secret=True,
                description="Shared token Strava echoes in the subscription challenge.",
            ),
            PresetCredentialField(
                name="subscription_id",
                label="Strava subscription id",
                secret=False,
                description=(
                    "Subscription id returned by Strava when the webhook was created; event deliveries must match it."
                ),
            ),
        ),
        challenge=_strava_challenge,
        get_challenge=_strava_get_challenge,
        handshake_kind="get",
        docs_url="https://developers.strava.com/docs/webhooks/",
        authentication_note=(
            "The GET challenge verifies the subscription. Strava event POSTs have "
            "no signature; only the documented shape and subscription id are "
            "checked, and the spec reports delivery_authentication='unsigned'."
        ),
    ),
)

IMPLEMENTED_HANDSHAKE_TRIGGERS: dict[str, HandshakeTriggerSpec] = {spec.node_type: spec for spec in _SPECS}
HANDSHAKE_TRIGGER_KEYS: tuple[str, ...] = tuple(IMPLEMENTED_HANDSHAKE_TRIGGERS)


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------


def get_handshake_trigger(node_type: str) -> HandshakeTriggerSpec | None:
    return IMPLEMENTED_HANDSHAKE_TRIGGERS.get(str(node_type or ""))


def handshake_trigger_delivery_key(
    node_type: str,
    headers: Mapping[str, str],
    raw: bytes,
    params: Mapping[str, Any],
) -> str | None:
    """Stable idempotency key for a handshake-backed delivery."""
    spec = get_handshake_trigger(node_type)
    if spec is None:
        return None
    normalized = {str(key).lower(): str(value) for key, value in headers.items()}
    try:
        value = spec.event_id(normalized, raw, params)
    except Exception:
        value = None
    if not value:
        value = "body-sha256:" + hashlib.sha256(raw).hexdigest()
    key = f"handshake:{spec.node_type}:{value}"
    if len(key) > 128:
        key = f"handshake:{spec.node_type}:" + hashlib.sha256(key.encode("utf-8")).hexdigest()
    return key


def handle_handshake_trigger(
    node_type: str,
    ctx: WebhookPresetContext,
) -> HandshakeTriggerResult:
    """Verify a delivery or return its handshake response.

    Callers must answer ``result.challenge`` without starting an execution.
    On a normal delivery the result carries a non-empty ``delivery_key``.
    """
    spec = get_handshake_trigger(node_type)
    if spec is None:
        raise WebhookPresetVerificationError(f"Unknown handshake trigger: {node_type!r}.")
    challenge = spec.challenge_response(ctx)
    if challenge is not None:
        return HandshakeTriggerResult(spec=spec, challenge=challenge)
    spec.verify(ctx)
    return HandshakeTriggerResult(spec=spec, delivery_key=spec.delivery_key(ctx))


def webhook_preset_overrides() -> dict[str, WebhookPresetSpec]:
    """Preset specs for merging into ``IMPLEMENTED_WEBHOOK_PRESETS``.

    The existing receiver already handles a preset ``challenge`` before
    verification and a ``get_challenge`` on its GET route, so merging this dict
    wires all three triggers without changing the receiver.
    """
    return {key: spec.to_webhook_preset_spec() for key, spec in IMPLEMENTED_HANDSHAKE_TRIGGERS.items()}
