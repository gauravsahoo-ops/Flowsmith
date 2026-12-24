"""Native trigger aliases for catalog-only trigger entries (Phase 39, W17).

The reference inventory contains 94 catalog trigger keys.  A trigger alias may
only be upgraded to a native definition when Flowsmith already operates the
exact runtime that gives it meaning:

* ``cron``, ``interval`` and ``schedule_trigger`` resolve to the native
  ``schedule`` trigger node and the cron scheduler in :mod:`app.scheduler`;
* ``e2e_test_polling_trigger`` resolves to the generic ``http_poll_trigger``
  node and the polling daemon in :mod:`app.services.polling_triggers`.

The audited partition now covers 95 keys: 89 externally native runtimes, these
four aliases, no remaining catalog-only key, and the two retired trigger
keys (``flow_trigger``, ``workflow_trigger``) declared in
:data:`app.connectors.naming.DEPRECATED_CONNECTOR_KEYS`.  The additions after
the original reference inventory (such as ``salesforce_poll_trigger``) are
real runtime triggers audited here with the rest.  The retired keys stay
hidden from discovery and are intentionally outside the active native/
unsupported partition.

A generic webhook is deliberately not relabelled as a vendor trigger: doing so
without the vendor's signature/token verification, webhook registration, or
polling cursor would fabricate capabilities Flowsmith does not have.  The
vendored provider trigger nodes (``github_trigger``, ``stripe_trigger``, etc.)
are already real native nodes and are therefore classified as node shadows,
not as catalog-only trigger aliases.
"""

from __future__ import annotations

from typing import Any

from app.connectors import (
    ConnectorDefinitionV1,
    ConnectorErrorCode,
    ConnectorLifecycle,
    ConnectorSDK,
    ConnectorTriggerV1,
    make_connector_error,
)
from app.connectors.naming import DEPRECATED_CONNECTOR_KEYS, is_hidden_in_catalog

#: Bumped past the catalog-only parity definitions (1.0.0) and the
#: schedule start-date release (1.0.1) so an integrating registry can
#: upgrade them without a downgrade conflict.
NATIVE_TRIGGER_ALIAS_VERSION = "1.0.2"

#: The four aliases in the 95-key catalog-only trigger set that have a real
#: runtime in this codebase.
NATIVE_TRIGGER_ALIAS_KEYS: frozenset[str] = frozenset({
    "cron",
    "e2e_test_polling_trigger",
    "interval",
    "schedule_trigger",
})

