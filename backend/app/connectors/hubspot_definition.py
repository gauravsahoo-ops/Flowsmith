"""HubSpot connector definition (Phase 33).

Versioned ConnectorDefinitionV1 for the HubSpot connector, registered
through the ConnectorRegistry. The v3 CRM API is uniform across standard
and custom objects, so one operation set covers contacts/companies/
deals/tickets plus any portal-specific object:

1. search - Search Record (find by property value)
2. get    - Get Record (by id)
3. create - Create Record
4. update - Update Record

Every operation requires the 'hubspot' credential type, which the
CredentialResolver supplies at run time.
"""

from __future__ import annotations

from app.connectors import (
    ConnectorDefinitionV1,
    ConnectorOperationV1,
    ConnectorLifecycle,
    ConnectorTriggerV1,
    CredentialTypeV1,
)
from app.connectors.time_filters import UPDATED_SINCE_SCHEMA

HUBSPOT_CONNECTOR_KEY = "hubspot"
HUBSPOT_CONNECTOR_VERSION = "1.1.0"
HUBSPOT_OPERATION_VERSION = "1.0.0"

_TIMEOUT_PROP = {
    "type": "number",
    "title": "Timeout (seconds)",
    "default": 30,
    "minimum": 1,
    "description": "Request timeout in seconds.",
}


def _operation(
    key: str,
    display_name: str,
    description: str,
    input_properties: dict,
    required: list[str],
    output_schema: dict,
    *,
    retryable: bool = False,
    idempotency: str = "idempotent",
) -> ConnectorOperationV1:
    return ConnectorOperationV1(
        connector_key=HUBSPOT_CONNECTOR_KEY,
        connector_version=HUBSPOT_CONNECTOR_VERSION,
        operation_key=key,
        operation_version=HUBSPOT_OPERATION_VERSION,
        display_name=display_name,
        description=description,
        input_schema={"type": "object", "properties": input_properties, "required": required},
        output_schema=output_schema,
        credential_require="hubspot",
        retryable=retryable,
        idempotency=idempotency,
        node_types=["hubspot"],
    )


