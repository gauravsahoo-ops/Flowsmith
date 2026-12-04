"""Native REST connectors for catalog conversion batch 25.

This batch adds form-encoded APIs, body-key authentication, and templated
header authentication. OAuth2/SigV4/multipart entries remain catalog-only.
"""

from __future__ import annotations

from typing import Any

from app.connectors import (
    ConnectorDefinitionV1,
    ConnectorLifecycle,
    ConnectorOperationV1,
    CredentialTypeV1,
)
from app.connectors.vendor_rest import VendorOperation, VendorRESTConnector, VendorSpec


BATCH25_CATALOG_KEYS = frozenset({
    "e_r_p_next",
    "mandrill",
    "pushover",
    "uptime_robot",
    "vonage",
    "sendy",
    "splunk",
})


VENDOR_SPECS: dict[str, VendorSpec] = {
    "e_r_p_next": VendorSpec(
        key="e_r_p_next",
        display_name="ERPNext",
        description="ERPNext contacts and sales orders.",
        category="erp",
        base_url="https://{host}/api/resource",
        auth_kind="header",
        auth_header="Authorization",
        auth_value_template="token {api_key}:{api_secret}",
        credential_fields=("api_key", "api_secret"),
        extra_required=("host",),
        operations={
            "list_contacts": VendorOperation(
                "list_contacts", "List Contacts", "GET", "/Contact",
                description="List contacts; pass filters and fields as params.",
            ),
            "list_sales_orders": VendorOperation(
                "list_sales_orders", "List Sales Orders", "GET", "/Sales Order",
            ),
        },
    ),
    "mandrill": VendorSpec(
        key="mandrill",
        display_name="Mandrill",
        description="Mandrill account info and transactional email.",
        category="communication",
        base_url="https://mandrillapp.com/api/1.0",
        auth_kind="none",
        credential_fields=("api_key",),
        extra_body={"key": "{api_key}"},
        operations={
            "user_info": VendorOperation(
                "user_info", "User Info", "POST", "/users/info.json", (),
                retryable=False, idempotency="idempotent",
            ),
            "send_message": VendorOperation(
                "send_message", "Send Message", "POST", "/messages/send.json", (),
                retryable=False, idempotency="non_idempotent",
            ),
        },
    ),
    "pushover": VendorSpec(
        key="pushover",
        display_name="Pushover",
        description="Pushover push notifications.",
        category="communication",
        base_url="https://api.pushover.net/1",
        auth_kind="none",
        credential_fields=("token", "user"),
        extra_body={"token": "{token}", "user": "{user}"},
        body_format="form",
        operations={
            "send_message": VendorOperation(
                "send_message", "Send Message", "POST", "/messages.json", (),
                retryable=False, idempotency="non_idempotent",
            ),
        },
    ),
    "uptime_robot": VendorSpec(
        key="uptime_robot",
        display_name="UptimeRobot",
        description="UptimeRobot monitors and alert contacts.",
        category="monitoring",
        base_url="https://api.uptimerobot.com/v2",
        auth_kind="none",
        credential_fields=("api_key",),
        extra_body={"api_key": "{api_key}"},
        body_format="form",
        operations={
            "get_monitors": VendorOperation(
                "get_monitors", "Get Monitors", "POST", "/getMonitors", (),
                retryable=False, idempotency="idempotent",
            ),
            "get_contacts": VendorOperation(
                "get_contacts", "Get Alert Contacts", "POST", "/getContacts", (),
                retryable=False, idempotency="idempotent",
            ),
            "new_monitor": VendorOperation(
                "new_monitor", "Create Monitor", "POST", "/newMonitor", (),
                retryable=False, idempotency="non_idempotent",
            ),
        },
    ),
    "vonage": VendorSpec(
        key="vonage",
        display_name="Vonage",
        description="Vonage SMS messaging.",
        category="communication",
        base_url="https://rest.nexmo.com",
        auth_kind="none",
        credential_fields=("api_key", "api_secret"),
        extra_body={"api_key": "{api_key}", "api_secret": "{api_secret}"},
        body_format="form",
        operations={
            "send_sms": VendorOperation(
                "send_sms", "Send SMS", "POST", "/sms/json", (),
                retryable=False, idempotency="non_idempotent",
            ),
        },
    ),
    "sendy": VendorSpec(
        key="sendy",
        display_name="Sendy",
        description="Sendy newsletter subscriptions.",
        category="marketing",
        base_url="https://{host}",
        auth_kind="none",
        credential_fields=("api_key",),
        extra_required=("host",),
        extra_body={"api_key": "{api_key}"},
        body_format="form",
        operations={
            "subscribe": VendorOperation(
                "subscribe", "Subscribe", "POST", "/subscribe", (),
                retryable=False, idempotency="non_idempotent",
            ),
            "unsubscribe": VendorOperation(
                "unsubscribe", "Unsubscribe", "POST", "/unsubscribe", (),
                retryable=False, idempotency="non_idempotent",
            ),
        },
    ),
    "splunk": VendorSpec(
        key="splunk",
        display_name="Splunk",
        description="Splunk server information and indexes.",
        category="monitoring",
        base_url="https://{host}:8089/services",
        auth_kind="bearer",
        credential_fields=("access_token",),
        extra_required=("host",),
        operations={
            "server_info": VendorOperation(
                "server_info", "Server Info", "GET", "/server/info",
            ),
            "list_indexes": VendorOperation(
                "list_indexes", "List Indexes", "GET", "/data/indexes",
            ),
        },
    ),
}