#: Provider triggers implemented by a native runtime outside this module:
#: the signed-webhook runtime (app/triggers/native_providers.py) and the
#: polling daemon's provider pollers (app/triggers/native_pollers.py). They
#: are native trigger nodes, not aliases built by this module, but they
#: belong to the same audited catalog partition.
EXTERNALLY_NATIVE_TRIGGER_KEYS: frozenset[str] = frozenset({
    "airtable_trigger",
    "box_trigger",
    "calendly_trigger",
    "email_read_imap",
    "facebook_lead_ads_trigger",
    "facebook_trigger",
    "gmail_trigger",
    "google_calendar_trigger",
    "hubspot_trigger",
    "microsoft_outlook_trigger",
    "rss_feed_read_trigger",
    "telegram_trigger",
    "twilio_trigger",
    "whats_app_trigger",
    # Phase 43 W21: native broker/database stream triggers (real adapters in
    # app/triggers/native_streams.py and the runtime daemon in
    # app/services/stream_triggers.py).
    "amqp_trigger",
    "kafka_trigger",
    "mqtt_trigger",
    "postgres_trigger",
    "rabbit_m_q_trigger",
    "redis_trigger",
    # Phase 44 W22: the remaining vendor webhook presets are backed by the
    # real preset verifier/receiver runtime in
    # app/triggers/native_webhook_presets.py and app/api/webhooks.py.
    "active_campaign_trigger",
    "acuity_scheduling_trigger",
    "asana_trigger",
    "aws_sns_trigger",
    "bitbucket_trigger",
    "brevo_trigger",
    "cal_trigger",
    "chargebee_trigger",
    "cisco_webex_trigger",
    "click_up_trigger",
    "customer_io_trigger",
    "databricks_trigger",
    "figma_trigger",
    "gumroad_trigger",
    "help_scout_trigger",
    "jira_trigger",
    "lemlist_trigger",
    "linear_trigger",
    "mailchimp_trigger",
    "mailer_lite_trigger",
    "netlify_trigger",
    "notion_trigger",
    "onfleet_trigger",
    "pay_pal_trigger",
    "pipedrive_trigger",
    "postmark_trigger",
    "sea_table_trigger",
    "toggl_trigger",
    "venafi_tls_protect_cloud_trigger",
    "webflow_trigger",
    "wise_trigger",
    "woo_commerce_trigger",
    "workable_trigger",
    "zendesk_trigger",
    # Phase 45 W26: shared-secret/token webhook presets backed by the real
    # verifier/receiver runtime in app/triggers/native_secret_triggers.py and
    # app/api/webhooks.py (query token, body secret, HTTP Basic, custom header,
    # and HMAC schemes).
    "autopilot_trigger",
    "convert_kit_trigger",
    "copper_trigger",
    "form_io_trigger",
    "formstack_trigger",
    "get_response_trigger",
    "invoice_ninja_trigger",
    "ko_bo_toolbox_trigger",
    "mailjet_trigger",
    "mautic_trigger",
    "survey_monkey_trigger",
    "taiga_trigger",
    "trello_trigger",
    "wufoo_trigger",
    # Phase 46 W27: the extra provider polling triggers are backed by real
    # pollers/cursors in app/triggers/native_pollers_extra.py and the shared
    # polling daemon in app/services/polling_triggers.py.
    "google_drive_trigger",
    "google_sheets_trigger",
    "microsoft_one_drive_trigger",
    "microsoft_share_point_trigger",
    "local_file_trigger",
    "sse_trigger",
    # Phase 47 W28: Keap/Strava/Clockify handshake presets are backed by the
    # real verifier/receiver in app/triggers/native_handshake_triggers.py and
    # app/api/webhooks.py.  simulate_trigger is backed by the saved
    # WorkflowTest/manual-run runtime rather than an inbound webhook.
    "keap_trigger",
    "strava_trigger",
    "clockify_trigger",
    "simulate_trigger",
    # Phase 48 W31: secret-URL presets are backed by the real path/query/
    # header bearer-secret verifier and receiver in
    # app/triggers/native_secret_url_triggers.py and app/api/webhooks.py.
    "affinity_trigger",
    "emelia_trigger",
    "eventbrite_trigger",
    "jot_form_trigger",
    "lone_scale_trigger",
    "pushcut_trigger",
    "the_hive_project_trigger",
    "the_hive_trigger",
    # Phase 50 W33: Google Business Profile reviews are polled by the native
    # updateTime-watermark poller in
    # app/triggers/native_business_profile_poller.py through the shared
    # polling daemon.
    "google_business_profile_trigger",
    # Phase 51 W34: the multi-channel Teams message-delta poller in
    # app/triggers/native_teams_poller.py keeps one cursor per channel or chat
    # and runs through the shared polling daemon.
    "microsoft_teams_trigger",
    # Parity wave: Salesforce record polling in
    # app/triggers/native_pollers_extra.py uses CreatedDate/LastModifiedDate
    # watermarks through the shared polling daemon.
    "salesforce_poll_trigger",
})

_GENERIC_WEBHOOK_DETAIL = (
    "there is no inbound webhook receiver with signature or shared-token "
    "verification and no webhook-registration adapter for this provider"
)