def _hubspot_operations() -> dict[str, ConnectorOperationV1]:
    object_type = {
        "type": "string",
        "title": "Object type",
        "default": "contacts",
        "description": (
            "Standard or custom CRM object API name. Standard names include "
            "contacts, companies, deals, tickets, products and quotes; custom "
            "objects can be discovered from the HubSpot object picker (or use "
            "an object type id such as 2-12345678)."
        ),
    }
    record_id = {
        "type": "string",
        "title": "Record id",
        "description": "The HubSpot record id.",
    }
    properties = {
        "type": "object",
        "title": "Properties",
        "description": 'Property map for the record, e.g. {"email": "a@b.com"}.',
    }
    pagination_props = {
        "limit": {
            "type": "integer",
            "title": "Page size",
            "default": 100,
            "minimum": 1,
            "maximum": 250,
            "description": "How many records to fetch per request.",
        },
        "after": {
            "type": "string",
            "title": "Page cursor",
            "placeholder": "{{ $json.next_cursor }}",
            "description": "Cursor returned by the previous page. Leave empty to start at the beginning.",
        },
        "return_all": {
            "type": "boolean",
            "title": "Fetch all pages",
            "default": False,
            "description": "Follow cursors until the whole result set is retrieved.",
        },
        "max_pages": {
            "type": "integer",
            "title": "Max pages",
            "default": 10,
            "minimum": 1,
            "maximum": 100,
            "description": "Safety cap on how many pages a single run may fetch.",
        },
    }

    return {
        "search": _operation(
            "search",
            "Search Record",
            "Find records with filter groups (AND/OR), operators, sorting and cursor pagination.",
            {
                "object_type": object_type,
                "search_field": {
                    "type": "string",
                    "title": "Search property",
                    "default": "email",
                    "description": "Property to match on for a simple search, e.g. email. Ignored when Filter groups are set.",
                },
                "search_value": {
                    "type": "string",
                    "title": "Search value",
                    "description": "Value to search for, e.g. {{ $json.email }}. Not required when Filter groups are set.",
                },
                "operator": {
                    "type": "string",
                    "title": "Operator",
                    "enum": ["EQ", "NEQ", "LT", "LTE", "GT", "GTE", "CONTAINS_TOKEN", "NOT_CONTAINS_TOKEN", "HAS_PROPERTY", "NOT_HAS_PROPERTY", "IN", "NOT_IN"],
                    "default": "EQ",
                    "description": "Comparison operator for the simple search filter.",
                },
                "filter_groups": {
                    "type": "array",
                    "title": "Filter groups",
                    "default": [],
                    "description": "Advanced search: groups are ORed together, filters inside a group are ANDed.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "filters": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "property_name": {"type": "string", "title": "Property"},
                                        "operator": {"type": "string", "title": "Operator", "default": "EQ"},
                                        "value": {"title": "Value"},
                                    },
                                    "required": ["property_name", "operator", "value"],
                                },
                            },
                        },
                    },
                },
                "sort_by": {
                    "type": "string",
                    "title": "Sort by",
                    "description": "Property to sort results by, e.g. createdate or lastmodifieddate. Empty = HubSpot default.",
                },
                "sort_direction": {
                    "type": "string",
                    "title": "Sort direction",
                    "enum": ["DESCENDING", "ASCENDING"],
                    "default": "DESCENDING",
                    "description": "Sort direction.",
                },
                "result_properties": {
                    "type": "array",
                    "title": "Properties to return",
                    "items": {"type": "string"},
                    "description": "Properties included on each result. Empty = HubSpot default properties.",
                },
                "limit": pagination_props["limit"],
                "after": pagination_props["after"],
                "return_all": pagination_props["return_all"],
                "max_pages": pagination_props["max_pages"],
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["object_type"],
            {
                "type": "object",
                "properties": {
                    "found": {"type": "boolean"},
                    "record": {"type": ["object", "null"], "description": "First matched record incl. id/properties."},
                    "records": {"type": "array", "description": "Every record fetched in this run."},
                    "object_type": {"type": "string"},
                    "search_field": {"type": "string"},
                    "total": {"type": "integer"},
                    "pages_fetched": {"type": "integer"},
                    "has_more": {"type": "boolean"},
                    "next_offset": {"type": ["string", "null"], "description": "Cursor to pass to the next page."},
                    "filter_groups_count": {"type": "integer"},
                },
            },
            retryable=True,
        ),
        "recent": _operation(
            "recent",
            "Recently Created/Updated",
            "List records created or modified since a timestamp (default last 24 hours), newest first.",
            {
                "object_type": object_type,
                "change_type": {
                    "type": "string",
                    "title": "Change type",
                    "enum": ["any", "updated", "created"],
                    "default": "any",
                    "description": "any/updated sort by lastmodifieddate; created sorts by createdate.",
                },
                "since": {
                    "type": "string",
                    "title": "Since",
                    "placeholder": "2026-01-01T00:00:00Z or epoch ms",
                    "description": "ISO timestamp or epoch milliseconds/seconds. Empty = last 24 hours.",
                },
                "result_properties": {
                    "type": "array",
                    "title": "Properties to return",
                    "items": {"type": "string"},
                },
                "limit": pagination_props["limit"],
                "after": pagination_props["after"],
                "return_all": pagination_props["return_all"],
                "max_pages": pagination_props["max_pages"],
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["object_type"],
            {
                "type": "object",
                "properties": {
                    "objects": {"type": "array", "description": "Alias of records."},
                    "records": {"type": "array"},
                    "count": {"type": "integer"},
                    "total": {"type": "integer"},
                    "pages_fetched": {"type": "integer"},
                    "has_more": {"type": "boolean"},
                    "next_offset": {"type": ["string", "null"]},
                    "change_type": {"type": "string"},
                    "since_ms": {"type": "integer"},
                    "timestamp_field": {"type": "string"},
                    "success": {"type": "boolean"},
                },
            },
            retryable=True,
        ),
        "list": _operation(
            "list",
            "List Records",
            "Page through every record of an object using the v3 cursor contract.",
            {
                "object_type": object_type,
                "updated_since": UPDATED_SINCE_SCHEMA,
                "property_names": {
                    "type": "array",
                    "title": "Properties to return",
                    "items": {"type": "string"},
                    "description": "Leave empty for the object's default properties.",
                },
                "include_archived": {
                    "type": "boolean",
                    "title": "Include archived",
                    "default": False,
                    "description": "Also return archived records.",
                },
                "limit": pagination_props["limit"],
                "after": pagination_props["after"],
                "return_all": pagination_props["return_all"],
                "max_pages": pagination_props["max_pages"],
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["object_type"],
            {
                "type": "object",
                "properties": {
                    "object_type": {"type": "string"},
                    "records": {"type": "array"},
                    "count": {"type": "integer"},
                    "pages_fetched": {"type": "integer"},
                    "has_more": {"type": "boolean"},
                    "next_cursor": {"type": ["string", "null"], "description": "Cursor for the next page."},
                },
            },
            retryable=True,
        ),
        "get": _operation(
            "get",
            "Get Record",
            "Fetch a single HubSpot record by its id.",
            {"object_type": object_type, "record_id": record_id, "timeout_seconds": _TIMEOUT_PROP},
            ["object_type", "record_id"],
            {"type": "object", "properties": {"record": {"type": "object"}}},
            retryable=True,
        ),
        "create": _operation(
            "create",
            "Create Record",
            "Create a HubSpot record and return its new id.",
            {"object_type": object_type, "properties": properties, "timeout_seconds": _TIMEOUT_PROP},
            ["object_type", "properties"],
            {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "success": {"type": "boolean"},
                },
            },
            idempotency="non_idempotent",
        ),
        "update": _operation(
            "update",
            "Update Record",
            "Update properties of an existing HubSpot record.",
            {
                "object_type": object_type,
                "record_id": record_id,
                "properties": properties,
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["object_type", "record_id", "properties"],
            {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "success": {"type": "boolean"},
                },
            },
            retryable=True,
        ),
        "upsert": _operation(
            "upsert",
            "Create or Update Record",
            "Find a record by a unique property value and update it, or create it when it does not exist.",
            {
                "object_type": object_type,
                "unique_field": {
                    "type": "string",
                    "title": "Unique property",
                    "default": "email",
                    "description": "Property used to match an existing record, e.g. email, domain, or a unique custom property.",
                },
                "unique_value": {
                    "type": "string",
                    "title": "Unique value",
                    "description": "Value to match against unique_field, e.g. {{ $json.email }}.",
                },
                "properties": properties,
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["object_type", "unique_field", "unique_value", "properties"],
            {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "object_type": {"type": "string"},
                    "unique_field": {"type": "string"},
                    "unique_value": {"type": "string"},
                    "created": {"type": "boolean"},
                    "updated": {"type": "boolean"},
                    "success": {"type": "boolean"},
                    "record": {"type": ["object", "null"]},
                },
            },
            retryable=True,
            idempotency="idempotent",
        ),
        "delete": _operation(
            "delete",
            "Delete Record",
            "Delete a HubSpot record by its id. Reports the result from the actual HTTP status.",
            {"object_type": object_type, "record_id": record_id, "timeout_seconds": _TIMEOUT_PROP},
            ["object_type", "record_id"],
            {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "object_type": {"type": "string"},
                    "deleted": {"type": "boolean"},
                    "http_status": {"type": "integer"},
                },
            },
            retryable=False,
            idempotency="idempotent",
        ),
        "get_properties": _operation(
            "get_properties",
            "Get Object Properties",
            "Retrieve metadata and schema for all properties defined on a HubSpot object type.",
            {"object_type": object_type, "timeout_seconds": _TIMEOUT_PROP},
            ["object_type"],
            {
                "type": "object",
                "properties": {
                    "object_type": {"type": "string"},
                    "properties": {"type": "array", "items": {"type": "object"}},
                    "count": {"type": "integer"},
                    "success": {"type": "boolean"},
                },
            },
            retryable=True,
        ),
        "list_object_types": _operation(
            "list_object_types",
            "List Object Types",
            "Discover standard and custom CRM object types (including objects created after the connection was made).",
            {"timeout_seconds": _TIMEOUT_PROP},
            [],
            {
                "type": "object",
                "properties": {
                    "objects": {"type": "array", "items": {"type": "object"}},
                    "count": {"type": "integer"},
                    "standard_count": {"type": "integer"},
                    "custom_count": {"type": "integer"},
                    "custom_objects_available": {"type": "boolean"},
                    "custom_error": {"type": ["string", "null"]},
                },
            },
            retryable=True,
        ),
        "associate_records": _operation(
            "associate_records",
            "Associate Records",
            "Create an association link between two HubSpot CRM records.",
            {
                "from_object_type": {"type": "string", "title": "From object type", "default": "contacts"},
                "from_record_id": {"type": "string", "title": "From record ID"},
                "to_object_type": {"type": "string", "title": "To object type", "default": "companies"},
                "to_record_id": {"type": "string", "title": "To record ID"},
                "association_type_id": {"type": "string", "title": "Association type ID", "default": "1"},
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["from_object_type", "from_record_id", "to_object_type", "to_record_id"],
            {
                "type": "object",
                "properties": {
                    "from_object_type": {"type": "string"},
                    "from_record_id": {"type": "string"},
                    "to_object_type": {"type": "string"},
                    "to_record_id": {"type": "string"},
                    "association_type_id": {"type": "string"},
                    "success": {"type": "boolean"},
                },
            },
            retryable=True,
        ),
        "get_owner": _operation(
            "get_owner",
            "Get Owner",
            "Fetch a HubSpot owner (user) by id.",
            {"owner_id": {"type": "string", "title": "Owner ID"}, "timeout_seconds": _TIMEOUT_PROP},
            ["owner_id"],
            {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "email": {"type": "string"},
                    "first_name": {"type": "string"},
                    "last_name": {"type": "string"},
                    "teams": {"type": "array", "items": {"type": "string"}},
                },
            },
            retryable=True,
        ),
        "list_owners": _operation(
            "list_owners",
            "List Owners",
            "List HubSpot owners (users) available for assignment.",
            {"limit": {"type": "integer", "title": "Limit", "default": 100}, "timeout_seconds": _TIMEOUT_PROP},
            [],
            {"type": "object", "properties": {"owners": {"type": "array"}, "count": {"type": "integer"}}},
            retryable=True,
        ),
        "list_pipelines": _operation(
            "list_pipelines",
            "List Pipelines",
            "List deal or ticket pipelines and their stages.",
            {
                "object_type": {"type": "string", "title": "Object type", "enum": ["deals", "tickets"], "default": "deals"},
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["object_type"],
            {
                "type": "object",
                "properties": {
                    "object_type": {"type": "string"},
                    "pipelines": {"type": "array", "items": {"type": "object"}},
                    "count": {"type": "integer"},
                },
            },
            retryable=True,
        ),
        "list_contact_lists": _operation(
            "list_contact_lists",
            "List Contact Lists",
            "List HubSpot contact lists (static and active) for the connected account.",
            {
                "limit": {
                    "type": "integer",
                    "title": "Limit",
                    "default": 250,
                    "minimum": 1,
                    "maximum": 250,
                },
                "timeout_seconds": _TIMEOUT_PROP,
            },
            [],
            {
                "type": "object",
                "properties": {
                    "lists": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string"},
                                "name": {"type": "string"},
                                "size": {"type": "integer"},
                            },
                        },
                    },
                    "count": {"type": "integer"},
                    "success": {"type": "boolean"},
                },
            },
            retryable=True,
        ),
        "add_to_list": _operation(
            "add_to_list",
            "Add Contact to List",
            "Add a contact (by email or numeric contact id) to a HubSpot list.",
            {
                "list_id": {"type": "string", "title": "List ID", "description": "HubSpot list id (from the list URL or the List Contact Lists operation)."},
                "email": {"type": "string", "title": "Contact email", "description": "Contact email to add."},
                "record_id": {"type": "string", "title": "Contact ID", "description": "Numeric contact/vid id (alternative to email)."},
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["list_id"],
            {
                "type": "object",
                "properties": {
                    "success": {"type": "boolean"},
                    "list_id": {"type": "string"},
                    "email": {"type": ["string", "null"]},
                    "record_id": {"type": "string"},
                    "http_status": {"type": "integer"},
                    "added": {"type": "array", "items": {"type": "string"}},
                    "missing": {"type": "array"},
                },
            },
            retryable=False,
            idempotency="idempotent",
        ),
        "remove_from_list": _operation(
            "remove_from_list",
            "Remove Contact from List",
            "Remove a contact from a HubSpot list by contact id (or email, resolved automatically).",
            {
                "list_id": {"type": "string", "title": "List ID", "description": "HubSpot list id."},
                "record_id": {"type": "string", "title": "Contact ID", "description": "Numeric contact/vid id."},
                "email": {"type": "string", "title": "Contact email", "description": "Optional email used to resolve the contact id when record_id is empty."},
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["list_id"],
            {
                "type": "object",
                "properties": {
                    "success": {"type": "boolean"},
                    "list_id": {"type": "string"},
                    "email": {"type": ["string", "null"]},
                    "record_id": {"type": "string"},
                    "http_status": {"type": "integer"},
                    "removed": {"type": "array", "items": {"type": "string"}},
                    "missing": {"type": "array"},
                },
            },
            retryable=False,
            idempotency="idempotent",
        ),
        "create_engagement": _operation(
            "create_engagement",
            "Create Engagement",
            "Log a note, task, call, email, or meeting activity and optionally associate it with CRM records.",
            {
                "engagement_type": {
                    "type": "string",
                    "title": "Type",
                    "enum": ["note", "task", "call", "email", "meeting"],
                    "default": "note",
                },
                "title": {"type": "string", "title": "Title / Subject", "description": "Activity subject/title."},
                "body": {"type": "string", "title": "Body / Notes"},
                "engagement_status": {"type": "string", "title": "Status", "description": "Optional status (e.g. NOT_STARTED, COMPLETED)."},
                "timestamp": {"type": "string", "title": "Timestamp", "placeholder": "ISO-8601 or epoch ms; empty = now"},
                "duration_ms": {"type": "integer", "title": "Duration (ms)", "default": 0, "minimum": 0},
                "to_object_type": {"type": "string", "title": "Associate with object type", "description": "Optional object type to link (contacts, companies, deals, tickets)."},
                "to_record_id": {"type": "string", "title": "Associate with record ID"},
                "associations": {
                    "type": "array",
                    "title": "Associations",
                    "default": [],
                    "items": {
                        "type": "object",
                        "properties": {
                            "object_type": {"type": "string"},
                            "record_id": {"type": "string"},
                        },
                        "required": ["object_type", "record_id"],
                    },
                    "description": "Additional associations: [{object_type, record_id}].",
                },
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["engagement_type"],
            {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "object_type": {"type": "string"},
                    "engagement_type": {"type": "string"},
                    "record": {"type": ["object", "null"]},
                    "associations": {"type": "array"},
                    "success": {"type": "boolean"},
                },
            },
            retryable=False,
            idempotency="non_idempotent",
        ),
        "get_engagement": _operation(
            "get_engagement",
            "Get Engagement",
            "Fetch a single note, task, call, email, or meeting by id.",
            {
                "engagement_type": {"type": "string", "title": "Type", "enum": ["note", "task", "call", "email", "meeting"], "default": "note"},
                "record_id": {"type": "string", "title": "Engagement ID"},
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["engagement_type", "record_id"],
            {
                "type": "object",
                "properties": {
                    "record": {"type": "object"},
                    "id": {"type": "string"},
                    "engagement_type": {"type": "string"},
                    "object_type": {"type": "string"},
                    "success": {"type": "boolean"},
                },
            },
            retryable=True,
        ),
        "list_engagements": _operation(
            "list_engagements",
            "List Engagements",
            "Page through notes, tasks, calls, emails, or meetings.",
            {
                "engagement_type": {"type": "string", "title": "Type", "enum": ["note", "task", "call", "email", "meeting"], "default": "note"},
                "result_properties": {"type": "array", "title": "Properties to return", "items": {"type": "string"}},
                "limit": pagination_props["limit"],
                "after": pagination_props["after"],
                "return_all": pagination_props["return_all"],
                "max_pages": pagination_props["max_pages"],
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["engagement_type"],
            {
                "type": "object",
                "properties": {
                    "engagement_type": {"type": "string"},
                    "object_type": {"type": "string"},
                    "records": {"type": "array"},
                    "count": {"type": "integer"},
                    "pages_fetched": {"type": "integer"},
                    "has_more": {"type": "boolean"},
                    "next_cursor": {"type": ["string", "null"]},
                    "success": {"type": "boolean"},
                },
            },
            retryable=True,
        ),
        "delete_engagement": _operation(
            "delete_engagement",
            "Delete Engagement",
            "Delete a note, task, call, email, or meeting by id.",
            {
                "engagement_type": {"type": "string", "title": "Type", "enum": ["note", "task", "call", "email", "meeting"], "default": "note"},
                "record_id": {"type": "string", "title": "Engagement ID"},
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["engagement_type", "record_id"],
            {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "engagement_type": {"type": "string"},
                    "object_type": {"type": "string"},
                    "deleted": {"type": "boolean"},
                    "http_status": {"type": "integer"},
                    "success": {"type": "boolean"},
                },
            },
            retryable=False,
            idempotency="idempotent",
        ),
        "get_form_fields": _operation(
            "get_form_fields",
            "Get Form Fields",
            "Get a HubSpot form definition and its field list for mapping.",
            {
                "form_id": {"type": "string", "title": "Form ID", "description": "HubSpot form GUID (from the form URL or editor)."},
                "archived": {"type": "boolean", "title": "Include archived form", "default": False},
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["form_id"],
            {
                "type": "object",
                "properties": {
                    "success": {"type": "boolean"},
                    "form_id": {"type": "string"},
                    "name": {"type": "string"},
                    "form_type": {"type": "string"},
                    "archived": {"type": "boolean"},
                    "fields": {"type": "array", "items": {"type": "object"}},
                    "count": {"type": "integer"},
                    "form": {"type": "object"},
                },
            },
            retryable=True,
            idempotency="idempotent",
        ),
        "submit_form": _operation(
            "submit_form",
            "Submit Form",
            "Submit data to a HubSpot form through the authenticated secure submissions endpoint.",
            {
                "form_id": {"type": "string", "title": "Form ID", "description": "HubSpot form GUID."},
                "portal_id": {
                    "type": "string",
                    "title": "Portal ID",
                    "description": "Numeric HubSpot portal id; optional for OAuth credentials that store hub_id.",
                },
                "form_fields": {
                    "type": "object",
                    "title": "Form fields",
                    "description": "Map form field names to values, or pass a list of {name, value, objectTypeId?} objects.",
                    "additionalProperties": True,
                },
                "form_context": {
                    "type": "object",
                    "title": "Submission context",
                    "description": "Optional HubSpot context (hutk, pageUri, pageName, ipAddress, ...).",
                    "default": {},
                },
                "legal_consent_options": {
                    "type": "object",
                    "title": "Legal consent options",
                    "description": "Optional HubSpot legalConsentOptions object for consent-enabled forms.",
                    "default": {},
                },
                "submitted_at": {
                    "type": "string",
                    "title": "Submitted at",
                    "description": "Optional ISO-8601 or epoch ms timestamp to submit for.",
                },
                "skip_validation": {
                    "type": "boolean",
                    "title": "Skip validation (legacy)",
                    "default": False,
                },
                "timeout_seconds": _TIMEOUT_PROP,
            },
            ["form_id", "form_fields"],
            {
                "type": "object",
                "properties": {
                    "success": {"type": "boolean"},
                    "form_id": {"type": "string"},
                    "portal_id": {"type": "string"},
                    "http_status": {"type": "integer"},
                    "inline_message": {"type": ["string", "null"]},
                    "redirect_uri": {"type": ["string", "null"]},
                    "response": {"type": "object"},
                },
            },
            retryable=False,
            idempotency="non_idempotent",
        ),
    }


def _hubspot_credential_type() -> dict[str, CredentialTypeV1]:
    """Credential type definitions for HubSpot actions and webhook triggers."""
    return {
        "hubspot": CredentialTypeV1(
            type_key="hubspot",
            display_name="HubSpot",
            description=(
                "HubSpot CRM connection. Prefer 'Connect HubSpot' in the UI: the end user "
                "authorizes with their own account and the refresh token is stored encrypted. "
                "A private-app token is supported for simple setups."
            ),
            secret_fields=["refresh_token", "private_token"],
            validation_schema={
                "type": "object",
                "properties": {
                    "hub_id": {"type": "string", "title": "Portal id (display)"},
                    "user": {"type": "string", "title": "Authorizing user (display)"},
                    "refresh_token": {"type": "string", "title": "Refresh Token ('Connect HubSpot')"},
                    "private_token": {"type": "string", "title": "Private-app token"},
                    "oauth": {"type": "boolean", "title": "OAuth-connected", "default": False},
                },
            },
            encryption_required=True,
        ),
        "hubspot_developer": CredentialTypeV1(
            type_key="hubspot_developer",
            display_name="HubSpot Developer App",
            description=(
                "HubSpot developer app credentials (app ID, Developer API key, client secret) "
                "for automatic webhook subscription registration."
            ),
            secret_fields=["api_key", "client_secret"],
            validation_schema={
                "type": "object",
                "properties": {
                    "app_id": {"type": "string", "title": "Developer App ID", "description": "Numeric HubSpot developer app ID."},
                    "api_key": {"type": "string", "title": "Developer API key", "description": "HubSpot Developer API key for Webhooks v3 management."},
                    "client_secret": {"type": "string", "title": "App client secret", "description": "Used to verify X-HubSpot-Signature-v3 deliveries."},
                },
                "required": ["app_id", "api_key", "client_secret"],
            },
            encryption_required=True,
        ),
    }


def _hubspot_trigger() -> ConnectorTriggerV1:
    return ConnectorTriggerV1(
        connector_key=HUBSPOT_CONNECTOR_KEY,
        connector_version=HUBSPOT_CONNECTOR_VERSION,
        trigger_key="webhook",
        trigger_version="1.0.0",
        trigger_type="webhook",
        configuration_schema={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "title": "Webhook path suffix",
                    "description": "Public path segment under /api/webhooks/ (auto-registration generates a secure path).",
                },
                "events": {
                    "type": "array",
                    "title": "HubSpot events",
                    "items": {"type": "string"},
                    "description": (
                        "HubSpot webhook event types to subscribe to (e.g. contact.creation, "
                        "company.propertyChange:lifecyclestage, deal.creation, ticket.creation, "
                        "conversation.newMessage). Property-change events use eventType:propertyName."
                    ),
                },
                "max_concurrent_requests": {
                    "type": "integer",
                    "title": "Max concurrent requests",
                    "default": 10,
                    "minimum": 6,
                    "maximum": 100,
                    "description": "HubSpot webhook subscription throttling limit.",
                },
                "secret": {
                    "type": "string",
                    "title": "Signing secret (optional)",
                    "description": "Manual verification secret for X-HubSpot-Signature-v3 when not using registered developer-app webhooks.",
                },
            },
            "required": ["path"],
        },
        credential_require="hubspot_developer",
        node_types=["hubspot_trigger"],
    )


def build_hubspot_definition() -> ConnectorDefinitionV1:
    """Build the HubSpot connector definition (version 1.1.0)."""
    return ConnectorDefinitionV1(
        connector_key=HUBSPOT_CONNECTOR_KEY,
        display_name="HubSpot",
        description="HubSpot connector: search, list, get, create, update, upsert and delete records across standard and custom objects via CRM v3, plus Forms API field discovery and secure form submissions, cursor pagination, and native signed-webhook triggers.",
        category="crm",
        connector_version=HUBSPOT_CONNECTOR_VERSION,
        lifecycle_status=ConnectorLifecycle.STABLE.value,
        operations=_hubspot_operations(),
        triggers={"webhook": _hubspot_trigger()},
        credential_types=_hubspot_credential_type(),
        metadata={
            "initial_operations": [
                "search", "recent", "list", "get", "create", "update", "upsert", "delete",
                "get_properties", "list_object_types", "associate_records",
                "get_owner", "list_owners", "list_pipelines",
                "add_to_list", "remove_from_list", "list_contact_lists",
                "create_engagement", "get_engagement", "list_engagements", "delete_engagement",
                "get_form_fields", "submit_form",
            ],
            "pagination": {"strategy": "cursor", "params": ["limit", "after", "return_all", "max_pages"]},
            "auth": "OAuth2 authorization-code (Connect HubSpot), service/private-app token; developer app credentials for webhook auto-registration",
            "event_triggers": (
                "Native HubSpot webhook trigger (X-HubSpot-Signature-v3 verification) with optional "
                "developer-app subscription registration for contact/company/deal/ticket/conversation events."
            ),
        },
        icon="hubspot",
    )

