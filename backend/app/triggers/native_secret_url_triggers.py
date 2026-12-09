"""Native secret-URL trigger presets (Phase 48, W31).

Eight provider aliases remain after the signed (Phase 44), shared-secret
(Phase 45) and handshake (Phase 47) waves.  None of them signs inbound
deliveries and none documents a provider-issued shared token:

* ``affinity_trigger``
* ``emelia_trigger``
* ``eventbrite_trigger``
* ``jot_form_trigger``
* ``lone_scale_trigger``
* ``pushcut_trigger``
* ``the_hive_project_trigger`` (TheHive 5)
* ``the_hive_trigger`` (TheHive 4)

Their only documented inbound authentication is **URL secrecy**: the callback
URL is a bearer secret.  This module therefore implements them as native
``secret_url`` triggers with an explicit, enforced contract:

1. The trigger node must configure a high-entropy ``path_secret`` (or the
   legacy ``secret`` alias) of at least 24 characters.  A missing, short,
   low-entropy, periodic, or non-URL-safe secret is rejected before any
   request data is considered.
2. An inbound delivery authenticates when the configured secret is present as
   an exact path segment (optionally prefixed, see ``path_prefix``) **or** the
   request carries the secret in an operator-configured query parameter or
   header.  Every comparison uses :func:`hmac.compare_digest`.
3. No ``trust_all``, ``skip_verification`` or ``endpoint_url`` field exists.
   There is no way to disable authentication.
4. Catalog metadata reports ``auth="secret_url"``,
   ``signature_verification=False`` and ``token_verification=True``.  The
   metadata and descriptions never claim a provider signature, because there
   is none.

Authentication by URL secrecy is weaker than an HMAC delivery signature.  A
URL can leak through logs, browser history, proxy configuration, screenshots,
or a misdirected copy, and anyone who learns it can submit events.  The
module reports that limitation explicitly instead of presenting the trigger
as signed.

Integration order for a receiver:

1. Call :func:`handle_secret_url_trigger` with the raw request bytes before
   JSON parsing, idempotency lookup, or queueing an execution.
2. On :class:`SecretUrlVerificationError`, answer 401 and do not execute.
3. Use ``result.delivery_key`` for idempotency.  It uses a provider event id
   where one can be extracted and otherwise falls back to a raw body hash, so
   a delivery can never become an unkeyed replay.

The context is duck-typed for ``app.triggers.native_providers.VerificationContext``
and ``app.triggers.native_secret_triggers.SecretTriggerContext``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Mapping

if TYPE_CHECKING:
    from app.triggers.native_providers import NativeProviderVerificationError as _NativeVerificationError
else:
    try:  # Keep the exception catchable by the native runtime/receiver.
        from app.triggers.native_providers import (
            NativeProviderVerificationError as _NativeVerificationError,
        )
    except Exception:  # pragma: no cover - defensive during parallel workstreams
        _NativeVerificationError = ValueError
from urllib.parse import parse_qsl, unquote, urlparse

__all__ = [
    "IMPLEMENTED_SECRET_URL_TRIGGERS",
    "MIN_PATH_SECRET_LENGTH",
    "SECRET_URL_LIMITATION",
    "SECRET_URL_TRIGGER_KEYS",
    "SecretUrlCredentialField",
    "SecretUrlTriggerContext",
    "SecretUrlTriggerResult",
    "SecretUrlTriggerSpec",
    "SecretUrlVerificationError",
    "get_secret_url_trigger",
    "handle_secret_url_trigger",
    "path_secret_problem",
    "secret_url_trigger_delivery_key",
    "secret_url_trigger_native_specs",
    "validate_path_secret",
]


class SecretUrlVerificationError(_NativeVerificationError):
    """A secret-URL trigger failed configuration or authentication checks."""


# ---------------------------------------------------------------------------
# Catalog keys
# ---------------------------------------------------------------------------

SECRET_URL_TRIGGER_KEYS: tuple[str, ...] = (
    "affinity_trigger",
    "emelia_trigger",
    "eventbrite_trigger",
    "jot_form_trigger",
    "lone_scale_trigger",
    "pushcut_trigger",
    "the_hive_project_trigger",
    "the_hive_trigger",
)

#: URL secrecy is weaker than HMAC.  This text is surfaced in catalog metadata
#: and must never be softened into a signature claim.
SECRET_URL_LIMITATION = (
    "Inbound authentication is URL secrecy: the callback path (or an "
    "operator-configured query/header token) is a bearer secret. This is "
    "weaker than an HMAC delivery signature because the URL can leak through "
    "logs, proxies, browser history or screenshots, and anyone who learns it "
    "can submit events. The provider does not sign payloads, so Flowsmith "
    "never claims or performs signature verification for this trigger."
)

#: Minimum length of the configured path secret, mirroring the trigger path
#: policy (24 characters of URL-safe text).
MIN_PATH_SECRET_LENGTH = 24
MAX_PATH_SECRET_LENGTH = 255
_MIN_PATH_SECRET_UNIQUE_CHARS = 8
_MIN_PATH_SECRET_ENTROPY_BITS = 72.0

_PATH_SECRET_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_PATH_PREFIX_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_TOKEN_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")

_PATH_PREFIX_SEPARATORS = ("-", "_", ".")
_PATH_VALUE_PARAMS = ("path", "webhook_path")
_QUERY_NAME_PARAMS = ("secret_query_param", "secret_param")


# ---------------------------------------------------------------------------
# Context / result types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SecretUrlTriggerContext:
    """Raw request data handed to a secret-URL verifier.

    ``headers`` must be lower-cased by the caller.  ``params`` are the trigger
    node parameters (including ``path_secret``/``secret``, the registered
    ``path`` and any optional token names), while ``query`` contains only the
    request query string.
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
            raise SecretUrlVerificationError(
                "Webhook body must be UTF-8 form data."
            ) from exc
        fields: dict[str, str] = {}
        for key, value in parse_qsl(text, keep_blank_values=True):
            fields.setdefault(key, value)
        return fields