# Vendors whose catalog entry describes an inbound webhook but for which only
# an action/request-response connector exists.
_GENERIC_WEBHOOK_VENDORS: dict[str, str] = {
    "active_campaign_trigger": "ActiveCampaign",
    "acuity_scheduling_trigger": "Acuity Scheduling",
    "autopilot_trigger": "Autopilot",
    "bitbucket_trigger": "Bitbucket",
    "brevo_trigger": "Brevo",
    "cal_trigger": "Cal.com",
    "chargebee_trigger": "Chargebee",
    "cisco_webex_trigger": "Webex by Cisco",
    "click_up_trigger": "ClickUp",
    "convert_kit_trigger": "ConvertKit",
    "copper_trigger": "Copper",
    "customer_io_trigger": "Customer.io",
    "figma_trigger": "Figma",
    "form_io_trigger": "Form.io",
    "formstack_trigger": "Formstack",
    "get_response_trigger": "GetResponse",
    "gumroad_trigger": "Gumroad",
    "help_scout_trigger": "Help Scout",
    "invoice_ninja_trigger": "Invoice Ninja",
    "ko_bo_toolbox_trigger": "KoBoToolbox",
    "lemlist_trigger": "Lemlist",
    "linear_trigger": "Linear",
    "mailchimp_trigger": "Mailchimp",
    "mailer_lite_trigger": "MailerLite",
    "mailjet_trigger": "Mailjet",
    "mautic_trigger": "Mautic",
    "notion_trigger": "Notion",
    "onfleet_trigger": "Onfleet",
    "pipedrive_trigger": "Pipedrive",
    "postmark_trigger": "Postmark",
    "sea_table_trigger": "SeaTable",
    "survey_monkey_trigger": "SurveyMonkey",
    "taiga_trigger": "Taiga",
    "toggl_trigger": "Toggl",
    "trello_trigger": "Trello",
    "woo_commerce_trigger": "WooCommerce",
    "workable_trigger": "Workable",
    "wufoo_trigger": "Wufoo",
    "zendesk_trigger": "Zendesk",
}

# Reasons that depend on a provider protocol, transport, or core-node contract.
_UNSUPPORTED_DETAILS: dict[str, tuple[str, str]] = {
    key: (label, _GENERIC_WEBHOOK_DETAIL)
    for key, label in _GENERIC_WEBHOOK_VENDORS.items()
}

