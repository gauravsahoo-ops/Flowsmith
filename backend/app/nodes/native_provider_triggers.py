"""Native provider trigger nodes for signed-webhook providers.

The first wave lives in :mod:`app.triggers.native_providers`; the Phase 44
preset wave is adapted from :mod:`app.triggers.native_webhook_presets`, the
Phase 45 shared-secret/token wave from
:mod:`app.triggers.native_secret_triggers`, and the Phase 48 secret-URL wave
from :mod:`app.triggers.native_secret_url_triggers`, all through the same
factory. Each class is generated from a
:class:`~app.triggers.native_providers.NativeProviderSpec` and subclasses
:class:`~app.nodes.webhook.WebhookTriggerNode`.  They are trigger-only presets:
the public webhook receiver in :mod:`app.api.webhooks` performs the
provider-specific verification before parsing the payload or dispatching an
execution.
"""

from __future__ import annotations

from pydantic import Field

from app.nodes.manual_trigger import ManualTriggerNode, ManualTriggerParams
from app.nodes.registry import register
from app.nodes.webhook import WebhookTriggerNode, WebhookTriggerParams
from app.triggers.native_lifecycle_triggers import get_lifecycle_trigger
from app.triggers.native_providers import (
    IMPLEMENTED_PROVIDERS,
    create_native_trigger_node_class,
    handshake_native_provider_specs,
    preset_native_provider_specs,
)


class NativeProviderTriggerParams(WebhookTriggerParams):
    """Shared parameters for the native provider webhook triggers."""

    secret: str | None = Field(
        default=None,
        max_length=512,
        description=(
            "Provider signing secret/app secret/auth token. Required: the native "
            "receiver rejects unsigned deliveries."
        ),
    )
    verify_token: str | None = Field(
        default=None,
        max_length=256,
        description="Meta (Facebook/WhatsApp) hub.verify_token challenge value.",
    )
    secondary_secret: str | None = Field(
        default=None,
        max_length=512,
        description="Optional Box secondary signature key for key rotation.",
    )
    timestamp_tolerance_seconds: int | None = Field(
        default=None,
        ge=0,
        le=86_400,
        description=(
            "Replay window for timestamped signatures. Provider defaults apply "
            "when empty (HubSpot 300s, Calendly 180s, Box 600s)."
        ),
    )
    signature_uri: str | None = Field(
        default=None,
        max_length=2048,
        description=(
            "Override the full public URL used by providers that sign it "
            "(HubSpot, Twilio), for deployments behind a rewriting proxy."
        ),
    )
    # Phase 44 preset credentials.  Only the fields relevant to a given
    # provider are used; every verifier fails closed when its required field
    # is missing.
    username: str | None = Field(
        default=None,
        max_length=256,
        description="HTTP Basic username for Basic-auth webhook presets.",
    )
    password: str | None = Field(
        default=None,
        max_length=512,
        description="HTTP Basic password for Basic-auth webhook presets.",
    )
    auth_token: str | None = Field(
        default=None,
        max_length=512,
        description="Bearer token for webhook presets that authenticate with one.",
    )
    passcode: str | None = Field(
        default=None,
        max_length=256,
        description="Passcode echoed in the delivery body (Figma).",
    )
    signature_header: str | None = Field(
        default=None,
        max_length=128,
        description="Custom signed header name (ActiveCampaign).",
    )
    topic_arn: str | None = Field(
        default=None,
        max_length=2048,
        description="Exact AWS SNS TopicArn accepted by this trigger.",
    )
    webhook_id: str | None = Field(
        default=None,
        max_length=256,
        description="Provider-assigned webhook id (PayPal).",
    )
    certificate_pem: str | None = Field(
        default=None,
        max_length=65_536,
        description="Optional offline signing certificate PEM.",
    )
    signing_certificate_pem: str | None = Field(
        default=None,
        max_length=65_536,
        description="Optional offline AWS SNS signing certificate PEM.",
    )
    paypal_certificate_pem: str | None = Field(
        default=None,
        max_length=65_536,
        description="Optional offline PayPal signing certificate PEM.",
    )
    public_key_pem: str | None = Field(
        default=None,
        max_length=65_536,
        description="Optional provider public key PEM (Wise).",
    )
    environment: str | None = Field(
        default=None,
        max_length=32,
        description="Wise environment selector: production or sandbox.",
    )
    # Phase 45 shared-secret/token preset credentials.  Only the fields
    # relevant to a given provider are used; every verifier fails closed when
    # its required field is missing.
    secret_header: str | None = Field(
        default=None,
        max_length=128,
        description=(
            "Custom header name carrying the shared secret (Invoice Ninja)."
        ),
    )
    secret_param: str | None = Field(
        default=None,
        max_length=128,
        description=(
            "Query parameter name carrying the shared token (GetResponse); "
            "defaults to 'secret'."
        ),
    )
    secret_key: str | None = Field(
        default=None,
        max_length=128,
        description=(
            "Top-level body field carrying the shared secret (Copper); "
            "defaults to 'secret'."
        ),
    )
    callback_url: str | None = Field(
        default=None,
        max_length=2048,
        description=(
            "Exact callback URL registered with Trello for signature "
            "verification; defaults to the received request URL."
        ),
    )
    client_id: str | None = Field(
        default=None,
        max_length=256,
        description="SurveyMonkey client ID (first half of the HMAC key).",
    )
    api_secret: str | None = Field(
        default=None,
        max_length=512,
        description="SurveyMonkey API secret (second half of the HMAC key).",
    )
    # Phase 47 handshake trigger credentials.  Only the fields relevant to a
    # given provider are used; the handshake verifiers fail closed when a
    # required value is missing.
    subscription_id: str | None = Field(
        default=None,
        max_length=128,
        description=(
            "Strava subscription id returned when the webhook was created; "
            "event deliveries must match it."
        ),
    )
    addon_key: str | None = Field(
        default=None,
        max_length=256,
        description=(
            "Clockify add-on manifest key; must equal the RS256 JWT 'sub' claim."
        ),
    )
    workspace_id: str | None = Field(
        default=None,
        max_length=256,
        description=(
            "Optional Clockify workspace id; when set the JWT workspaceId "
            "claim must match."
        ),
    )
    addon_id: str | None = Field(
        default=None,
        max_length=256,
        description=(
            "Optional Clockify add-on installation id; when set the JWT "
            "addonId claim must match."
        ),
    )
    # Phase 48 W31 secret-URL credentials.  The verifier fails closed unless a
    # high-entropy path secret is configured; the legacy ``secret`` field is
    # also accepted as an alias.
    path_secret: str | None = Field(
        default=None,
        max_length=255,
        description=(
            "Required high-entropy URL-safe path token (>= 24 characters) for "
            "secret-URL triggers. It must appear as an exact webhook path "
            "segment, optionally as '<path_prefix>-<path_secret>'."
        ),
    )
    path_prefix: str | None = Field(
        default=None,
        max_length=64,
        description=(
            "Optional non-secret path namespace for secret-URL triggers "
            "(for example 'affinity'); accepts '<prefix>-<path_secret>', "
            "'<prefix>_<path_secret>' or '<prefix>.<path_secret>'."
        ),
    )