@dataclass(frozen=True)
class SecretUrlCredentialField:
    """A config value the verifier needs, surfaced to the node UI."""

    name: str
    label: str
    required: bool = True
    secret: bool = False
    description: str = ""


@dataclass(frozen=True)
class SecretUrlTriggerResult:
    """Outcome of :func:`handle_secret_url_trigger`.

    ``challenge`` is always ``None``: secret-URL providers use a normal POST
    delivery and have no handshake.  The attribute keeps the result
    shape-compatible with the preset/handshake receivers.
    """

    spec: "SecretUrlTriggerSpec"
    delivery_key: str | None = None
    challenge: None = None

    @property
    def is_challenge(self) -> bool:
        return False


Verifier = Callable[[SecretUrlTriggerContext], None]
EventIdExtractor = Callable[[Mapping[str, str], bytes, Mapping[str, Any]], str | None]


@dataclass(frozen=True)
class SecretUrlTriggerSpec:
    """Everything a receiver needs to treat a secret-URL alias as native."""

    node_type: str
    display_name: str
    category: str
    description: str
    auth_scheme: str
    token_location: str
    verifier: Verifier
    event_id: EventIdExtractor
    credentials: tuple[SecretUrlCredentialField, ...] = ()
    transport: str = "json"
    docs_url: str = ""
    icon: str = "webhook"

    @property
    def class_name(self) -> str:
        return "".join(part.capitalize() for part in self.node_type.split("_")) + "Node"

    @property
    def auth(self) -> str:
        """Documented inbound authentication: URL secrecy, not a signature."""
        return "secret_url"

    @property
    def signature_verification(self) -> bool:
        return False

    @property
    def token_verification(self) -> bool:
        return True

    @property
    def metadata(self) -> dict[str, Any]:
        """Catalog metadata: URL secrecy, never a signature claim."""
        return {
            "auth": self.auth,
            "signature_verification": self.signature_verification,
            "token_verification": self.token_verification,
            "token_locations": ("path", "query", "header"),
            "token_location": self.token_location,
            "path_secret_required": True,
            "path_secret_min_length": MIN_PATH_SECRET_LENGTH,
            "requires_endpoint": False,
            "trust_all": False,
            "delivery_authentication": "secret_url",
            "limitation": SECRET_URL_LIMITATION,
        }

    @property
    def node_class_metadata(self) -> dict[str, Any]:
        """Node-class metadata for a future registration layer."""
        return {
            "node_type": self.node_type,
            "class_name": self.class_name,
            "display_name": self.display_name,
            "description": self.description,
            "category": self.category,
            "icon": self.icon,
            "base_class": "WebhookTriggerNode",
            "parameters_schema": "NativeProviderTriggerParams",
            "registration_module": "app.nodes.native_provider_triggers",
            **self.metadata,
        }

    def as_dict(self) -> dict[str, Any]:
        return {
            **self.node_class_metadata,
            "auth_scheme": self.auth_scheme,
            "token_location": self.token_location,
            "transport": self.transport,
            "docs_url": self.docs_url,
            "credentials": [
                {
                    "name": field.name,
                    "label": field.label,
                    "required": field.required,
                    "secret": field.secret,
                    "description": field.description,
                }
                for field in self.credentials
            ],
        }

    def verify(self, ctx: SecretUrlTriggerContext) -> None:
        self.verifier(ctx)

    def delivery_key(self, ctx: SecretUrlTriggerContext) -> str | None:
        return secret_url_trigger_delivery_key(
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
            "default_tolerance_seconds": 0,
        }