_UNSUPPORTED_DETAILS.update({
    "airtable_trigger": (
        "Airtable",
        "there is no Airtable webhook receiver with MAC secret verification or "
        "webhook create/delete lifecycle; the native Airtable connector is "
        "action-only",
    ),
    "amqp_trigger": (
        "AMQP",
        "there is no AMQP consumer/subscription loop or delivery-acknowledgement "
        "path; the native RabbitMQ connector executes request/response operations "
        "only",
    ),
    "asana_trigger": (
        "Asana",
        "the Asana X-Hook-Secret handshake, event filtering, and webhook "
        "registration lifecycle are not implemented; the native Asana connector "
        "is action-only",
    ),
    "aws_sns_trigger": (
        "AWS SNS",
        "there is no SNS subscription-confirmation handler and no SNS "
        "message-signature verification; the native AWS connector is action-only",
    ),
    "box_trigger": (
        "Box",
        "the declarative trigger in the Box action connector is metadata only: "
        "there is no Box webhook receiver, Box V2 signature verifier, or "
        "webhook-registration runtime",
    ),
    "calendly_trigger": (
        "Calendly",
        "there is no Calendly webhook receiver with signing-key verification or "
        "webhook-registration adapter",
    ),
    "databricks_trigger": (
        "Databricks",
        "there is no Databricks job/event webhook receiver, signature "
        "verification, or run-cursor polling implementation",
    ),
    "email_read_imap": (
        "Email Trigger (IMAP)",
        "email_read is an action node explicitly paired with Schedule and keeps "
        "no mailbox cursor; no IMAP IDLE or stateful IMAP poller is implemented",
    ),
    "facebook_lead_ads_trigger": (
        "Facebook Lead Ads",
        "the Meta webhook verification challenge, X-Hub-Signature-256 "
        "verification, and lead-form subscription registration are not "
        "implemented",
    ),
    "facebook_trigger": (
        "Facebook",
        "the Meta webhook verification challenge, X-Hub-Signature-256 "
        "verification, and page subscription registration are not implemented",
    ),
    "gmail_trigger": (
        "Gmail",
        "there is no Gmail users.watch channel renewal, history-id cursor, or "
        "Pub/Sub push verification",
    ),
    "google_calendar_trigger": (
        "Google Calendar",
        "there is no Calendar push-channel registration/renewal or sync-token "
        "cursor",
    ),
    "hubspot_trigger": (
        "HubSpot",
        "there is no HubSpot webhook receiver with X-HubSpot-Signature "
        "verification or subscription registration",
    ),
    "jira_trigger": (
        "Jira",
        "there is no Jira webhook receiver, signature verification, or "
        "registration adapter",
    ),
    "kafka_trigger": (
        "Kafka",
        "there is no Kafka consumer-group subscription loop or offset "
        "checkpointing; the native connector performs request/response "
        "operations only",
    ),
    "mqtt_trigger": (
        "MQTT",
        "there is no MQTT broker connection with topic subscription and message "
        "dispatch",
    ),
    "netlify_trigger": (
        "Netlify",
        "there is no Netlify webhook receiver with JWS signature verification or "
        "webhook-registration adapter",
    ),
    "pay_pal_trigger": (
        "PayPal",
        "there is no PayPal webhook receiver with transmission-signature "
        "verification or webhook-registration adapter",
    ),
    "postgres_trigger": (
        "PostgreSQL",
        "there is no LISTEN/NOTIFY listener and no change-table cursor or "
        "poller; the native PostgreSQL connector is query-only",
    ),
    "rabbit_m_q_trigger": (
        "RabbitMQ",
        "there is no RabbitMQ queue consumer or delivery-ack loop; the native "
        "connector executes request/response operations only",
    ),
    "redis_trigger": (
        "Redis",
        "there is no Redis pub/sub or keyspace-notification listener",
    ),
    "rss_feed_read_trigger": (
        "RSS Feed",
        "rss_feed is an action node paired with Schedule and does not poll or "
        "dedupe entries; generic http_poll_trigger extracts JSON, not RSS/Atom "
        "XML",
    ),
    "telegram_trigger": (
        "Telegram",
        "there is no Telegram setWebhook registration or "
        "X-Telegram-Bot-Api-Secret-Token receiver",
    ),
    "twilio_trigger": (
        "Twilio",
        "there is no Twilio webhook receiver with X-Twilio-Signature "
        "verification",
    ),
    "venafi_tls_protect_cloud_trigger": (
        "Venafi TLS Protect Cloud",
        "there is no Venafi webhook receiver, signature verifier, or "
        "registration adapter",
    ),
    "webflow_trigger": (
        "Webflow",
        "there is no Webflow webhook receiver with HMAC verification or "
        "registration adapter",
    ),
    "whats_app_trigger": (
        "WhatsApp",
        "the Meta webhook verification challenge, X-Hub-Signature-256 "
        "verification, and WhatsApp subscription registration are not "
        "implemented",
    ),
    "wise_trigger": (
        "Wise",
        "there is no Wise webhook receiver with signature verification or "
        "registration adapter",
    ),
})


def _unsupported_reason(key: str, label: str, detail: str) -> str:
    return (
        f"{key} ({label}): no native trigger runtime is implemented; {detail}. "
        "The catalog-only connector remains an explicit-endpoint adapter."
    )


#: Trigger keys retired with the upstream integration.  They remain registered
#: as compatibility connectors and live in the connector-status deprecated
#: bucket, but they are not part of the audited native/unsupported partition
#: and are hidden from discovery.
DEPRECATED_TRIGGER_ALIAS_KEYS: frozenset[str] = frozenset({
    "flow_trigger",
    "workflow_trigger",
})

if not DEPRECATED_TRIGGER_ALIAS_KEYS <= set(DEPRECATED_CONNECTOR_KEYS):
    raise RuntimeError(
        "Deprecated trigger keys must be declared in "
        "app.connectors.naming.DEPRECATED_CONNECTOR_KEYS."
    )


UNSUPPORTED_TRIGGER_ALIAS_KEYS: dict[str, str] = {
    key: _unsupported_reason(key, label, detail)
    for key, (label, detail) in sorted(_UNSUPPORTED_DETAILS.items())
    if key not in EXTERNALLY_NATIVE_TRIGGER_KEYS
    and key not in DEPRECATED_TRIGGER_ALIAS_KEYS
}

