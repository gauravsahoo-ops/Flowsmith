"""Native Google OAuth2 connectors for catalog conversion batch 32.

Every vendor here uses the fixed Google token endpoint
(``https://oauth2.googleapis.com/token``), OAuth2 refresh tokens, and a fixed
Google API host. Operation paths are explicit; no connector accepts an
arbitrary ``endpoint_url`` or a caller-supplied token URL.

Google keys that need service-account credentials, API keys, resumable media
uploads, or trigger infrastructure remain catalog-only and are listed in
:data:`UNSUPPORTED_BATCH32_KEYS` with the concrete blocker.
"""

from __future__ import annotations

from app.connectors import ConnectorDefinitionV1
from app.connectors.google_native import (
    GOOGLE_CREDENTIAL_FIELDS,
    GOOGLE_SECRET_FIELDS,
    GoogleNativeConnector,
    GoogleOperation,
    GoogleSpec,
    build_google_connectors,
)
from app.connectors.google_analytics import (
    ga4_property_field,
    ga4_realtime_field_schemas,
    ga4_report_field_schemas,
)


BATCH32_CATALOG_KEYS = frozenset({
    "g_suite_admin",
    "google_ads",
    "google_analytics",
    "google_business_profile",
    "google_chat",
    "google_cloud_storage",
    "google_contacts",
    "google_slides",
    "google_tasks",
})

# Alias matching the naming used by earlier catalog-conversion batches.
BATCH32_KEYS = BATCH32_CATALOG_KEYS

_ADS_CREDENTIAL_FIELDS = GOOGLE_CREDENTIAL_FIELDS + (
    "developer_token",
    "login_customer_id",
)
_ADS_SECRET_FIELDS = GOOGLE_SECRET_FIELDS + ("developer_token",)


