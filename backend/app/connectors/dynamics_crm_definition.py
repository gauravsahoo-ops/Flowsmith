"""Microsoft Dynamics 365 / Dataverse connector definition.

Exposes operations over Microsoft Dataverse Web API v9.2:
1. query           - OData query ($filter, $select, $expand, $orderby, $top) or FetchXML
2. search          - Search records matching field criteria
3. get             - Get single record by GUID
4. create          - Create new record (Contact, Account, Lead, Incident, custom table)
5. update          - Update record fields by GUID
6. upsert          - Upsert record using alternate key
7. delete          - Delete record by GUID
8. execute_action  - Trigger custom/unbound Dataverse action
"""

from __future__ import annotations

from typing import Any

from app.connectors import (
    ConnectorDefinitionV1,
    ConnectorOperationV1,
    ConnectorLifecycle,
    CredentialTypeV1,
)
from app.connectors.time_filters import UPDATED_SINCE_SCHEMA

DYNAMICS_CRM_CONNECTOR_KEY = "dynamics_crm"
DYNAMICS_CRM_CONNECTOR_VERSION = "1.0.1"
DYNAMICS_CRM_OPERATION_VERSION = "1.0.0"

_TIMEOUT_PROP = {
    "type": "number",
    "title": "Timeout (seconds)",
    "default": 30,
    "minimum": 1,
    "maximum": 300,
    "description": "Request timeout in seconds.",
}

STANDARD_OBJECTS = [
    "accounts",
    "contacts",
    "leads",
    "opportunities",
    "incidents",
    "tasks",
    "phonecalls",
    "emails",
    "systemusers",
]


def _operation(
    key: str,
    display_name: str,
    description: str,
    input_properties: dict[str, Any],
    required: list[str],
    output_schema: dict[str, Any],
    *,
    retryable: bool = False,
    idempotency: str = "idempotent",
) -> ConnectorOperationV1:
    return ConnectorOperationV1(
        connector_key=DYNAMICS_CRM_CONNECTOR_KEY,
        connector_version=DYNAMICS_CRM_CONNECTOR_VERSION,
        operation_key=key,
        operation_version=DYNAMICS_CRM_OPERATION_VERSION,
        display_name=display_name,
        description=description,
        input_schema={"type": "object", "properties": input_properties, "required": required},
        output_schema=output_schema,
        credential_require="dynamics_crm",
        retryable=retryable,
        idempotency=idempotency,
        node_types=["dynamics_crm"],
    )