_ALL_TRIGGER_ALIAS_KEYS = (
    NATIVE_TRIGGER_ALIAS_KEYS
    | EXTERNALLY_NATIVE_TRIGGER_KEYS
    | set(UNSUPPORTED_TRIGGER_ALIAS_KEYS)
)


def _assert_audited_partition() -> None:
    """Fail loudly if the audited trigger partition ever drifts.

    Parity partition: 89 externally native keys, 4 native aliases and 0
    unsupported catalog-only keys, plus the two retired trigger keys
    (flow_trigger/workflow_trigger) in the connector-status deprecated bucket:
    95 trigger keys total.
    """
    if len(_ALL_TRIGGER_ALIAS_KEYS) != 93:
        raise RuntimeError(
            "Catalog trigger alias audit drifted: expected 93 active keys, got "
            f"{len(_ALL_TRIGGER_ALIAS_KEYS)}."
        )
    if len(_ALL_TRIGGER_ALIAS_KEYS | DEPRECATED_TRIGGER_ALIAS_KEYS) != 95:
        raise RuntimeError(
            "Catalog trigger alias audit drifted: expected 95 keys including "
            "deprecated, got "
            f"{len(_ALL_TRIGGER_ALIAS_KEYS | DEPRECATED_TRIGGER_ALIAS_KEYS)}."
        )
    expected = (
        ("external native", len(EXTERNALLY_NATIVE_TRIGGER_KEYS), 89),
        ("native aliases", len(NATIVE_TRIGGER_ALIAS_KEYS), 4),
        ("unsupported", len(UNSUPPORTED_TRIGGER_ALIAS_KEYS), 0),
    )
    for label, actual, wanted in expected:
        if actual != wanted:
            raise RuntimeError(
                f"Catalog trigger alias audit drifted: expected {wanted} "
                f"{label} keys, got {actual}."
            )
    overlap = NATIVE_TRIGGER_ALIAS_KEYS & set(UNSUPPORTED_TRIGGER_ALIAS_KEYS)
    if overlap:
        raise RuntimeError(
            f"Trigger alias keys cannot be both native and unsupported: {sorted(overlap)}"
        )
    external_overlap = EXTERNALLY_NATIVE_TRIGGER_KEYS & (
        NATIVE_TRIGGER_ALIAS_KEYS | set(UNSUPPORTED_TRIGGER_ALIAS_KEYS)
    )
    if external_overlap:
        raise RuntimeError(
            "Externally native trigger keys cannot be double-classified: "
            f"{sorted(external_overlap)}"
        )
    deprecated_overlap = DEPRECATED_TRIGGER_ALIAS_KEYS & (
        NATIVE_TRIGGER_ALIAS_KEYS
        | EXTERNALLY_NATIVE_TRIGGER_KEYS
        | set(UNSUPPORTED_TRIGGER_ALIAS_KEYS)
    )
    if deprecated_overlap:
        raise RuntimeError(
            "Deprecated trigger keys cannot be native or unsupported: "
            f"{sorted(deprecated_overlap)}"
        )


_assert_audited_partition()


