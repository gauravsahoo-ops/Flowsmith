"""Native connectors for catalog conversion batch 28.

This batch closes the remaining static-key, GraphQL, JWT, and webhook gaps:

* GetResponse, Mocean, Google Translate, Google Perspective, Google Books,
  Google Cloud Natural Language, and SIGNL4 use fixed API hosts with explicit
  operation maps. Google APIs authenticate with an API-key query parameter.
* Monday.com uses explicit GraphQL documents POSTed to the fixed v2 endpoint.
* Ghost signs a short-lived HS256 Admin API JWT from its ``id:secret`` key.

Google Books intentionally covers only the public ``volumes`` endpoints. The
``mylibrary`` bookshelf operations require Google OAuth2 user consent and are
not included. Mocean voice calls need the ``mocean-command`` JSON command
program, so only SMS sending is exposed. Neither connector accepts a caller
supplied endpoint URL.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.connectors import (
    ConnectorDefinitionV1,
    ConnectorErrorCode,
    ConnectorLifecycle,
    ConnectorOperationV1,
    CredentialTypeV1,
    make_connector_error,
)
from app.connectors.vendor_rest import VendorOperation, VendorRESTConnector, VendorSpec
from app.connectors.vendor_graphql_jwt import (
    GHOST_OPERATIONS,
    MONDAY_OPERATIONS,
    GhostAdminConnector,
    GhostOperation,
    GraphQLOperation,
    MondayGraphQLConnector,
)


BATCH28_CATALOG_KEYS = frozenset({
    "get_response",
    "mocean",
    "google_translate",
    "google_perspective",
    "google_books",
    "google_cloud_natural_language",
    "signl4",
    "monday_com",
    "ghost",
})

GOOGLE_BOOKS_USER_LIBRARY_NOTE = (
    "Public volumes only. User-library 'mylibrary' bookshelf operations "
    "require Google OAuth2 user consent and are intentionally not included."
)


@dataclass(frozen=True)
class Batch28Operation(VendorOperation):
    """Vendor operation with an optional nested JSON body template."""

    body_template: dict[str, Any] | None = None


VENDOR_SPECS: dict[str, VendorSpec] = {
    "get_response": VendorSpec(
        key="get_response",
        display_name="GetResponse",
        description="GetResponse campaigns and contacts through the v3 REST API.",
        category="marketing",
        base_url="https://api.getresponse.com/v3",
        auth_kind="header",
        auth_header="X-Auth-Token",
        auth_prefix="api-key ",
        credential_fields=("api_key",),
        operations={
            "list_campaigns": VendorOperation(
                "list_campaigns", "List Campaigns", "GET", "/campaigns",
            ),
            "get_campaign": VendorOperation(
                "get_campaign", "Get Campaign", "GET", "/campaigns/{campaign_id}",
                ("campaign_id",),
            ),
            "list_contacts": VendorOperation(
                "list_contacts", "List Contacts", "GET", "/contacts",
                description="List contacts; pass query filters and pagination as params.",
            ),
            "create_contact": Batch28Operation(
                "create_contact", "Create Contact", "POST", "/contacts",
                ("email", "campaign_id"),
                retryable=False,
                idempotency="non_idempotent",
                description="Create or upsert a contact in a campaign (list).",
                body_template={
                    "email": "{email}",
                    "campaign": {"campaignId": "{campaign_id}"},
                },
            ),
        },
    ),
    "mocean": VendorSpec(
        key="mocean",
        display_name="Mocean",
        description="Mocean SMS messaging with API key/secret form authentication.",
        category="communication",
        base_url="https://rest.moceanapi.com/rest/2",
        auth_kind="none",
        credential_fields=("api_key", "api_secret"),
        body_format="form",
        extra_body={
            "mocean-api-key": "{api_key}",
            "mocean-api-secret": "{api_secret}",
            "mocean-resp-format": "JSON",
        },
        operations={
            "send_sms": Batch28Operation(
                "send_sms", "Send SMS", "POST", "/sms",
                ("from", "to", "text"),
                retryable=False,
                idempotency="non_idempotent",
                description="Send an SMS through the Mocean v2 REST API.",
                body_template={
                    "mocean-from": "{from}",
                    "mocean-to": "{to}",
                    "mocean-text": "{text}",
                },
            ),
        },
    ),
    "google_translate": VendorSpec(
        key="google_translate",
        display_name="Google Translate",
        description="Google Cloud Translation v2 text translation and detection.",
        category="productivity",
        base_url="https://translation.googleapis.com/language/translate/v2",
        auth_kind="query",
        query_param="key",
        credential_fields=("api_key",),
        operations={
            "translate": Batch28Operation(
                "translate", "Translate Text", "POST", "",
                ("text", "target"),
                retryable=False,
                idempotency="non_idempotent",
                description="Translate text; pass source and format in body if needed.",
                body_template={
                    "q": "{text}",
                    "target": "{target}",
                    "format": "text",
                },
            ),
            "detect_language": Batch28Operation(
                "detect_language", "Detect Language", "POST", "/detect",
                ("q",),
                retryable=False,
                idempotency="non_idempotent",
                description="Detect the language of the supplied text.",
                body_template={"q": "{q}"},
            ),
            "list_languages": VendorOperation(
                "list_languages", "List Languages", "GET", "/languages",
                ("target",),
                description="List supported languages for a target language code.",
            ),
        },
    ),
    "google_perspective": VendorSpec(
        key="google_perspective",
        display_name="Google Perspective",
        description="Google Perspective comment toxicity analysis.",
        category="analytics",
        base_url="https://commentanalyzer.googleapis.com/v1alpha1",
        auth_kind="query",
        query_param="key",
        credential_fields=("api_key",),
        operations={
            "analyze_toxicity": Batch28Operation(
                "analyze_toxicity", "Analyze Toxicity", "POST", "/comments:analyze",
                ("text",),
                retryable=False,
                idempotency="non_idempotent",
                description="Score a comment for the TOXICITY attribute.",
                body_template={
                    "comment": {"text": "{text}"},
                    "requestedAttributes": {"TOXICITY": {}},
                },
            ),
            "analyze_severe_toxicity": Batch28Operation(
                "analyze_severe_toxicity", "Analyze Severe Toxicity", "POST",
                "/comments:analyze", ("text",),
                retryable=False,
                idempotency="non_idempotent",
                description="Score a comment for the SEVERE_TOXICITY attribute.",
                body_template={
                    "comment": {"text": "{text}"},
                    "requestedAttributes": {"SEVERE_TOXICITY": {}},
                },
            ),
            "analyze_insult": Batch28Operation(
                "analyze_insult", "Analyze Insult", "POST", "/comments:analyze",
                ("text",),
                retryable=False,
                idempotency="non_idempotent",
                description="Score a comment for the INSULT attribute.",
                body_template={
                    "comment": {"text": "{text}"},
                    "requestedAttributes": {"INSULT": {}},
                },
            ),
        },
    ),
    "google_books": VendorSpec(
        key="google_books",
        display_name="Google Books",
        description=f"Google Books public volume search and lookup. {GOOGLE_BOOKS_USER_LIBRARY_NOTE}",
        category="productivity",
        base_url="https://www.googleapis.com/books/v1",
        auth_kind="query",
        query_param="key",
        credential_fields=("api_key",),
        operations={
            "search_volumes": VendorOperation(
                "search_volumes", "Search Volumes", "GET", "/volumes", ("q",),
                description="Search public volumes with the required q query.",
            ),
            "get_volume": VendorOperation(
                "get_volume", "Get Volume", "GET", "/volumes/{volume_id}",
                ("volume_id",),
                description="Fetch one public volume by volume ID.",
            ),
        },
    ),
    "google_cloud_natural_language": VendorSpec(
        key="google_cloud_natural_language",
        display_name="Google Cloud Natural Language",
        description="Google Cloud Natural Language v1 text analysis with API-key auth.",
        category="analytics",
        base_url="https://language.googleapis.com/v1",
        auth_kind="query",
        query_param="key",
        credential_fields=("api_key",),
        operations={
            "analyze_sentiment": Batch28Operation(
                "analyze_sentiment", "Analyze Sentiment", "POST",
                "/documents:analyzeSentiment", ("content",),
                retryable=False,
                idempotency="non_idempotent",
                description="Analyze the sentiment of plain text content.",
                body_template={
                    "document": {"type": "PLAIN_TEXT", "content": "{content}"},
                    "encodingType": "UTF8",
                },
            ),
            "analyze_entities": Batch28Operation(
                "analyze_entities", "Analyze Entities", "POST",
                "/documents:analyzeEntities", ("content",),
                retryable=False,
                idempotency="non_idempotent",
                description="Extract entities from plain text content.",
                body_template={
                    "document": {"type": "PLAIN_TEXT", "content": "{content}"},
                    "encodingType": "UTF8",
                },
            ),
            "analyze_syntax": Batch28Operation(
                "analyze_syntax", "Analyze Syntax", "POST",
                "/documents:analyzeSyntax", ("content",),
                retryable=False,
                idempotency="non_idempotent",
                description="Analyze syntax and parts of speech in plain text.",
                body_template={
                    "document": {"type": "PLAIN_TEXT", "content": "{content}"},
                    "encodingType": "UTF8",
                },
            ),
        },
    ),
    "signl4": VendorSpec(
        key="signl4",
        display_name="SIGNL4",
        description="SIGNL4 webhook alerts, acknowledgements, and resolutions.",
        category="communication",
        base_url="https://connect.signl4.com/webhook/{team_secret}",
        auth_kind="none",
        credential_fields=("team_secret",),
        operations={
            "send": Batch28Operation(
                "send", "Send Alert", "POST", "", ("message",),
                retryable=False,
                idempotency="non_idempotent",
                description="Send a new alert; pass title and X-S4-* fields in body.",
                body_template={"Message": "{message}", "X-S4-Status": "new"},
            ),
            "resolve": Batch28Operation(
                "resolve", "Resolve Alert", "POST", "", ("external_id",),
                retryable=False,
                idempotency="non_idempotent",
                description="Resolve an alert by its external ID.",
                body_template={
                    "X-S4-Status": "resolved",
                    "X-S4-ExternalID": "{external_id}",
                },
            ),
            "single_ack": Batch28Operation(
                "single_ack", "Send Single-Ack Alert", "POST", "", ("message",),
                retryable=False,
                idempotency="non_idempotent",
                description="Send an alert requiring one acknowledgement.",
                body_template={
                    "Message": "{message}",
                    "X-S4-Status": "new",
                    "X-S4-AlertingScenario": "single_ack",
                },
            ),
            "multi_ack": Batch28Operation(
                "multi_ack", "Send Multi-Ack Alert", "POST", "", ("message",),
                retryable=False,
                idempotency="non_idempotent",
                description="Send an alert requiring every on-duty person to acknowledge.",
                body_template={
                    "Message": "{message}",
                    "X-S4-Status": "new",
                    "X-S4-AlertingScenario": "multi_ack",
                },
            ),
        },
    ),
}


# All keys in this batch are genuinely runnable. These operation-level gaps are
# recorded so exclusions stay explicit rather than silently dropping features.
UNSUPPORTED_BATCH28_OPERATIONS: dict[str, str] = {
    "google_books.mylibrary": GOOGLE_BOOKS_USER_LIBRARY_NOTE,
    "mocean.voice": (
        "Mocean voice calls require a structured mocean-command JSON program "
        "and optional media uploads; only SMS sending is exposed in this batch."
    ),
}

# No whole vendor key is intentionally left catalog-only in batch 28.
UNSUPPORTED_BATCH28_KEYS: dict[str, str] = {}


_TEAM_SECRET_RE = re.compile(r"[A-Za-z0-9._~-]{1,200}")


def _render_body(template: Any, values: dict[str, Any], display_name: str) -> Any:
    if isinstance(template, dict):
        return {
            key: _render_body(value, values, display_name)
            for key, value in template.items()
        }
    if isinstance(template, list):
        return [_render_body(value, values, display_name) for value in template]
    if isinstance(template, str):
        try:
            return template.format(**values)
        except KeyError as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{display_name} requires: {exc.args[0]}.",
                retryable=False,
            ) from exc
    return template


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


class Batch28VendorConnector(VendorRESTConnector):
    """VendorRESTConnector with required-field checks and nested JSON bodies."""

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        data = payload if isinstance(payload, dict) else {}
        params = data.get("params")
        params = params if isinstance(params, dict) else {}
        body = data.get("body")
        body = body if isinstance(body, dict) else {}
        # Fixed-host connectors never route through a caller supplied URL.
        params = {key: value for key, value in params.items() if key != "endpoint_url"}
        body = {key: value for key, value in body.items() if key != "endpoint_url"}
        data = {**data, "params": params}
        if "body" in data:
            data["body"] = body

        creds: dict[str, Any] = {}
        if context and context.get("credentials"):
            creds = context["credentials"].get(self.spec.key) or {}

        op_key = (operation or str(data.get("operation") or "")).lower()
        op = self.spec.operations.get(op_key)
        if op is None:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{self.display_name} operation '{op_key}' is not supported.",
                retryable=False,
            )

        missing_credentials = [
            field
            for field in self.spec.credential_fields
            if not str(creds.get(field) or "").strip()
        ]
        if missing_credentials:
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                f"{self.display_name} requires credentials: "
                f"{', '.join(sorted(set(missing_credentials)))}.",
                retryable=False,
            )

        if self.spec.key == "signl4":
            team_secret = str(creds.get("team_secret") or "").strip()
            if not _TEAM_SECRET_RE.fullmatch(team_secret):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "SIGNL4 team_secret contains invalid path characters.",
                    retryable=False,
                )

        values = {**creds, **params, **body}
        missing = [name for name in op.requires if values.get(name) in (None, "")]
        if missing:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{self.display_name} {op.key} requires: "
                f"{', '.join(sorted(set(missing)))}.",
                retryable=False,
            )

        template = getattr(op, "body_template", None)
        if template is not None and op.method in {"POST", "PUT", "PATCH"}:
            rendered = _render_body(template, values, self.display_name)
            if isinstance(rendered, dict):
                data = {**data, "body": _deep_merge(body, rendered)}
        return await super().op_execute(op_key, data, context)


def _build_definition(
    *,
    key: str,
    display_name: str,
    description: str,
    category: str,
    operations: dict[str, Any],
    credential_fields: tuple[str, ...],
    secret_fields: tuple[str, ...] | None = None,
    metadata: dict[str, Any] | None = None,
) -> ConnectorDefinitionV1:
    operation_definitions = {
        operation_key: ConnectorOperationV1(
            connector_key=key,
            connector_version="1.0.0",
            operation_key=operation_key,
            operation_version="1.0.0",
            display_name=operation.display_name,
            description=(
                operation.description
                or f"{operation.display_name} for {display_name}."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "operation": {"type": "string"},
                    "params": {"type": "object"},
                    "body": {"type": "object"},
                },
                "required": list(operation.requires),
            },
            output_schema={"type": "object"},
            credential_require=key,
            retryable=operation.retryable,
            idempotency=operation.idempotency,
            node_types=[key],
        )
        for operation_key, operation in operations.items()
    }
    credential_properties = {
        field: {"type": "string", "title": field.replace("_", " ").title()}
        for field in credential_fields
    }
    return ConnectorDefinitionV1(
        connector_key=key,
        display_name=display_name,
        description=description,
        category=category,
        connector_version="1.0.0",
        lifecycle_status=ConnectorLifecycle.BETA.value,
        operations=operation_definitions,
        triggers={},
        credential_types={
            key: CredentialTypeV1(
                type_key=key,
                display_name=f"{display_name} Credentials",
                description=f"Credentials for {display_name}.",
                secret_fields=list(secret_fields or credential_fields),
                validation_schema={
                    "type": "object",
                    "properties": credential_properties,
                },
                encryption_required=True,
            )
        },
        metadata={
            "implementation": "native",
            "batch": "catalog_conversion_28",
            **(metadata or {}),
        },
    )


def build_batch28_connectors() -> list[tuple[Any, ConnectorDefinitionV1]]:
    out: list[tuple[Any, ConnectorDefinitionV1]] = []
    for spec in VENDOR_SPECS.values():
        out.append(
            (
                Batch28VendorConnector(spec),
                _build_definition(
                    key=spec.key,
                    display_name=spec.display_name,
                    description=spec.description,
                    category=spec.category,
                    operations=spec.operations,
                    credential_fields=spec.credential_fields,
                    metadata={"protocol": "rest"},
                ),
            )
        )

    out.append(
        (
            MondayGraphQLConnector(),
            _build_definition(
                key="monday_com",
                display_name="Monday.com",
                description=(
                    "Monday.com boards and items through explicit GraphQL v2 "
                    "queries and mutations."
                ),
                category="productivity",
                operations=MONDAY_OPERATIONS,
                credential_fields=("api_token",),
                metadata={"protocol": "graphql", "endpoint": "https://api.monday.com/v2"},
            ),
        )
    )
    out.append(
        (
            GhostAdminConnector(),
            _build_definition(
                key="ghost",
                display_name="Ghost",
                description=(
                    "Ghost Admin API posts and site metadata using per-request "
                    "HS256 JWTs signed from the admin API key."
                ),
                category="marketing",
                operations=GHOST_OPERATIONS,
                credential_fields=("admin_api_key", "site"),
                secret_fields=("admin_api_key",),
                metadata={"protocol": "rest", "auth": "jwt_hs256"},
            ),
        )
    )
    return out


__all__ = [
    "BATCH28_CATALOG_KEYS",
    "Batch28Operation",
    "Batch28VendorConnector",
    "GHOST_OPERATIONS",
    "GOOGLE_BOOKS_USER_LIBRARY_NOTE",
    "MONDAY_OPERATIONS",
    "UNSUPPORTED_BATCH28_KEYS",
    "UNSUPPORTED_BATCH28_OPERATIONS",
    "VENDOR_SPECS",
    "GhostOperation",
    "GraphQLOperation",
    "build_batch28_connectors",
]
