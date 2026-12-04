"""Native REST connectors for catalog conversion batch 24.

Static API-key/bearer/header vendors plus query-parameter auth. OAuth2,
SigV4, multipart, and local-only nodes remain catalog-only.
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


BATCH24_CATALOG_KEYS = frozenset({
    "deep_l",
    "disqus",
    "line",
    "elastic_security",
    "cortex",
    "post_hog",
    "salesmate",
    "sea_table",
    "demio",
})


VENDOR_SPECS: dict[str, VendorSpec] = {
    "deep_l": VendorSpec(
        key="deep_l",
        display_name="DeepL",
        description="DeepL translation and usage.",
        category="utility",
        base_url="https://api-free.deepl.com/v2",
        auth_kind="header",
        auth_header="Authorization",
        auth_prefix="DeepL-Auth-Key ",
        credential_fields=("api_key",),
        operations={
            "translate": VendorOperation(
                "translate", "Translate Text", "POST", "/translate", (),
                retryable=False, idempotency="idempotent",
                description="Translate text; send text and target_lang in the body.",
            ),
            "usage": VendorOperation("usage", "Usage", "GET", "/usage"),
        },
    ),
    "disqus": VendorSpec(
        key="disqus",
        display_name="Disqus",
        description="Disqus forums, threads, and posts.",
        category="communication",
        base_url="https://disqus.com/api/3.0",
        auth_kind="query",
        query_param="api_key",
        credential_fields=("api_key",),
        operations={
            "list_forums": VendorOperation(
                "list_forums", "List Forums", "GET", "/forums/list",
                description="List forums; pass forum or cursor params.",
            ),
            "list_threads": VendorOperation(
                "list_threads", "List Threads", "GET", "/threads/list",
                description="List threads; pass forum or thread params.",
            ),
            "list_posts": VendorOperation(
                "list_posts", "List Posts", "GET", "/posts/list",
                description="List posts; pass thread or forum params.",
            ),
        },
    ),
    "line": VendorSpec(
        key="line",
        display_name="LINE",
        description="LINE Messaging API profile and push messages.",
        category="communication",
        base_url="https://api.line.me/v2",
        auth_kind="bearer",
        credential_fields=("access_token",),
        operations={
            "get_profile": VendorOperation("get_profile", "Get Profile", "GET", "/profile"),
            "push_message": VendorOperation(
                "push_message", "Push Message", "POST", "/message/push", (),
                retryable=False, idempotency="non_idempotent",
                description="Push a message; send to and messages in the body.",
            ),
        },
    ),
    "elastic_security": VendorSpec(
        key="elastic_security",
        display_name="Elastic Security",
        description="Elasticsearch/Elastic Security cluster and authentication APIs.",
        category="monitoring",
        base_url="https://{host}",
        auth_kind="header",
        auth_header="Authorization",
        auth_prefix="ApiKey ",
        credential_fields=("api_key",),
        extra_required=("host",),
        operations={
            "cluster_health": VendorOperation(
                "cluster_health", "Cluster Health", "GET", "/_cluster/health",
            ),
            "authenticate": VendorOperation(
                "authenticate", "Authenticate", "GET", "/_security/_authenticate",
            ),
        },
    ),
    "cortex": VendorSpec(
        key="cortex",
        display_name="Cortex",
        description="Cortex catalog and scorecards.",
        category="development",
        base_url="https://api.getcortexapp.com/api/v1",
        auth_kind="bearer",
        credential_fields=("api_key",),
        operations={
            "list_catalog": VendorOperation("list_catalog", "List Catalog", "GET", "/catalog"),
            "list_scorecards": VendorOperation(
                "list_scorecards", "List Scorecards", "GET", "/scorecards",
            ),
        },
    ),
    "post_hog": VendorSpec(
        key="post_hog",
        display_name="PostHog",
        description="PostHog projects and events.",
        category="analytics",
        base_url="https://app.posthog.com/api",
        auth_kind="bearer",
        credential_fields=("api_key",),
        operations={
            "list_projects": VendorOperation("list_projects", "List Projects", "GET", "/projects"),
            "list_events": VendorOperation(
                "list_events", "List Events", "GET",
                "/projects/{project_id}/events", ("project_id",),
            ),
        },
    ),
    "salesmate": VendorSpec(
        key="salesmate",
        display_name="Salesmate",
        description="Salesmate contacts and deals.",
        category="crm",
        base_url="https://api.salesmate.io",
        auth_kind="header",
        auth_header="accessToken",
        credential_fields=("api_key",),
        operations={
            "list_contacts": VendorOperation("list_contacts", "List Contacts", "GET", "/v1/contacts"),
            "list_deals": VendorOperation("list_deals", "List Deals", "GET", "/v1/deals"),
        },
    ),
    "sea_table": VendorSpec(
        key="sea_table",
        display_name="SeaTable",
        description="SeaTable bases, tables, and rows.",
        category="database",
        base_url="https://{host}/api/v2.1",
        auth_kind="header",
        auth_header="Authorization",
        auth_prefix="Token ",
        credential_fields=("api_key",),
        extra_required=("host",),
        operations={
            "list_bases": VendorOperation("list_bases", "List Bases", "GET", "/dtables/"),
            "list_rows": VendorOperation(
                "list_rows", "List Rows", "GET",
                "/dtables/{table_name}/rows/", ("table_name",),
            ),
        },
    ),
    "demio": VendorSpec(
        key="demio",
        display_name="Demio",
        description="Demio events and registrations.",
        category="communication",
        base_url="https://my.demio.com/api/v1",
        auth_kind="query",
        query_param="api_key",
        credential_fields=("api_key", "api_secret"),
        extra_query={"api_secret": "{api_secret}"},
        operations={
            "list_events": VendorOperation("list_events", "List Events", "GET", "/events"),
            "register": VendorOperation(
                "register", "Register for Event", "POST", "/events/{event_id}/register",
                ("event_id",), retryable=False, idempotency="non_idempotent",
            ),
        },
    ),
}


UNSUPPORTED_BATCH24_KEYS: dict[str, str] = {
    "e_r_p_next": "Requires ERPNext combined token key:secret auth; add a templated auth value before converting.",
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
        metadata={"implementation": "native", "batch": "catalog_conversion_24"},
    )


def build_batch24_connectors() -> list[tuple[VendorRESTConnector, ConnectorDefinitionV1]]:
    return [(VendorRESTConnector(spec), _build_definition(spec)) for spec in VENDOR_SPECS.values()]