# ---------------------------------------------------------------------------
# Secret validation
# ---------------------------------------------------------------------------


def _entropy_bits(value: str) -> float:
    """Shannon entropy of the configured secret in bits."""
    if not value:
        return 0.0
    total = len(value)
    per_char = -sum(
        (count / total) * math.log2(count / total)
        for count in Counter(value).values()
    )
    return per_char * total


def _is_repeated_pattern(value: str) -> bool:
    """True when the secret is a shorter block repeated verbatim."""
    length = len(value)
    for period in range(1, length // 2 + 1):
        if length % period:
            continue
        if value == value[:period] * (length // period):
            return True
    return False


def path_secret_problem(value: Any) -> str | None:
    """Return why ``value`` is not a usable path secret, or ``None``.

    The check is pure so node UIs can preview the same rule the verifier
    enforces.  Error strings never contain the secret value.
    """
    secret = str(value or "").strip() if value is not None else ""
    if not secret:
        return "a path secret is required"
    if len(secret) < MIN_PATH_SECRET_LENGTH:
        return f"the path secret must be at least {MIN_PATH_SECRET_LENGTH} characters"
    if len(secret) > MAX_PATH_SECRET_LENGTH:
        return f"the path secret must be at most {MAX_PATH_SECRET_LENGTH} characters"
    if not _PATH_SECRET_RE.fullmatch(secret):
        return "the path secret may only use URL-safe characters [A-Za-z0-9._-]"
    if len(set(secret)) < _MIN_PATH_SECRET_UNIQUE_CHARS:
        return "the path secret has too little entropy; use a generated random token"
    if _is_repeated_pattern(secret):
        return "the path secret is a repeated pattern; use a generated random token"
    if _entropy_bits(secret) < _MIN_PATH_SECRET_ENTROPY_BITS:
        return "the path secret has too little entropy; use a generated random token"
    return None


def validate_path_secret(value: Any, *, provider: str = "") -> str:
    """Validate and normalize a configured path secret or raise."""
    secret = str(value or "").strip() if value is not None else ""
    problem = path_secret_problem(secret)
    if problem is not None:
        prefix = f"{provider} webhook" if provider else "Webhook"
        raise SecretUrlVerificationError(f"{prefix}: {problem}.")
    return secret


# ---------------------------------------------------------------------------
# Path / token helpers
# ---------------------------------------------------------------------------


def _constant_time(value: str, expected: str) -> bool:
    """Compare text without leaking the common prefix length."""
    return hmac.compare_digest(value.encode("utf-8"), expected.encode("utf-8"))


def _configured_path_secret(ctx: SecretUrlTriggerContext, provider: str) -> str:
    raw = ctx.param("path_secret") or ctx.param("secret")
    if not raw:
        raise SecretUrlVerificationError(
            f"{provider} webhook path secret is not configured on the trigger "
            f"node. Set a high-entropy 'path_secret' of at least "
            f"{MIN_PATH_SECRET_LENGTH} characters."
        )
    return validate_path_secret(raw, provider=provider)


def _optional_token_name(
    ctx: SecretUrlTriggerContext, param: str, provider: str
) -> str:
    value = ctx.param(param)
    if not value:
        return ""
    if not _TOKEN_NAME_RE.fullmatch(value):
        raise SecretUrlVerificationError(
            f"{provider} webhook parameter '{param}' is not a valid "
            "header/query name."
        )
    return value


def _query_token_names(
    ctx: SecretUrlTriggerContext, provider: str
) -> tuple[str, ...]:
    """Configured query token names; ``secret_param`` is the canonical field."""
    names: list[str] = []
    for param in _QUERY_NAME_PARAMS:
        name = _optional_token_name(ctx, param, provider)
        if name and name not in names:
            names.append(name)
    return tuple(names)


def _optional_path_prefix(ctx: SecretUrlTriggerContext, provider: str) -> str:
    value = ctx.param("path_prefix")
    if not value:
        return ""
    if not _PATH_PREFIX_RE.fullmatch(value):
        raise SecretUrlVerificationError(
            f"{provider} webhook parameter 'path_prefix' may only use "
            "URL-safe characters [A-Za-z0-9._-] and at most 64 characters."
        )
    return value


def _path_sources(ctx: SecretUrlTriggerContext) -> tuple[str, ...]:
    sources: list[str] = []
    url = str(getattr(ctx, "url", "") or "").strip()
    if url:
        sources.append(url)
    for name in _PATH_VALUE_PARAMS:
        configured = ctx.param(name)
        if configured:
            sources.append(configured)
    return tuple(sources)


def _path_segments(value: str) -> list[str]:
    text = str(value or "").strip()
    if not text:
        return []
    if "://" in text or text.startswith("//"):
        text = urlparse(text).path
    text = text.split("?", 1)[0].split("#", 1)[0]
    return [unquote(segment) for segment in text.split("/") if segment]


def _expected_path_segments(secret: str, prefix: str) -> tuple[str, ...]:
    expected = [secret]
    if prefix:
        expected.extend(
            f"{prefix}{separator}{secret}"
            for separator in _PATH_PREFIX_SEPARATORS
        )
    return tuple(expected)


def _segment_contains_delimited_secret(segment: str, secret: str) -> bool:
    """True when ``secret`` appears as a whole delimiter-bounded token.

    Every candidate slice is compared with :func:`hmac.compare_digest`; the
    loop never stops early, so a matching token does not shorten the remaining
    work.  The delimiters keep an incidental substring from authenticating.
    """
    length = len(secret)
    if length == 0 or len(segment) < length:
        return False
    matched = False
    for start in range(len(segment) - length + 1):
        end = start + length
        before_ok = start == 0 or segment[start - 1] in _PATH_PREFIX_SEPARATORS
        after_ok = end == len(segment) or segment[end] in _PATH_PREFIX_SEPARATORS
        if not (before_ok and after_ok):
            continue
        matched = _constant_time(segment[start:end], secret) or matched
    return matched


def _path_matches(value: str, secret: str, prefix: str) -> bool:
    """True when a path segment carries the configured secret.

    With ``path_prefix`` set, only the exact secret or
    ``<prefix><separator><secret>`` segments are accepted.  Without a prefix,
    the secret may also appear as a delimiter-bounded token inside the webhook
    segment (for example ``affinity-<secret>``).  Comparisons are
    constant-time and exhaustive: every segment is checked against every
    accepted form even after a match.
    """
    expected = _expected_path_segments(secret, prefix)
    matched = False
    for segment in _path_segments(value):
        for candidate in expected:
            matched = _constant_time(segment, candidate) or matched
        if not prefix:
            matched = _segment_contains_delimited_secret(segment, secret) or matched
    return matched


def _token_matches(provided: str, secret: str) -> bool:
    if not provided:
        return False
    return _constant_time(provided, secret)


def _verify_secret_url(
    ctx: SecretUrlTriggerContext,
    provider: str,
) -> None:
    """Enforce the secret-URL contract; fail closed on every misconfiguration."""
    method = str(getattr(ctx, "method", "") or "").upper()
    if method and method != "POST":
        raise SecretUrlVerificationError(
            f"{provider} webhook deliveries must use POST."
        )

    # Validate configuration before looking at any request-controlled value.
    secret = _configured_path_secret(ctx, provider)
    query_names = _query_token_names(ctx, provider)
    header_name = _optional_token_name(ctx, "secret_header", provider)
    path_prefix = _optional_path_prefix(ctx, provider)

    sources = _path_sources(ctx)
    if not sources:
        raise SecretUrlVerificationError(
            f"{provider} webhook request path is unavailable, so URL secrecy "
            "cannot be verified."
        )

    path_ok = False
    for source in sources:
        path_ok = _path_matches(source, secret, path_prefix) or path_ok

    query_ok = False
    for name in query_names:
        provided = str(ctx.query.get(name) or "").strip()
        query_ok = _token_matches(provided, secret) or query_ok

    header_ok = False
    if header_name:
        header_ok = _token_matches(ctx.header(header_name), secret)

    if not (path_ok or query_ok or header_ok):
        raise SecretUrlVerificationError(
            f"{provider} webhook authentication failed: the request path does "
            "not contain the configured secret URL and no valid query/header "
            "token was presented."
        )


# ---------------------------------------------------------------------------
# Body parsing and event id extraction
# ---------------------------------------------------------------------------


def _json_or_none(raw: bytes) -> Any:
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


def _form_or_none(raw: bytes) -> dict[str, str] | None:
    if not raw:
        return None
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


def _body_fields(raw: bytes) -> dict[str, Any]:
    """Return a JSON object or form fields; never a bare array/string."""
    data = _json_or_none(raw)
    if isinstance(data, dict):
        return data
    return _form_or_none(raw) or {}


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _first_text(data: Mapping[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = _text(data.get(key))
        if value:
            return value
    return ""


def _nested_dict(data: Mapping[str, Any], *keys: str) -> dict[str, Any]:
    for key in keys:
        value = data.get(key)
        if isinstance(value, dict):
            return value
    return {}


def _join(*parts: str) -> str:
    return ":".join(part for part in parts if part)


def _header_event_id(headers: Mapping[str, str]) -> str | None:
    for name in ("x-event-id", "x-request-id", "x-delivery-id", "x-webhook-id"):
        value = _text(headers.get(name))
        if value:
            return f"header:{name}:{value}"
    return None


def _affinity_event_id(
    headers: Mapping[str, str], raw: bytes, params: Mapping[str, Any]
) -> str | None:
    data = _body_fields(raw)
    for key in ("event_id", "eventId", "delivery_id", "deliveryId"):
        value = _text(data.get(key))
        if value:
            return f"event:{value}"
    entity = _nested_dict(data, "entity", "data")
    object_id = _first_text(entity, ("id", "_id"))
    event_type = _first_text(data, ("type", "object_type", "objectType"))
    action = _first_text(data, ("action", "event"))
    stamp = _first_text(data, ("timestamp", "created_at", "occurred_at"))
    if not object_id:
        object_id = _first_text(data, ("id", "_id"))
    if object_id:
        return "entity:" + _join(event_type, object_id, action, stamp)
    if event_type or action or stamp:
        return "event:" + _join(event_type, action, stamp)
    return _header_event_id(headers)


def _emelia_event_id(
    headers: Mapping[str, str], raw: bytes, params: Mapping[str, Any]
) -> str | None:
    data = _body_fields(raw)
    for key in ("event_id", "eventId", "delivery_id", "deliveryId"):
        value = _text(data.get(key))
        if value:
            return f"event:{value}"
    event_type = _first_text(data, ("event", "type"))
    identifier = _first_text(data, ("id", "_id"))
    contact = _nested_dict(data, "contact", "subscriber", "data")
    if not identifier:
        identifier = _first_text(contact, ("id", "_id"))
    if identifier:
        return "event:" + _join(event_type, identifier)
    stamp = _first_text(data, ("timestamp", "created_at", "occurred_at"))
    if event_type or stamp:
        return "event:" + _join(event_type, stamp)
    return _header_event_id(headers)


def _eventbrite_event_id(
    headers: Mapping[str, str], raw: bytes, params: Mapping[str, Any]
) -> str | None:
    data = _body_fields(raw)
    api_url = _first_text(
        data, ("api_url", "apiUrl", "resource_url", "resourceUrl")
    )
    config = _nested_dict(data, "config")
    action = _first_text(config, ("action",))
    if api_url:
        segments = _path_segments(api_url)
        if len(segments) >= 2:
            return "resource:" + _join(segments[-2], segments[-1], action)
        if segments:
            return "resource:" + _join(segments[-1], action)
    for key in ("event_id", "eventId", "delivery_id", "deliveryId", "id", "_id"):
        value = _text(data.get(key))
        if value:
            return "event:" + _join(value, action)
    return _header_event_id(headers)


def _jot_form_event_id(
    headers: Mapping[str, str], raw: bytes, params: Mapping[str, Any]
) -> str | None:
    data = _body_fields(raw)
    form = _first_text(data, ("formID", "formId", "form_id"))
    submission = _first_text(
        data,
        (
            "submissionID",
            "submissionId",
            "submission_id",
            "uniqueid",
            "uniqueId",
            "unique_id",
            "entry_id",
            "id",
        ),
    )
    if submission:
        return "submission:" + _join(form, submission)
    return _header_event_id(headers)


def _lone_scale_event_id(
    headers: Mapping[str, str], raw: bytes, params: Mapping[str, Any]
) -> str | None:
    data = _body_fields(raw)
    for key in ("event_id", "eventId", "delivery_id", "deliveryId", "webhook_id"):
        value = _text(data.get(key))
        if value:
            return f"event:{value}"
    event_type = _first_text(data, ("event", "type"))
    inner = _nested_dict(data, "data", "payload")
    identifier = _first_text(inner, ("id", "_id"))
    if not identifier:
        identifier = _first_text(data, ("id", "_id"))
    if identifier:
        return "event:" + _join(event_type, identifier)
    stamp = _first_text(data, ("timestamp", "created_at", "occurred_at"))
    if event_type or stamp:
        return "event:" + _join(event_type, stamp)
    return _header_event_id(headers)


def _pushcut_event_id(
    headers: Mapping[str, str], raw: bytes, params: Mapping[str, Any]
) -> str | None:
    data = _body_fields(raw)
    for key in ("event_id", "eventId", "delivery_id", "deliveryId"):
        value = _text(data.get(key))
        if value:
            return f"event:{value}"
    event_type = _first_text(data, ("event", "type", "action"))
    inner = _nested_dict(data, "data", "notification")
    identifier = _first_text(inner, ("id", "_id"))
    if not identifier:
        identifier = _first_text(data, ("id", "_id"))
    if identifier:
        return "event:" + _join(event_type, identifier)
    if event_type:
        return f"event:{event_type}"
    return _header_event_id(headers)


def _the_hive_event_id(
    headers: Mapping[str, str], raw: bytes, params: Mapping[str, Any]
) -> str | None:
    data = _body_fields(raw)
    object_type = _first_text(data, ("objectType", "object_type", "type"))
    object_id = _first_text(data, ("objectId", "object_id", "_id", "id"))
    operation = _first_text(data, ("operation", "event", "action"))
    if object_id:
        return "object:" + _join(object_type, object_id, operation)
    details = _nested_dict(data, "details")
    details_id = _first_text(details, ("id", "_id"))
    if details_id:
        return "object:" + _join(object_type, details_id, operation)
    if object_type or operation:
        return "event:" + _join(object_type, operation)
    return _header_event_id(headers)


# ---------------------------------------------------------------------------
# Credential fields
# ---------------------------------------------------------------------------


def _common_credentials() -> tuple[SecretUrlCredentialField, ...]:
    return (
        SecretUrlCredentialField(
            name="path_secret",
            label="Secret URL path token",
            secret=True,
            description=(
                "High-entropy random token of at least 24 URL-safe characters. "
                "It must appear as an exact path segment of the public webhook "
                "path (optionally as '<path_prefix>-<path_secret>'). The legacy "
                "'secret' parameter is accepted as an alias. Never logged."
            ),
        ),
        SecretUrlCredentialField(
            name="path_prefix",
            label="Secret path prefix (optional)",
            required=False,
            secret=False,
            description=(
                "Optional non-secret namespace prefix, for example 'affinity'. "
                "Accepts '<prefix>-<path_secret>', '<prefix>_<path_secret>' or "
                "'<prefix>.<path_secret>' as the path segment."
            ),
        ),
        SecretUrlCredentialField(
            name="secret_param",
            label="Query token parameter (optional)",
            required=False,
            secret=False,
            description=(
                "Optional query parameter name carrying the same path secret. "
                "When empty, query tokens are not accepted. The explicit "
                "'secret_query_param' alias is also honored."
            ),
        ),
        SecretUrlCredentialField(
            name="secret_header",
            label="Header token name (optional)",
            required=False,
            secret=False,
            description=(
                "Optional header name carrying the same path secret. When "
                "empty, header tokens are not accepted."
            ),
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
    *,
    verifier: Verifier,
    event_id: EventIdExtractor,
    docs_url: str,
) -> SecretUrlTriggerSpec:
    return SecretUrlTriggerSpec(
        node_type=node_type,
        display_name=display_name,
        category=category,
        description=description,
        auth_scheme=(
            "Secret URL path bearer token (operator-generated, constant-time "
            "compared); no provider signature"
        ),
        token_location=(
            "path: exact webhook path segment (optional query/header token "
            "when configured)"
        ),
        verifier=verifier,
        event_id=event_id,
        credentials=_common_credentials(),
        transport="json",
        docs_url=docs_url,
        icon="webhook",
    )


_SPECS: tuple[SecretUrlTriggerSpec, ...] = (
    _spec(
        "affinity_trigger",
        "Affinity Trigger",
        "Sales",
        "Receive Affinity webhook events authenticated by a secret URL path.",
        verifier=lambda ctx: _verify_secret_url(ctx, "Affinity"),
        event_id=_affinity_event_id,
        docs_url="https://developer.affinity.co/",
    ),
    _spec(
        "emelia_trigger",
        "Emelia Trigger",
        "Communication",
        "Receive Emelia campaign webhook events authenticated by a secret URL path.",
        verifier=lambda ctx: _verify_secret_url(ctx, "Emelia"),
        event_id=_emelia_event_id,
        docs_url="https://help.emelia.io/",
    ),
    _spec(
        "eventbrite_trigger",
        "Eventbrite Trigger",
        "Sales",
        "Receive Eventbrite webhook events authenticated by a secret URL path.",
        verifier=lambda ctx: _verify_secret_url(ctx, "Eventbrite"),
        event_id=_eventbrite_event_id,
        docs_url="https://www.eventbrite.com/platform/docs/webhooks",
    ),
    _spec(
        "jot_form_trigger",
        "Jotform Trigger",
        "Communication",
        "Receive Jotform submission webhooks authenticated by a secret URL path.",
        verifier=lambda ctx: _verify_secret_url(ctx, "Jotform"),
        event_id=_jot_form_event_id,
        docs_url="https://www.jotform.com/help/245-how-to-setup-a-webhook-with-jotform/",
    ),
    _spec(
        "lone_scale_trigger",
        "LoneScale Trigger",
        "Sales",
        "Receive LoneScale webhook events authenticated by a secret URL path.",
        verifier=lambda ctx: _verify_secret_url(ctx, "LoneScale"),
        event_id=_lone_scale_event_id,
        docs_url="https://docs.lonescale.com/",
    ),
    _spec(
        "pushcut_trigger",
        "Pushcut Trigger",
        "Communication",
        "Receive Pushcut webhook events authenticated by a secret URL path.",
        verifier=lambda ctx: _verify_secret_url(ctx, "Pushcut"),
        event_id=_pushcut_event_id,
        docs_url="https://www.pushcut.io/webhook.html",
    ),
    _spec(
        "the_hive_project_trigger",
        "TheHive 5 Trigger",
        "Development",
        "Receive TheHive 5 webhook notifications authenticated by a secret URL path.",
        verifier=lambda ctx: _verify_secret_url(ctx, "TheHive 5"),
        event_id=_the_hive_event_id,
        docs_url="https://docs.strangebee.com/thehive/",
    ),
    _spec(
        "the_hive_trigger",
        "TheHive Trigger",
        "Development",
        "Receive TheHive 4 webhook notifications authenticated by a secret URL path.",
        verifier=lambda ctx: _verify_secret_url(ctx, "TheHive"),
        event_id=_the_hive_event_id,
        docs_url="https://docs.thehive-project.org/",
    ),
)

IMPLEMENTED_SECRET_URL_TRIGGERS: dict[str, SecretUrlTriggerSpec] = {
    spec.node_type: spec for spec in _SPECS
}

_MISSING_KEYS = set(SECRET_URL_TRIGGER_KEYS) - set(IMPLEMENTED_SECRET_URL_TRIGGERS)
if _MISSING_KEYS:  # pragma: no cover - catalog construction guard
    raise RuntimeError(
        "Secret-URL trigger catalog is missing specs for: "
        f"{sorted(_MISSING_KEYS)}"
    )


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------


def get_secret_url_trigger(node_type: str) -> SecretUrlTriggerSpec | None:
    return IMPLEMENTED_SECRET_URL_TRIGGERS.get(str(node_type or ""))


def secret_url_trigger_delivery_key(
    node_type: str,
    headers: Mapping[str, str],
    raw: bytes,
    params: Mapping[str, Any],
) -> str | None:
    """Stable idempotency value for a secret-URL delivery, or None if unknown."""
    spec = IMPLEMENTED_SECRET_URL_TRIGGERS.get(str(node_type or ""))
    if spec is None:
        return None
    normalized = {str(key).lower(): str(value) for key, value in headers.items()}
    try:
        value = spec.event_id(normalized, raw, params)
    except Exception:
        value = None
    if not value:
        value = "body-sha256:" + hashlib.sha256(raw).hexdigest()
    key = f"secret_url:{spec.node_type}:{value}"
    if len(key) > 128:
        key = (
            f"secret_url:{spec.node_type}:"
            + hashlib.sha256(key.encode("utf-8")).hexdigest()
        )
    return key


def handle_secret_url_trigger(
    node_type: str,
    ctx: SecretUrlTriggerContext,
) -> SecretUrlTriggerResult:
    """Verify a secret-URL delivery; never returns a result on auth failure."""
    spec = get_secret_url_trigger(node_type)
    if spec is None:
        raise SecretUrlVerificationError(
            f"Unknown secret-URL trigger preset: {node_type!r}."
        )
    spec.verify(ctx)
    return SecretUrlTriggerResult(spec=spec, delivery_key=spec.delivery_key(ctx))


def secret_url_trigger_native_specs() -> dict[str, Any]:
    """Adapt every secret-URL preset to a ``NativeProviderSpec``.

    ``native_providers`` is imported lazily so importing this module never
    creates a cycle.  The caller should merge the returned mapping into the
    native provider registry after adding the credential fields to
    ``NativeProviderTriggerParams``.  The existing native receiver does not
    read the ``metadata`` property; expose it separately in the catalog.
    """
    from app.triggers.native_providers import NativeProviderSpec

    return {
        spec.node_type: NativeProviderSpec(**spec.native_spec_kwargs())
        for spec in IMPLEMENTED_SECRET_URL_TRIGGERS.values()
    }