def _dynamics_operations() -> dict[str, ConnectorOperationV1]:
    entity_type_prop = {
        "type": "string",
        "title": "Entity / Table",
        "default": "contacts",
        "description": "Target entity set (e.g. 'contacts', 'accounts', 'leads', 'incidents' or custom schema name).",
    }

    return {
        "query": _operation(
            "query",
            "Query Records (OData / FetchXML)",
            "Query Dataverse records using standard OData query parameters ($filter, $select, $expand, $orderby, $top) or native FetchXML.",
            {
                "entity": entity_type_prop,
                "updated_since": UPDATED_SINCE_SCHEMA,
                "filter": {
                    "type": "string",
                    "title": "OData Filter ($filter)",
                    "description": "OData filter expression, e.g. statecode eq 0 and statuscode eq 1",
                },
                "select": {
                    "type": "string",
                    "title": "Fields ($select)",
                    "description": "Comma-separated list of attributes to return, e.g. firstname,lastname,emailaddress1",
                },
                "expand": {
                    "type": "string",
                    "title": "Expand ($expand)",
                    "description": "Navigation properties to expand, e.g. primarycontactid($select=fullname)",
                },
                "orderby": {
                    "type": "string",
                    "title": "Sort ($orderby)",
                    "description": "Order by expression, e.g. createdon desc",
                },
                "top": {
                    "type": "integer",
                    "title": "Limit ($top)",
                    "description": "Maximum number of records to return overall.",
                    "default": 50,
                },
                "fetchXml": {
                    "type": "string",
                    "title": "FetchXML",
                    "description": "Optional raw FetchXML query string. Overrides OData query parameters when provided.",
                },
                "page_size": {
                    "type": "integer",
                    "title": "Records per request",
                    "default": 0,
                    "minimum": 0,
                    "maximum": 5000,
                    "description": "$top sent on each HTTP call. 0 lets Dataverse pick (it caps at 5000).",
                },
                "return_all": {
                    "type": "boolean",
                    "title": "Follow nextLink",
                    "default": True,
                    "description": "Keep following @odata.nextLink until the budget runs out. Off = a single page.",
                },
                "max_pages": {
                    "type": "integer",
                    "title": "Max pages",
                    "default": 10,
                    "minimum": 1,
                    "maximum": 100,
                    "description": "Hard cap on requests a single run may make, so a large entity set cannot run away.",
                },
                "after": {
                    "type": "string",
                    "title": "Resume from nextLink",
                    "placeholder": "{{ $json.next_link }}",
                    "description": "@odata.nextLink returned by a previous run. Leave empty to start from the top.",
                },
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["entity"],
            {
                "type": "object",
                "properties": {
                    "records": {"type": "array", "items": {"type": "object"}},
                    "count": {"type": "integer"},
                    "pages_fetched": {"type": "integer"},
                    "next_link": {"type": ["string", "null"], "description": "Pass back as 'after' to resume."},
                    "has_more": {"type": "boolean"},
                    "entity": {"type": "string"},
                    "updated_since": {"type": "string"},
                },
            },
            retryable=True,
            idempotency="idempotent",
        ),
        "search": _operation(
            "search",
            "Search Records",
            "Search records in a table matching field criteria.",
            {
                "entity": entity_type_prop,
                "query": {
                    "type": "string",
                    "title": "Search Term",
                    "description": "Keyword or email to match across standard text columns (e.g. fullname, emailaddress1).",
                },
                "updated_since": UPDATED_SINCE_SCHEMA,
                "filter": {
                    "type": "string",
                    "title": "Search Filter",
                    "description": "Raw OData filter expression; overrides the search term when provided.",
                },
                "select": {"type": "string", "title": "Fields to Return"},
                "top": {"type": "integer", "title": "Limit", "default": 50},
                "page_size": {
                    "type": "integer",
                    "title": "Records per request",
                    "default": 0,
                    "minimum": 0,
                    "maximum": 5000,
                    "description": "$top sent on each HTTP call. 0 lets Dataverse pick (it caps at 5000).",
                },
                "return_all": {
                    "type": "boolean",
                    "title": "Follow nextLink",
                    "default": True,
                    "description": "Keep following @odata.nextLink until the budget runs out.",
                },
                "max_pages": {
                    "type": "integer",
                    "title": "Max pages",
                    "default": 10,
                    "minimum": 1,
                    "maximum": 100,
                    "description": "Hard cap on requests a single run may make.",
                },
                "after": {
                    "type": "string",
                    "title": "Resume from nextLink",
                    "placeholder": "{{ $json.next_link }}",
                    "description": "@odata.nextLink returned by a previous run.",
                },
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["entity"],
            {
                "type": "object",
                "properties": {
                    "records": {"type": "array", "items": {"type": "object"}},
                    "count": {"type": "integer"},
                    "pages_fetched": {"type": "integer"},
                    "next_link": {"type": ["string", "null"]},
                    "has_more": {"type": "boolean"},
                    "entity": {"type": "string"},
                    "updated_since": {"type": "string"},
                },
            },
            retryable=True,
            idempotency="idempotent",
        ),
        "get": _operation(
            "get",
            "Get Record by ID",
            "Retrieve a single record by its Dataverse GUID.",
            {
                "entity": entity_type_prop,
                "record_id": {
                    "type": "string",
                    "title": "Record ID (GUID)",
                    "description": "Primary key GUID of the record.",
                },
                "select": {"type": "string", "title": "Fields to Return ($select)"},
                "expand": {"type": "string", "title": "Expand ($expand)"},
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["entity", "record_id"],
            {"type": "object"},
            retryable=True,
            idempotency="idempotent",
        ),
        "create": _operation(
            "create",
            "Create Record",
            "Create a new row in a Dataverse table (Contact, Account, Lead, Case, or custom table).",
            {
                "entity": entity_type_prop,
                "data": {
                    "type": "object",
                    "title": "Record Data",
                    "description": "Key-value dictionary of column names and values to set.",
                },
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["entity", "data"],
            {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "title": "Created Record GUID"},
                    "entity_set": {"type": "string"},
                },
            },
            retryable=False,
            idempotency="non_idempotent",
        ),
        "update": _operation(
            "update",
            "Update Record",
            "Update fields on an existing record by GUID.",
            {
                "entity": entity_type_prop,
                "record_id": {
                    "type": "string",
                    "title": "Record ID (GUID)",
                    "description": "Primary key GUID of the record to update.",
                },
                "data": {
                    "type": "object",
                    "title": "Updated Data",
                    "description": "Key-value dictionary of column names and values to update.",
                },
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["entity", "record_id", "data"],
            {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "updated": {"type": "boolean"},
                },
            },
            retryable=True,
            idempotency="idempotent",
        ),
        "upsert": _operation(
            "upsert",
            "Upsert Record",
            "Create or update a record using a primary-key GUID or an alternate key.",
            {
                "entity": entity_type_prop,
                "record_id": {
                    "type": "string",
                    "title": "Record ID (GUID)",
                    "description": "Optional primary key GUID. Dataverse creates the record with this ID if it does not exist, or updates it.",
                },
                "key_field": {
                    "type": "string",
                    "title": "Alternate Key Field",
                    "description": "Name of the alternate key column (used when record_id is empty).",
                },
                "key_value": {
                    "type": "string",
                    "title": "Alternate Key Value",
                    "description": "Value of the alternate key to match (used when record_id is empty).",
                },
                "data": {
                    "type": "object",
                    "title": "Record Data",
                    "description": "Data to apply to the record.",
                },
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["entity", "data"],
            {
                "type": "object",
                "properties": {
                    "upserted": {"type": "boolean"},
                    "id": {"type": "string"},
                },
            },
            retryable=True,
            idempotency="idempotent",
        ),
        "delete": _operation(
            "delete",
            "Delete Record",
            "Delete a record by its GUID.",
            {
                "entity": entity_type_prop,
                "record_id": {
                    "type": "string",
                    "title": "Record ID (GUID)",
                    "description": "Primary key GUID of the record to delete.",
                },
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["entity", "record_id"],
            {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "deleted": {"type": "boolean"},
                },
            },
            retryable=True,
            idempotency="idempotent",
        ),
        "execute_action": _operation(
            "execute_action",
            "Execute Dataverse Action",
            "Call a custom or unbound Dataverse Web API action.",
            {
                "action_name": {
                    "type": "string",
                    "title": "Action Name",
                    "description": "Name of the unbound action, e.g. 'WhoAmI' or custom solution action.",
                },
                "payload": {
                    "type": "object",
                    "title": "Action Parameters",
                    "description": "JSON payload required by the action.",
                },
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["action_name"],
            {"type": "object"},
            retryable=False,
            idempotency="conditionally_idempotent",
        ),
        "whoami": _operation(
            "whoami",
            "Who Am I",
            "Return the Dataverse user, business unit, and organization ids.",
            {"timeout_seconds": _TIMEOUT_PROP},
            [],
            {
                "type": "object",
                "properties": {
                    "user_id": {"type": "string"},
                    "business_unit_id": {"type": "string"},
                    "organization_id": {"type": "string"},
                },
            },
            retryable=True,
        ),
        "list_tables": _operation(
            "list_tables",
            "List Tables",
            "List Dataverse entity definitions (logical name, display name, entity set).",
            {"timeout_seconds": _TIMEOUT_PROP},
            [],
            {
                "type": "object",
                "properties": {
                    "tables": {"type": "array", "items": {"type": "object"}},
                    "count": {"type": "integer"},
                },
            },
            retryable=True,
        ),
        "describe_entity": _operation(
            "describe_entity",
            "Describe Entity",
            "Return attribute metadata for one Dataverse entity (field mapping).",
            {"entity": {"type": "string", "title": "Logical entity name", "default": "contact"}, "timeout_seconds": _TIMEOUT_PROP},
            ["entity"],
            {
                "type": "object",
                "properties": {
                    "entity": {"type": "string"},
                    "fields": {"type": "array", "items": {"type": "object"}},
                    "count": {"type": "integer"},
                },
            },
            retryable=True,
        ),
    }


def _dynamics_credential_type() -> dict[str, CredentialTypeV1]:
    return {
        "dynamics_crm": CredentialTypeV1(
            type_key="dynamics_crm",
            display_name="Microsoft Dynamics 365 (Dataverse)",
            description=(
                "Microsoft Dynamics 365 CRM connection. Supports 1-Click OAuth2 authentication "
                "or Server-to-Server (Client Credentials) with Azure Entra ID."
            ),
            secret_fields=["client_secret", "refresh_token", "access_token"],
            validation_schema={
                "type": "object",
                "required": ["instance_url"],
                "properties": {
                    "instance_url": {"type": "string", "title": "Dynamics 365 Org URL (e.g. https://org.crm.dynamics.com)"},
                    "auth_type": {"type": "string", "title": "Auth Type", "enum": ["oauth2", "client_credentials"], "default": "oauth2"},
                    "tenant_id": {"type": "string", "title": "Azure AD Tenant ID", "default": "common"},
                    "client_id": {"type": "string", "title": "Application (client) ID"},
                    "client_secret": {"type": "string", "title": "Client Secret"},
                    "refresh_token": {"type": "string", "title": "OAuth2 Refresh Token"},
                    "oauth": {"type": "boolean", "title": "OAuth-connected", "default": False},
                },
            },
            encryption_required=True,
        )
    }


def build_dynamics_crm_definition() -> ConnectorDefinitionV1:
    """Build the Microsoft Dynamics 365 connector definition (v1.0.0)."""
    return ConnectorDefinitionV1(
        connector_key=DYNAMICS_CRM_CONNECTOR_KEY,
        display_name="Microsoft Dynamics 365",
        description="Microsoft Dynamics 365 CRM connector: query, create, update, upsert, and delete records across standard and custom Dataverse tables.",
        category="crm",
        connector_version=DYNAMICS_CRM_CONNECTOR_VERSION,
        lifecycle_status=ConnectorLifecycle.STABLE.value,
        operations=_dynamics_operations(),
        triggers={},
        credential_types=_dynamics_credential_type(),
        metadata={
            "initial_operations": [
                "query", "search", "get", "create", "update", "upsert",
                "delete", "execute_action", "whoami", "list_tables", "describe_entity",
            ],
            "auth": "OAuth2 (Connect Microsoft Dynamics 365) or Azure App Registration Service Principal",
            "api_version": "v9.2",
            "pagination": {
                "strategy": "nextLink",
                "params": ["return_all", "max_pages", "after"],
                "note": "Dataverse pages with an opaque @odata.nextLink rather than a numeric offset.",
            },
        },
        icon="dynamics_crm",
    )