VENDOR_SPECS: dict[str, GoogleSpec] = {
    "g_suite_admin": GoogleSpec(
        key="g_suite_admin",
        display_name="Google Workspace Admin",
        description="Google Workspace Directory users and groups.",
        category="productivity",
        base_url="https://admin.googleapis.com/admin/directory/v1",
        operations={
            "list_users": GoogleOperation(
                "list_users", "List Users", "GET", "/users",
                ("customer",),
                description=(
                    "List directory users; customer is required (use "
                    "my_customer or a customer ID). Pass domain, query, or "
                    "maxResults as params."
                ),
            ),
            "get_user": GoogleOperation(
                "get_user", "Get User", "GET", "/users/{user_key}",
                ("user_key",),
                description="Get a directory user by primary email or user ID.",
            ),
            "list_groups": GoogleOperation(
                "list_groups", "List Groups", "GET", "/groups",
                ("customer",),
                description=(
                    "List directory groups; customer is required (use "
                    "my_customer or a customer ID). Pass domain or query as "
                    "params."
                ),
            ),
        },
    ),
    "google_ads": GoogleSpec(
        key="google_ads",
        display_name="Google Ads",
        description=(
            "Google Ads accessible customers and GAQL queries. API access "
            "is governed by the Google Cloud project that owns the OAuth "
            "client; the legacy developer-token header is optional."
        ),
        category="marketing",
        base_url="https://googleads.googleapis.com/v26",
        credential_fields=_ADS_CREDENTIAL_FIELDS,
        secret_fields=_ADS_SECRET_FIELDS,
        # Google Ads developer tokens were sunset on 2026-09-09. New
        # integrations only need OAuth credentials; keep developer_token as
        # an optional legacy field so existing workflows keep working.
        optional_headers=(
            ("developer-token", "{developer_token}"),
            ("login-customer-id", "{login_customer_id}"),
        ),
        operations={
            "list_accessible_customers": GoogleOperation(
                "list_accessible_customers", "List Accessible Customers", "GET",
                "/customers:listAccessibleCustomers",
                description="List customer resource names visible to the token.",
            ),
            "search": GoogleOperation(
                "search", "Search", "POST",
                "/customers/{customer_id}/googleAds:search",
                ("customer_id",),
                description=(
                    "Run a Google Ads Query Language query; provide body.query."
                ),
            ),
            "search_stream": GoogleOperation(
                "search_stream", "Search Stream", "POST",
                "/customers/{customer_id}/googleAds:searchStream",
                ("customer_id",),
                description=(
                    "Run a streaming GAQL query; provide body.query."
                ),
            ),
        },
    ),
    "google_analytics": GoogleSpec(
        key="google_analytics",
        display_name="Google Analytics",
        description=(
            "Google Analytics 4 Data API reports, realtime reports, pivot "
            "reports, batch reports, compatibility checks, and metadata."
        ),
        category="analytics",
        base_url="https://analyticsdata.googleapis.com/v1beta",
        operations={
            "run_report": GoogleOperation(
                "run_report", "Run Report", "POST",
                "/properties/{property_id}:runReport",
                ("property_id",),
                description=(
                    "Run a GA4 report using guided date/metric/dimension/filter/"
                    "order fields or a raw request body."
                ),
                extra_properties={
                    **ga4_property_field(),
                    **ga4_report_field_schemas(),
                },
            ),
            "run_realtime_report": GoogleOperation(
                "run_realtime_report", "Run Realtime Report", "POST",
                "/properties/{property_id}:runRealtimeReport",
                ("property_id",),
                description=(
                    "Run a GA4 realtime report with guided metrics, dimensions, "
                    "filters, ordering, and auto-pagination fields."
                ),
                extra_properties={
                    **ga4_property_field(),
                    **ga4_realtime_field_schemas(),
                },
            ),
            "run_pivot_report": GoogleOperation(
                "run_pivot_report", "Run Pivot Report", "POST",
                "/properties/{property_id}:runPivotReport",
                ("property_id",),
                description=(
                    "Run a GA4 pivot report; provide dateRanges, metrics, "
                    "dimensions, and pivots in body."
                ),
                extra_properties=ga4_property_field(),
            ),
            "batch_run_reports": GoogleOperation(
                "batch_run_reports", "Batch Run Reports", "POST",
                "/properties/{property_id}:batchRunReports",
                ("property_id",),
                description=(
                    "Run up to five GA4 reports in one request; provide "
                    "requests in body."
                ),
                extra_properties=ga4_property_field(),
            ),
            "check_compatibility": GoogleOperation(
                "check_compatibility", "Check Compatibility", "POST",
                "/properties/{property_id}:checkCompatibility",
                ("property_id",),
                description=(
                    "Check whether requested GA4 dimensions and metrics are "
                    "compatible before running a report."
                ),
                extra_properties=ga4_property_field(),
            ),
            "get_metadata": GoogleOperation(
                "get_metadata", "Get Metadata", "GET",
                "/properties/{property_id}/metadata",
                ("property_id",),
                description="List dimensions and metrics for a GA4 property.",
                extra_properties=ga4_property_field(),
            ),
        },
    ),
    "google_business_profile": GoogleSpec(
        key="google_business_profile",
        display_name="Google Business Profile",
        description="Google Business Profile locations.",
        category="marketing",
        base_url="https://mybusinessbusinessinformation.googleapis.com/v1",
        operations={
            "list_locations": GoogleOperation(
                "list_locations", "List Locations", "GET",
                "/accounts/{account_id}/locations",
                ("account_id", "readMask"),
                description=(
                    "List locations for an account; readMask is required by "
                    "Google. Pass pageSize or pageToken as params."
                ),
            ),
            "get_location": GoogleOperation(
                "get_location", "Get Location", "GET",
                "/locations/{location_id}",
                ("location_id", "readMask"),
                description="Get a location; readMask is required by Google.",
            ),
        },
    ),
    "google_chat": GoogleSpec(
        key="google_chat",
        display_name="Google Chat",
        description="Google Chat spaces and messages.",
        category="communication",
        base_url="https://chat.googleapis.com/v1",
        operations={
            "list_spaces": GoogleOperation(
                "list_spaces", "List Spaces", "GET", "/spaces",
                description="List spaces; pass pageSize or filter as params.",
            ),
            "get_space": GoogleOperation(
                "get_space", "Get Space", "GET", "/spaces/{space_id}",
                ("space_id",),
            ),
            "send_message": GoogleOperation(
                "send_message", "Send Message", "POST",
                "/spaces/{space_id}/messages",
                ("space_id",),
                retryable=False,
                idempotency="non_idempotent",
                description="Send a message; provide body.text or body.card.",
            ),
        },
    ),
    "google_contacts": GoogleSpec(
        key="google_contacts",
        display_name="Google Contacts",
        description="Google People API contacts and profiles.",
        category="crm",
        base_url="https://people.googleapis.com/v1",
        operations={
            "list_connections": GoogleOperation(
                "list_connections", "List Connections", "GET",
                "/people/me/connections",
                ("personFields",),
                description=(
                    "List the authenticated user's contacts; personFields is "
                    "required by Google."
                ),
            ),
            "get_person": GoogleOperation(
                "get_person", "Get Person", "GET", "/people/{person_id}",
                ("person_id", "personFields"),
                description="Get a person by ID; personFields is required.",
            ),
            "search_contacts": GoogleOperation(
                "search_contacts", "Search Contacts", "GET",
                "/people:searchContacts",
                ("query", "readMask"),
                description=(
                    "Search contacts; query and readMask are required by Google."
                ),
            ),
        },
    ),
    "google_slides": GoogleSpec(
        key="google_slides",
        display_name="Google Slides",
        description="Google Slides presentations and batch updates.",
        category="productivity",
        base_url="https://slides.googleapis.com/v1",
        operations={
            "get_presentation": GoogleOperation(
                "get_presentation", "Get Presentation", "GET",
                "/presentations/{presentation_id}",
                ("presentation_id",),
            ),
            "create_presentation": GoogleOperation(
                "create_presentation", "Create Presentation", "POST",
                "/presentations",
                retryable=False,
                idempotency="non_idempotent",
                description="Create a presentation; provide body.title.",
            ),
            "batch_update_presentation": GoogleOperation(
                "batch_update_presentation", "Batch Update Presentation", "POST",
                "/presentations/{presentation_id}:batchUpdate",
                ("presentation_id",),
                retryable=False,
                idempotency="non_idempotent",
                description="Apply updates; provide body.requests as an array.",
            ),
        },
    ),
    "google_tasks": GoogleSpec(
        key="google_tasks",
        display_name="Google Tasks",
        description="Google Tasks task lists and tasks.",
        category="productivity",
        base_url="https://tasks.googleapis.com/tasks/v1",
        operations={
            "list_tasklists": GoogleOperation(
                "list_tasklists", "List Task Lists", "GET", "/users/@me/lists",
                description="List the authenticated user's task lists.",
            ),
            "list_tasks": GoogleOperation(
                "list_tasks", "List Tasks", "GET",
                "/lists/{tasklist_id}/tasks",
                ("tasklist_id",),
                description=(
                    "List tasks; pass showCompleted, dueMin, or maxResults "
                    "as params."
                ),
            ),
            "create_task": GoogleOperation(
                "create_task", "Create Task", "POST",
                "/lists/{tasklist_id}/tasks",
                ("tasklist_id",),
                retryable=False,
                idempotency="non_idempotent",
                description="Create a task; provide body.title.",
            ),
            "patch_task": GoogleOperation(
                "patch_task", "Patch Task", "PATCH",
                "/lists/{tasklist_id}/tasks/{task_id}",
                ("tasklist_id", "task_id"),
                description="Patch a task; provide changed fields in body.",
            ),
        },
    ),
    "google_cloud_storage": GoogleSpec(
        key="google_cloud_storage",
        display_name="Google Cloud Storage",
        description="Google Cloud Storage buckets and object metadata.",
        category="storage",
        base_url="https://storage.googleapis.com/storage/v1",
        operations={
            "list_buckets": GoogleOperation(
                "list_buckets", "List Buckets", "GET", "/b",
                ("project",),
                description="List buckets; project is required as a param.",
            ),
            "list_objects": GoogleOperation(
                "list_objects", "List Objects", "GET", "/b/{bucket}/o",
                ("bucket",),
                description=(
                    "List object metadata; pass prefix, delimiter, or "
                    "maxResults as params."
                ),
            ),
            "get_object": GoogleOperation(
                "get_object", "Get Object Metadata", "GET",
                "/b/{bucket}/o/{object}",
                ("bucket", "object"),
                encoded_path_params=("object",),
                description=(
                    "Get object metadata by name; object may contain slashes."
                ),
            ),
        },
    ),
}


