"""Native REST connectors for catalog conversion batch 23.

This batch targets high-confidence vendors that use a fixed REST host and
static API-key/basic/header authentication. OAuth2 refresh, AWS SigV4,
multipart, and local-only transform nodes remain catalog-only on purpose.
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


BATCH23_CATALOG_KEYS = frozenset({
    "copper",
    "freshworks_crm",
    "gong",
    "grist",
    "quick_base",
    "rocketchat",
    "vero",
    "wekan",
    "discourse",
    "metabase",
    "grafana",
    "gotify",
})


VENDOR_SPECS: dict[str, VendorSpec] = {
    "copper": VendorSpec(
        key="copper",
        display_name="Copper CRM",
        description="Copper people, companies, and opportunities.",
        category="crm",
        base_url="https://api.copper.com/developer_api/v1",
        auth_kind="header",
        auth_header="X-PW-AccessToken",
        credential_fields=("api_key",),
        extra_headers={"X-PW-Application": "developer_api"},
        operations={
            "list_people": VendorOperation(
                "list_people", "List People", "GET", "/people",
                description="List people; pass page_size and page_number as params.",
            ),
            "get_person": VendorOperation(
                "get_person", "Get Person", "GET", "/people/{person_id}", ("person_id",),
            ),
            "create_person": VendorOperation(
                "create_person", "Create Person", "POST", "/people", (),
                retryable=False, idempotency="non_idempotent",
            ),
            "list_companies": VendorOperation(
                "list_companies", "List Companies", "GET", "/companies",
            ),
            "list_opportunities": VendorOperation(
                "list_opportunities", "List Opportunities", "GET", "/opportunities",
            ),
        },
    ),
    "freshworks_crm": VendorSpec(
        key="freshworks_crm",
        display_name="Freshworks CRM",
        description="Freshworks CRM contacts, accounts, and deals.",
        category="crm",
        base_url="https://{domain}.myfreshworks.com/crm/sales/api",
        auth_kind="basic",
        basic_user_field="api_key",
        default_password="X",
        credential_fields=("api_key",),
        extra_required=("domain",),
        operations={
            "list_contacts": VendorOperation(
                "list_contacts", "List Contacts", "GET", "/contacts",
                description="List contacts; pass page and per_page as params.",
            ),
            "get_contact": VendorOperation(
                "get_contact", "Get Contact", "GET", "/contacts/{contact_id}", ("contact_id",),
            ),
            "create_contact": VendorOperation(
                "create_contact", "Create Contact", "POST", "/contacts", (),
                retryable=False, idempotency="non_idempotent",
            ),
            "list_deals": VendorOperation("list_deals", "List Deals", "GET", "/deals"),
            "list_accounts": VendorOperation("list_accounts", "List Accounts", "GET", "/accounts"),
        },
    ),
    "gong": VendorSpec(
        key="gong",
        display_name="Gong",
        description="Gong calls and users.",
        category="crm",
        base_url="https://api.gong.io/v2",
        auth_kind="basic",
        basic_user_field="api_key",
        basic_password_field="api_secret",
        credential_fields=("api_key", "api_secret"),
        operations={
            "list_calls": VendorOperation(
                "list_calls", "List Calls", "POST", "/calls", (),
                description="List calls; send the Gong filter body.",
            ),
            "get_call": VendorOperation(
                "get_call", "Get Call", "GET", "/calls/{call_id}", ("call_id",),
            ),
            "list_users": VendorOperation("list_users", "List Users", "GET", "/users"),
        },
    ),
    "grist": VendorSpec(
        key="grist",
        display_name="Grist",
        description="Grist documents, tables, and records.",
        category="database",
        base_url="https://docs.getgrist.com/api",
        auth_kind="bearer",
        credential_fields=("access_token",),
        operations={
            "list_docs": VendorOperation("list_docs", "List Documents", "GET", "/docs"),
            "get_doc": VendorOperation("get_doc", "Get Document", "GET", "/docs/{doc_id}", ("doc_id",)),
            "list_tables": VendorOperation(
                "list_tables", "List Tables", "GET", "/docs/{doc_id}/tables", ("doc_id",),
            ),
            "list_records": VendorOperation(
                "list_records", "List Records", "GET",
                "/docs/{doc_id}/tables/{table_id}/records", ("doc_id", "table_id"),
            ),
        },
    ),
    "quick_base": VendorSpec(
        key="quick_base",
        display_name="Quickbase",
        description="Quickbase tables, fields, and records.",
        category="database",
        base_url="https://api.quickbase.com/v1",
        auth_kind="header",
        auth_header="Authorization",
        auth_prefix="QB-USER-TOKEN ",
        credential_fields=("api_key", "realm"),
        extra_required=("realm",),
        extra_headers={"QB-Realm-Hostname": "{realm}"},
        operations={
            "list_fields": VendorOperation(
                "list_fields", "List Fields", "GET",
                "/tables/{table_id}/fields", ("table_id",),
            ),
            "query_records": VendorOperation(
                "query_records", "Query Records", "POST",
                "/tables/{table_id}/records/query", ("table_id",),
                description="Query records; send the Quickbase query body.",
            ),
            "create_record": VendorOperation(
                "create_record", "Create Record", "POST",
                "/tables/{table_id}/records", ("table_id",),
                retryable=False, idempotency="non_idempotent",
            ),
        },
    ),
    "rocketchat": VendorSpec(
        key="rocketchat",
        display_name="Rocket.Chat",
        description="Rocket.Chat channels, groups, users, and messages.",
        category="communication",
        base_url="https://{host}/api/v1",
        auth_kind="header",
        auth_header="X-Auth-Token",
        credential_fields=("api_key", "user_id"),
        extra_required=("host", "user_id"),
        extra_headers={"X-User-Id": "{user_id}"},
        operations={
            "list_channels": VendorOperation(
                "list_channels", "List Channels", "GET", "/channels.list",
            ),
            "list_groups": VendorOperation("list_groups", "List Groups", "GET", "/groups.list"),
            "get_user": VendorOperation(
                "get_user", "Get User", "GET", "/users.info",
                description="Get a user; pass userId as a query parameter.",
            ),
            "post_message": VendorOperation(
                "post_message", "Post Message", "POST", "/chat.postMessage", (),
                retryable=False, idempotency="non_idempotent",
                description="Post a message; send channel and text in the body.",
            ),
        },
    ),
    "vero": VendorSpec(
        key="vero",
        display_name="Vero",
        description="Vero users and events.",
        category="marketing",
        base_url="https://api.getvero.com/api/v2",
        auth_kind="query",
        query_param="auth_token",
        credential_fields=("api_key",),
        operations={
            "create_user": VendorOperation(
                "create_user", "Create or Update User", "POST", "/users", (),
                retryable=False, idempotency="idempotent",
            ),
            "track_event": VendorOperation(
                "track_event", "Track Event", "POST", "/events", (),
                retryable=False, idempotency="non_idempotent",
            ),
        },
    ),
    "wekan": VendorSpec(
        key="wekan",
        display_name="Wekan",
        description="Wekan boards, lists, and cards.",
        category="productivity",
        base_url="https://{host}/api",
        auth_kind="bearer",
        credential_fields=("access_token",),
        extra_required=("host",),
        operations={
            "list_boards": VendorOperation("list_boards", "List Boards", "GET", "/boards"),
            "list_lists": VendorOperation(
                "list_lists", "List Lists", "GET", "/boards/{board_id}/lists", ("board_id",),
            ),
            "list_cards": VendorOperation(
                "list_cards", "List Cards", "GET",
                "/boards/{board_id}/lists/{list_id}/cards", ("board_id", "list_id"),
            ),
            "create_card": VendorOperation(
                "create_card", "Create Card", "POST",
                "/boards/{board_id}/lists/{list_id}/cards", ("board_id", "list_id"),
                retryable=False, idempotency="non_idempotent",
            ),
        },
    ),
    "discourse": VendorSpec(
        key="discourse",
        display_name="Discourse",
        description="Discourse categories, topics, and posts.",
        category="communication",
        base_url="https://{host}",
        auth_kind="header",
        auth_header="Api-Key",
        credential_fields=("api_key", "username"),
        extra_required=("host", "username"),
        extra_headers={"Api-Username": "{username}"},
        operations={
            "list_latest": VendorOperation("list_latest", "List Latest Topics", "GET", "/latest.json"),
            "list_categories": VendorOperation("list_categories", "List Categories", "GET", "/categories.json"),
            "get_topic": VendorOperation(
                "get_topic", "Get Topic", "GET", "/t/{topic_id}.json", ("topic_id",),
            ),
            "create_post": VendorOperation(
                "create_post", "Create Post", "POST", "/posts.json", (),
                retryable=False, idempotency="non_idempotent",
            ),
        },
    ),
    "metabase": VendorSpec(
        key="metabase",
        display_name="Metabase",
        description="Metabase databases, cards, and dashboards.",
        category="analytics",
        base_url="https://{host}/api",
        auth_kind="header",
        auth_header="X-Metabase-Session",
        credential_fields=("api_key",),
        extra_required=("host",),
        operations={
            "list_databases": VendorOperation("list_databases", "List Databases", "GET", "/database"),
            "list_cards": VendorOperation("list_cards", "List Cards", "GET", "/card"),
            "list_dashboards": VendorOperation("list_dashboards", "List Dashboards", "GET", "/dashboard"),
            "run_query": VendorOperation(
                "run_query", "Run Query", "POST", "/dataset", (),
                retryable=False, idempotency="idempotent",
            ),
        },
    ),
    "grafana": VendorSpec(
        key="grafana",
        display_name="Grafana",
        description="Grafana health, search, and dashboards.",
        category="monitoring",
        base_url="https://{host}/api",
        auth_kind="bearer",
        credential_fields=("access_token",),
        extra_required=("host",),
        operations={
            "health": VendorOperation("health", "Health", "GET", "/health"),
            "search": VendorOperation(
                "search", "Search", "GET", "/search",
                description="Search dashboards and folders; pass query and type as params.",
            ),
            "get_dashboard": VendorOperation(
                "get_dashboard", "Get Dashboard", "GET",
                "/dashboards/uid/{uid}", ("uid",),
            ),
        },
    ),
    "gotify": VendorSpec(
        key="gotify",
        display_name="Gotify",
        description="Gotify applications and messages.",
        category="communication",
        base_url="https://{host}",
        auth_kind="header",
        auth_header="X-Gotify-Key",
        credential_fields=("api_key",),
        extra_required=("host",),
        operations={
            "list_applications": VendorOperation(
                "list_applications", "List Applications", "GET", "/application",
            ),
            "list_messages": VendorOperation("list_messages", "List Messages", "GET", "/message"),
            "send_message": VendorOperation(
                "send_message", "Send Message", "POST", "/message", (),
                retryable=False, idempotency="non_idempotent",
            ),
        },
    ),
}


# Keys deliberately left catalog-only: they need OAuth2 token exchange/refresh,
# AWS SigV4, multipart uploads, or are local workflow nodes with no vendor host.
UNSUPPORTED_BATCH23_KEYS: dict[str, str] = {
    "aws_s3": "Alias of the native S3 connector; requires SigV4, already covered by 's3'.",
    "google_ads": "Requires Google OAuth2 authorization-code flow and refresh.",
    "google_analytics": "Requires Google OAuth2 authorization-code flow and refresh.",
    "google_cloud_storage": "Requires Google service-account/OAuth2 token exchange.",
    "google_tasks": "Requires Google OAuth2 authorization-code flow and refresh.",
    "google_contacts": "Requires Google OAuth2 authorization-code flow and refresh.",
    "google_chat": "Requires Google OAuth2 authorization-code flow and refresh.",
    "google_slides": "Requires Google OAuth2 authorization-code flow and refresh.",
    "google_translate": "Requires Google Cloud service-account/OAuth2 token exchange.",
    "linked_in": "Requires LinkedIn OAuth2 authorization-code flow and refresh.",
    "microsoft_to_do": "Requires Microsoft Graph OAuth2 authorization-code flow and refresh.",
    "pay_pal": "Requires PayPal OAuth2 client-credentials token exchange.",
    "reddit": "Requires Reddit OAuth2 authorization-code flow and refresh.",
    "spotify": "Requires Spotify OAuth2 authorization-code flow and refresh.",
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
                "properties": {
                    "params": {"type": "object"},
                    "body": {"type": "object"},
                },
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
        metadata={"implementation": "native", "batch": "catalog_conversion_23"},
    )


def build_batch23_connectors() -> list[tuple[VendorRESTConnector, ConnectorDefinitionV1]]:
    return [(VendorRESTConnector(spec), _build_definition(spec)) for spec in VENDOR_SPECS.values()]