NATIVE_PROVIDER_TRIGGER_CLASSES: dict[
    str, type[WebhookTriggerNode] | type[ManualTriggerNode]
] = {}

_ALL_NATIVE_PROVIDER_SPECS = {
    **IMPLEMENTED_PROVIDERS,
    **preset_native_provider_specs(),
    **handshake_native_provider_specs(),
}

for _spec in _ALL_NATIVE_PROVIDER_SPECS.values():
    _node_class = create_native_trigger_node_class(
        _spec,
        base_class=WebhookTriggerNode,
        parameters_schema=NativeProviderTriggerParams,
        module_name=__name__,
    )
    register(_node_class)
    globals()[_node_class.__name__] = _node_class
    NATIVE_PROVIDER_TRIGGER_CLASSES[_spec.node_type] = _node_class


# The HubSpot trigger supports optional automatic subscription registration
# through a dedicated developer-app credential (webhooks v3 management API).
_hubspot_trigger_cls = NATIVE_PROVIDER_TRIGGER_CLASSES.get("hubspot_trigger")
if _hubspot_trigger_cls is not None:
    _hubspot_trigger_cls.credential_types = ["hubspot_developer"]


class MailchimpTriggerParams(WebhookTriggerParams):
    """Focused configuration for the Mailchimp signed-webhook trigger."""

    secret: str = Field(
        min_length=1,
        max_length=512,
        description=(
            "Mailchimp webhook signing secret used to verify "
            "X-Mailchimp-Signature (t=...,v1=...)."
        ),
    )
    timestamp_tolerance_seconds: int = Field(
        default=300,
        ge=0,
        le=86_400,
        description="Maximum accepted age of the signed webhook timestamp.",
    )


# Present only the fields the Mailchimp verifier actually consumes instead of
# the full generic native-provider parameter set.
_mailchimp_trigger_cls = NATIVE_PROVIDER_TRIGGER_CLASSES.get("mailchimp_trigger")
if _mailchimp_trigger_cls is not None:
    _mailchimp_trigger_cls.parameters_schema = MailchimpTriggerParams


# The lifecycle audit binds simulate_trigger to the saved WorkflowTest and
# manual-run runtimes, not to an inbound HTTP endpoint.  Register it with the
# same ManualTriggerNode shape so the editor can save it and the engine can
# execute it, while sync_webhooks intentionally has no webhook/polling branch
# for the type.
_SIMULATE_TRIGGER_SPEC = get_lifecycle_trigger("simulate_trigger")
if _SIMULATE_TRIGGER_SPEC is None:  # pragma: no cover - metadata invariant
    raise RuntimeError("simulate_trigger lifecycle metadata is missing.")


@register
class SimulateTriggerNode(ManualTriggerNode):
    node_type = _SIMULATE_TRIGGER_SPEC.node_type
    display_name = _SIMULATE_TRIGGER_SPEC.display_name
    description = _SIMULATE_TRIGGER_SPEC.description
    category = _SIMULATE_TRIGGER_SPEC.category
    icon = _SIMULATE_TRIGGER_SPEC.icon
    parameters_schema = ManualTriggerParams


NATIVE_PROVIDER_TRIGGER_CLASSES[SimulateTriggerNode.node_type] = SimulateTriggerNode


__all__ = [  # pyright: ignore[reportUnsupportedDunderAll]
    "NATIVE_PROVIDER_TRIGGER_CLASSES",
    "NativeProviderTriggerParams",
    "SimulateTriggerNode",
    *[cls.__name__ for cls in NATIVE_PROVIDER_TRIGGER_CLASSES.values()],
]