UNSUPPORTED_BATCH32_KEYS: dict[str, str] = {
    "google_books": (
        "Google Books shelf/volume workflows need additional OAuth scopes and "
        "multi-step shelf operations beyond this fixed-host JSON batch."
    ),
    "google_translate": (
        "Google Cloud Translation uses API-key or service-account "
        "authentication, not OAuth2 refresh tokens."
    ),
    "google_cloud_natural_language": (
        "Cloud Natural Language requires service-account credentials; OAuth2 "
        "refresh tokens alone are not supported."
    ),
    "google_firebase_cloud_firestore": (
        "Firestore access is project/database scoped and uses service-account "
        "or Firebase authentication, not Google OAuth2 refresh tokens."
    ),
    "google_firebase_realtime_database": (
        "Realtime Database uses Firebase auth or service-account credentials, "
        "not Google OAuth2 refresh tokens."
    ),
    "google_perspective": (
        "Perspective API uses an API key, not OAuth2 refresh tokens."
    ),
    "you_tube": (
        "YouTube Data API writes require OAuth2 plus resumable binary uploads; "
        "deferred to a dedicated media workstream."
    ),
    "google_business_profile_trigger": (
        "Trigger integration; requires polling/webhook lifecycle rather than "
        "a JSON action operation."
    ),
}


def build_batch32_connectors() -> list[
    tuple[GoogleNativeConnector, ConnectorDefinitionV1]
]:
    """Build connector/definition pairs for batch 32."""
    return build_google_connectors(VENDOR_SPECS)


__all__ = [
    "BATCH32_CATALOG_KEYS",
    "BATCH32_KEYS",
    "UNSUPPORTED_BATCH32_KEYS",
    "VENDOR_SPECS",
    "build_batch32_connectors",
]