UNSUPPORTED_BATCH25_KEYS: dict[str, str] = {
    "aws_iam": "Requires AWS SigV4 request signing.",
    "aws_lambda": "Requires AWS SigV4 request signing.",
    "aws_sqs": "Requires AWS SigV4 request signing.",
    "bitwarden": "Requires Bitwarden OAuth2/client-credentials token exchange.",
    "facebook_graph_api": "Requires Meta OAuth2 authorization-code flow.",
    "google_ads": "Requires Google OAuth2 authorization-code flow and refresh.",
    "help_scout": "Requires Help Scout OAuth2 token exchange.",
    "high_level": "Requires HighLevel OAuth2 authorization-code flow.",
    "keap": "Requires Keap OAuth2 authorization-code flow.",
    "linked_in": "Requires LinkedIn OAuth2 authorization-code flow.",
    "microsoft_to_do": "Requires Microsoft Graph OAuth2 authorization-code flow.",
    "pay_pal": "Requires PayPal OAuth2 client-credentials token exchange.",
    "reddit": "Requires Reddit OAuth2 authorization-code flow.",
    "spotify": "Requires Spotify OAuth2 authorization-code flow.",
    "strava": "Requires Strava OAuth2 authorization-code flow.",
    "you_tube": "Requires Google OAuth2 plus resumable binary uploads.",
}


def _build_definition(spec: VendorSpec) -> ConnectorDefinitionV1:
    operations = {
        key: ConnectorOperationV1(
            connector_key=spec.key,
            connector_version="1.0.0",
            operation_key=key,
            operation_version="1.0.0",
            display_name=op.display_name,
            description=op.description or f"{op.display_name} for {spec.display_name}.",
            input_schema={
                "type": "object",
                "properties": {"params": {"type": "object"}, "body": {"type": "object"}},
                "required": list(dict.fromkeys((*getattr(spec, "extra_required", ()), *op.requires))),
            },
            output_schema={"type": "object"},
            credential_require=spec.key,
            retryable=op.retryable,
            idempotency=op.idempotency,
            node_types=[spec.key],
        )
        for key, op in spec.operations.items()
    }
    credential_properties: dict[str, Any] = {
        field: {"type": "string", "title": field.replace("_", " ").title()}
        for field in spec.credential_fields
    }
    return ConnectorDefinitionV1(
        connector_key=spec.key,
        display_name=spec.display_name,
        description=spec.description,
        category=spec.category,
        connector_version="1.0.0",
        lifecycle_status=ConnectorLifecycle.BETA.value,
        operations=operations,
        triggers={},
        credential_types={
            spec.key: CredentialTypeV1(
                type_key=spec.key,
                display_name=f"{spec.display_name} Credentials",
                description=f"Credentials for {spec.display_name}.",
                secret_fields=list(spec.credential_fields),
                validation_schema={"type": "object", "properties": credential_properties},
                encryption_required=True,
            )
        },
        metadata={"implementation": "native", "batch": "catalog_conversion_25"},
    )


def build_batch25_connectors() -> list[tuple[VendorRESTConnector, ConnectorDefinitionV1]]:
    return [(VendorRESTConnector(spec), _build_definition(spec)) for spec in VENDOR_SPECS.values()]
