"""Mailchimp connector definition."""

from __future__ import annotations

from app.connectors import (
    ConnectorDefinitionV1,
    ConnectorLifecycle,
    ConnectorOperationV1,
    ConnectorTriggerV1,
    CredentialTypeV1,
)

MAILCHIMP_CONNECTOR_KEY = "mailchimp"
MAILCHIMP_CONNECTOR_VERSION = "1.1.0"
MAILCHIMP_OPERATION_VERSION = "1.0.0"


def _operation(
    key: str, display_name: str, description: str,
    input_properties: dict, required: list[str], *,
    retryable: bool = True, idempotency: str = "idempotent",
) -> ConnectorOperationV1:
    return ConnectorOperationV1(
        connector_key=MAILCHIMP_CONNECTOR_KEY,
        connector_version=MAILCHIMP_CONNECTOR_VERSION,
        operation_key=key,
        operation_version=MAILCHIMP_OPERATION_VERSION,
        display_name=display_name,
        description=description,
        input_schema={"type": "object", "properties": input_properties, "required": required},
        output_schema={"type": "object", "properties": {}},
        credential_require="mailchimp",
        retryable=retryable,
        idempotency=idempotency,
        node_types=["mailchimp"],
    )


def build_mailchimp_definition() -> ConnectorDefinitionV1:
    return ConnectorDefinitionV1(
        connector_key=MAILCHIMP_CONNECTOR_KEY,
        display_name="Mailchimp",
        description="Manage Mailchimp audiences and contacts.",
        category="marketing",
        connector_version=MAILCHIMP_CONNECTOR_VERSION,
        lifecycle_status=ConnectorLifecycle.BETA.value,
        operations={
            "list_campaigns": _operation(
                "list_campaigns", "List Campaigns", "List Mailchimp campaigns.",
                {
                    "limit": {"type": "integer", "title": "Limit"},
                    "offset": {"type": "integer", "title": "Offset", "default": 0, "minimum": 0},
                    "campaign_status": {"type": "string", "title": "Campaign status (optional)"},
                },
                [],
            ),
            "create_campaign": _operation(
                "create_campaign", "Create Campaign",
                "Create a draft regular Mailchimp campaign for an audience.",
                {
                    "list_id": {"type": "string", "title": "Audience id"},
                    "subject_line": {"type": "string", "title": "Subject line"},
                    "title": {"type": "string", "title": "Campaign title", "description": "Internal title; defaults to the subject line."},
                    "from_name": {"type": "string", "title": "From name"},
                    "reply_to": {"type": "string", "title": "Reply-to email"},
                    "preview_text": {"type": "string", "title": "Preview text (optional)"},
                },
                ["list_id", "subject_line", "from_name", "reply_to"],
                retryable=False, idempotency="non_idempotent",
            ),
            "get_campaign": _operation(
                "get_campaign", "Get Campaign", "Fetch one Mailchimp campaign by id.",
                {"campaign_id": {"type": "string", "title": "Campaign id"}},
                ["campaign_id"],
            ),
            "delete_campaign": _operation(
                "delete_campaign", "Delete Campaign", "Delete a Mailchimp campaign by id.",
                {"campaign_id": {"type": "string", "title": "Campaign id"}},
                ["campaign_id"], retryable=False, idempotency="non_idempotent",
            ),
            "replicate_campaign": _operation(
                "replicate_campaign", "Replicate Campaign",
                "Create a copy of an existing Mailchimp campaign.",
                {"campaign_id": {"type": "string", "title": "Campaign id"}},
                ["campaign_id"], retryable=False, idempotency="non_idempotent",
            ),
            "resend_campaign": _operation(
                "resend_campaign", "Create Resend Campaign",
                "Create a resend-to-non-openers campaign from a sent Mailchimp campaign.",
                {"campaign_id": {"type": "string", "title": "Campaign id"}},
                ["campaign_id"], retryable=False, idempotency="non_idempotent",
            ),
            "send_campaign": _operation(
                "send_campaign", "Send Campaign",
                "Send a Mailchimp campaign immediately to its audience.",
                {"campaign_id": {"type": "string", "title": "Campaign id"}},
                ["campaign_id"], retryable=False, idempotency="non_idempotent",
            ),
            "list_lists": _operation(
                "list_lists", "List Audiences", "List Mailchimp audiences.",
                {"limit": {"type": "integer", "title": "Limit"}}, [],
            ),
            "get_list": _operation(
                "get_list", "Get Audience", "Fetch one audience by id.",
                {"list_id": {"type": "string", "title": "Audience id"}}, ["list_id"],
            ),
            "list_interest_categories": _operation(
                "list_interest_categories", "List Interest Categories",
                "List Mailchimp interest categories (group categories) for an audience.",
                {
                    "list_id": {"type": "string", "title": "Audience id"},
                    "limit": {"type": "integer", "title": "Limit"},
                    "offset": {"type": "integer", "title": "Offset", "default": 0, "minimum": 0},
                },
                ["list_id"],
            ),
            "list_groups": _operation(
                "list_groups", "List Groups",
                "List interest groups in a Mailchimp audience interest category.",
                {
                    "list_id": {"type": "string", "title": "Audience id"},
                    "category_id": {"type": "string", "title": "Interest category id"},
                    "limit": {"type": "integer", "title": "Limit"},
                    "offset": {"type": "integer", "title": "Offset", "default": 0, "minimum": 0},
                },
                ["list_id", "category_id"],
            ),
            "list_members": _operation(
                "list_members", "List Contacts", "List contacts in an audience.",
                {
                    "list_id": {"type": "string", "title": "Audience id"},
                    "limit": {"type": "integer", "title": "Limit", "description": "Number of contacts per page (count)."},
                    "offset": {"type": "integer", "title": "Offset", "default": 0, "minimum": 0, "description": "Zero-based index of the first contact to return."},
                    "member_status": {"type": "string", "title": "Status filter (optional)"},
                },
                ["list_id"],
            ),
            "delete_member": _operation(
                "delete_member", "Delete Contact", "Archive/delete a contact by email.",
                {
                    "list_id": {"type": "string", "title": "Audience id"},
                    "email": {"type": "string", "title": "Email address"},
                },
                ["list_id", "email"], retryable=False, idempotency="non_idempotent",
            ),
            "add_member": _operation(
                "add_member", "Add Contact", "Add a contact to an audience.",
                {
                    "list_id": {"type": "string", "title": "Audience id"},
                    "email": {"type": "string", "title": "Email address"},
                    "status": {"type": "string", "title": "Status (subscribed/pending/unsubscribed/cleaned)"},
                },
                ["list_id", "email"], retryable=False, idempotency="non_idempotent",
            ),
            "get_member": _operation(
                "get_member", "Get Contact", "Fetch one contact by email.",
                {
                    "list_id": {"type": "string", "title": "Audience id"},
                    "email": {"type": "string", "title": "Email address"},
                },
                ["list_id", "email"],
            ),
            "update_member": _operation(
                "update_member", "Update Contact", "Patch contact status and merge fields by email.",
                {
                    "list_id": {"type": "string", "title": "Audience id"},
                    "email": {"type": "string", "title": "Email address"},
                    "status": {"type": "string", "title": "Status (optional)", "description": "New status: subscribed, pending, unsubscribed, or cleaned."},
                    "merge_fields": {
                        "type": "object",
                        "title": "Merge fields",
                        "default": {},
                        "description": "Audience merge fields to update, e.g. {\"FNAME\": \"Ada\", \"LNAME\": \"Lovelace\"}.",
                    },
                },
                ["list_id", "email"],
            ),
            "add_member_tag": _operation(
                "add_member_tag", "Add Contact Tags",
                "Add one or more tags to a Mailchimp audience contact.",
                {
                    "list_id": {"type": "string", "title": "Audience id"},
                    "email": {"type": "string", "title": "Email address"},
                    "tags": {
                        "type": "array",
                        "title": "Tags",
                        "items": {"type": "string"},
                        "description": "Tag names to add (also accepts a comma-separated string).",
                    },
                    "is_syncing": {"type": "boolean", "title": "Is syncing", "default": False},
                },
                ["list_id", "email", "tags"],
            ),
            "remove_member_tag": _operation(
                "remove_member_tag", "Remove Contact Tags",
                "Remove one or more tags from a Mailchimp audience contact.",
                {
                    "list_id": {"type": "string", "title": "Audience id"},
                    "email": {"type": "string", "title": "Email address"},
                    "tags": {
                        "type": "array",
                        "title": "Tags",
                        "items": {"type": "string"},
                        "description": "Tag names to remove (also accepts a comma-separated string).",
                    },
                    "is_syncing": {"type": "boolean", "title": "Is syncing", "default": False},
                },
                ["list_id", "email", "tags"],
            ),
        },
        triggers={
            "audience_webhook": ConnectorTriggerV1(
                connector_key=MAILCHIMP_CONNECTOR_KEY,
                connector_version=MAILCHIMP_CONNECTOR_VERSION,
                trigger_key="audience_webhook",
                trigger_version="1.0.0",
                trigger_type="webhook",
                configuration_schema={
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "title": "Webhook path suffix",
                            "description": "Public path segment under /api/webhooks/ (letters, digits, '-' and '_').",
                        },
                        "secret": {
                            "type": "string",
                            "title": "Mailchimp webhook signing secret",
                            "description": "Secret configured on the Mailchimp audience webhook; verifies X-Mailchimp-Signature (t=...,v1=...).",
                        },
                        "timestamp_tolerance_seconds": {
                            "type": "integer",
                            "title": "Timestamp tolerance (seconds)",
                            "default": 300,
                            "minimum": 0,
                            "maximum": 86400,
                            "description": "Maximum accepted age of the signed webhook timestamp.",
                        },
                    },
                    "required": ["path", "secret"],
                },
                credential_require=None,
                node_types=["mailchimp_trigger"],
            )
        },
        credential_types={
            "mailchimp": CredentialTypeV1(
                type_key="mailchimp",
                display_name="Mailchimp",
                description=(
                    "Mailchimp API key (Account > Extras > API keys) or Mailchimp OAuth2 "
                    "access token (Mailchimp Marketing API OAuth app)."
                ),
                secret_fields=["api_key", "access_token"],
                validation_schema={
                    "type": "object",
                    "properties": {
                        "api_key": {"type": "string", "title": "API key (ends -usXX)"},
                        "access_token": {"type": "string", "title": "OAuth2 access token"},
                        "datacenter": {"type": "string", "title": "Datacenter override (optional)"},
                        "oauth": {"type": "boolean", "title": "OAuth2 connected", "default": False},
                    },
                },
                encryption_required=True,
            )
        },
        metadata={
            "initial_operations": [
                "list_campaigns", "create_campaign", "get_campaign", "delete_campaign",
                "replicate_campaign", "resend_campaign", "send_campaign",
                "list_lists", "get_list", "list_interest_categories", "list_groups",
                "list_members", "delete_member", "add_member", "get_member",
                "update_member", "add_member_tag", "remove_member_tag",
            ],
            "auth": "API key (Basic) or OAuth2 access token (Bearer, datacenter from credential or OAuth metadata)",
            "event_triggers": (
                "Native Mailchimp audience webhook receiver verifies X-Mailchimp-Signature "
                "(t=...,v1=... HMAC-SHA256) and emits audience/campaign events."
            ),
        },
        icon="mailchimp",
    )