_NATIVE_TRIGGER_SPECS: dict[str, dict[str, Any]] = {
    "cron": {
        "display_name": "Cron",
        "description": (
            "Native cron alias backed by the Flowsmith schedule trigger node and "
            "the cron scheduler."
        ),
        "category": "schedule",
        "icon": "schedule",
        "runtime_node_type": "schedule",
        "trigger_key": "cron",
        "trigger_type": "scheduled",
        "runtime_registration": "scheduled_runtime",
        "runtime_note": (
            "Fires through app.scheduler from the schedule_triggers table; no "
            "provider webhook or polling registration is involved."
        ),
        "provider_metadata": {
            "runtime": "schedule_node",
            "scheduler": "app.scheduler",
            "table": "schedule_triggers",
        },
    },
    "interval": {
        "display_name": "Interval",
        "description": (
            "Native interval alias backed by the Flowsmith schedule trigger node "
            "and the cron scheduler."
        ),
        "category": "schedule",
        "icon": "schedule",
        "runtime_node_type": "schedule",
        "trigger_key": "interval",
        "trigger_type": "scheduled",
        "runtime_registration": "scheduled_runtime",
        "runtime_note": (
            "Intervals are normalized to Trigger Rules and fired by "
            "app.scheduler; seconds-based rules use direct interval math."
        ),
        "provider_metadata": {
            "runtime": "schedule_node",
            "scheduler": "app.scheduler",
            "table": "schedule_triggers",
        },
    },
    "schedule_trigger": {
        "display_name": "Schedule Trigger",
        "description": (
            "Native schedule alias backed by the Flowsmith schedule trigger node "
            "and the cron scheduler."
        ),
        "category": "schedule",
        "icon": "schedule",
        "runtime_node_type": "schedule",
        "trigger_key": "cron",
        "trigger_type": "scheduled",
        "runtime_registration": "scheduled_runtime",
        "runtime_note": (
            "Fires through app.scheduler from the schedule_triggers table; no "
            "provider webhook or polling registration is involved."
        ),
        "provider_metadata": {
            "runtime": "schedule_node",
            "scheduler": "app.scheduler",
            "table": "schedule_triggers",
        },
    },
    "e2e_test_polling_trigger": {
        "display_name": "E2E Test Polling Trigger",
        "description": (
            "Internal polling fixture alias backed by the native HTTP polling "
            "trigger node and the polling daemon."
        ),
        "category": "api",
        "icon": "webhook",
        "runtime_node_type": "http_poll_trigger",
        "trigger_key": "poll",
        "trigger_type": "polling",
        "runtime_registration": "polling_runtime",
        "runtime_note": (
            "Polls through app.services.polling_triggers from the "
            "polling_triggers table; generic JSON polling only."
        ),
        "provider_metadata": {
            "runtime": "http_poll_trigger_node",
            "daemon": "app.services.polling_triggers",
            "table": "polling_triggers",
            "internal_fixture": True,
        },
        "internal_fixture": True,
    },
}


def _trigger_configuration_schema(runtime_node_type: str) -> dict[str, Any]:
    """Return the real runtime node's parameter schema.

    Using the node's pydantic schema keeps the alias from advertising fields
    the runtime does not accept (and guarantees no ``endpoint_url`` field).
    """
    if runtime_node_type == "schedule":
        from app.nodes.schedule import ScheduleTriggerParams

        return ScheduleTriggerParams.model_json_schema()

    if runtime_node_type == "http_poll_trigger":
        from app.nodes.http_poll_trigger import HttpPollTriggerParams

        return HttpPollTriggerParams.model_json_schema()

    raise RuntimeError(f"No native trigger configuration schema for {runtime_node_type!r}.")


class NativeTriggerAliasConnector(ConnectorSDK):
    """Trigger-only connector wrapper for a native trigger runtime.

    The alias deliberately declares no operations.  ``op_execute`` fails with
    ``CONNECTOR_INVALID_OPERATION`` instead of pretending that a trigger can be
    executed as an outbound vendor action.
    """

    implementation_kind = "native_trigger"
    requires_endpoint = False

    def __init__(
        self,
        connector_id: str,
        display_name: str,
        description: str,
        *,
        category: str,
        runtime_node_type: str,
        version: str = NATIVE_TRIGGER_ALIAS_VERSION,
    ) -> None:
        super().__init__(
            connector_id=connector_id,
            display_name=display_name,
            description=description,
        )
        self.version = version
        self.category = category
        self._runtime_node_type = runtime_node_type

    @property
    def node_types(self) -> list[str]:
        return [self._runtime_node_type]

    async def connect(self, config: dict[str, Any]) -> bool:
        """Validate the alias configuration against the real runtime schema."""
        from app.nodes.registry import NODE_REGISTRY

        node_cls = NODE_REGISTRY.get(self._runtime_node_type)
        if node_cls is None:
            raise make_connector_error(
                ConnectorErrorCode.NOT_CONFIGURED,
                (
                    f"{self.display_name} runtime node "
                    f"'{self._runtime_node_type}' is not registered."
                ),
                retryable=False,
            )
        try:
            node_cls.parameters_schema.model_validate(config or {})
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.VALIDATION_FAILED,
                f"Invalid {self.display_name} trigger configuration: {exc}",
                retryable=False,
            ) from exc

        # Do not persist trigger secrets here; the runtime node owns them.
        self._metadata["runtime_node_type"] = self._runtime_node_type
        self.status = "connected"
        return True

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raise make_connector_error(
            ConnectorErrorCode.INVALID_OPERATION,
            (
                f"{self.display_name} is a native trigger alias and exposes no "
                f"operations. Use the '{self._runtime_node_type}' trigger node."
            ),
            retryable=False,
        )


def _build_definition(
    key: str,
    connector: NativeTriggerAliasConnector,
) -> ConnectorDefinitionV1:
    spec = _NATIVE_TRIGGER_SPECS[key]
    runtime_node_type = str(spec["runtime_node_type"])
    configuration_schema = _trigger_configuration_schema(runtime_node_type)
    provider_metadata = {
        "provider": "flowsmith",
        "runtime_node_type": runtime_node_type,
        "runtime_registration": spec["runtime_registration"],
        "runtime_note": spec["runtime_note"],
        **spec["provider_metadata"],
    }
    trigger = ConnectorTriggerV1(
        connector_key=key,
        connector_version=NATIVE_TRIGGER_ALIAS_VERSION,
        trigger_key=str(spec["trigger_key"]),
        trigger_version="1.0.0",
        trigger_type=str(spec["trigger_type"]),
        configuration_schema=configuration_schema,
        credential_require=None,
        node_types=[runtime_node_type],
    )
    return ConnectorDefinitionV1(
        connector_key=key,
        display_name=str(spec["display_name"]),
        description=str(spec["description"]),
        category=str(spec["category"]),
        connector_version=NATIVE_TRIGGER_ALIAS_VERSION,
        lifecycle_status=ConnectorLifecycle.STABLE.value,
        operations={},
        triggers={trigger.trigger_key: trigger},
        credential_types={},
        metadata={
            "implementation": "native_trigger",
            "native_trigger_alias": True,
            "trigger_only": True,
            "requires_endpoint": False,
            "runtime_node_type": runtime_node_type,
            "native_alias_of": runtime_node_type,
            "catalog_hidden": is_hidden_in_catalog(key),
            "provider": "flowsmith",
            "provider_metadata": provider_metadata,
            "signature_verification": False,
            "token_verification": False,
            "signature_defaults": {},
            "webhook_registration": "not_applicable",
            "webhook_registration_supported": False,
            "source_inventory_key": key,
            "upgraded_from": "catalog_only",
            "upgraded_from_version": "1.0.0",
            **({"internal_fixture": True} if spec.get("internal_fixture") else {}),
        },
        icon=str(spec["icon"]),
    )


def build_native_trigger_aliases() -> list[tuple[ConnectorSDK, ConnectorDefinitionV1]]:
    """Build the four native trigger alias connector/definition pairs.

    The definitions are version ``1.0.2`` and can upgrade the catalog-only
    parity definitions (``1.0.0``) in a registry.  Callers should register
    these *after* the parity connectors so the upgrade is accepted.
    """
    pairs: list[tuple[ConnectorSDK, ConnectorDefinitionV1]] = []
    for key in sorted(NATIVE_TRIGGER_ALIAS_KEYS):
        spec = _NATIVE_TRIGGER_SPECS[key]
        connector = NativeTriggerAliasConnector(
            connector_id=key,
            display_name=str(spec["display_name"]),
            description=str(spec["description"]),
            category=str(spec["category"]),
            runtime_node_type=str(spec["runtime_node_type"]),
        )
        pairs.append((connector, _build_definition(key, connector)))
    return pairs


__all__ = [
    "NATIVE_TRIGGER_ALIAS_KEYS",
    "EXTERNALLY_NATIVE_TRIGGER_KEYS",
    "DEPRECATED_TRIGGER_ALIAS_KEYS",
    "UNSUPPORTED_TRIGGER_ALIAS_KEYS",
    "NativeTriggerAliasConnector",
    "build_native_trigger_aliases",
]
