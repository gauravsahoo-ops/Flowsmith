"""Native OAuth2 connectors for catalog conversion batch 34.

Vendors already covered by batch 27 (Help Scout, Keap, Microsoft To Do, and
QuickBooks) are intentionally not duplicated here. Each vendor below has a
published, fixed token endpoint and an explicit small operation map; no
operation accepts an arbitrary ``endpoint_url``.

Tenant-host vendors (HaloPSA and Venafi TLS Protect Datacenter) take only a
validated DNS host in credentials, never a full URL. Fixed-host vendors embed
the host in the spec.
"""

from __future__ import annotations

from app.connectors import ConnectorDefinitionV1
from app.connectors.oauth2_rest import OAuth2Operation
from app.connectors.oauth2_rest_batch2 import (
    OAuth2Batch2Spec,
    OAuth2RESTBatch2Connector,
    build_oauth2_batch2_connectors,
)


BATCH34_CATALOG_KEYS = frozenset({
    "bitwarden",
    "facebook_graph_api",
    "halo_p_s_a",
    "high_level",
    "linkedin_ads",
    "meta_ads",
    "pay_pal",
    "venafi_tls_protect_datacenter",
})

# Alias matching the naming used by earlier catalog-conversion batches.
BATCH34_KEYS = BATCH34_CATALOG_KEYS

_OAUTH2_FIELDS = (
    "client_id",
    "client_secret",
    "refresh_token",
    "access_token",
    "expires_at",
)
_OAUTH2_SECRETS = ("client_secret", "refresh_token", "access_token")

_CLIENT_CREDENTIAL_FIELDS = (
    "client_id",
    "client_secret",
    "access_token",
    "expires_at",
)
_CLIENT_CREDENTIAL_SECRETS = ("client_secret", "access_token")


VENDOR_SPECS: dict[str, OAuth2Batch2Spec] = {
    "facebook_graph_api": OAuth2Batch2Spec(
        key="facebook_graph_api",
        display_name="Facebook Graph API",
        description=(
            "Facebook Graph API user and Page operations using a long-lived "
            "user access token exchanged from a short-lived token."
        ),
        category="social",
        base_url="https://graph.facebook.com/v20.0",
        token_url="https://graph.facebook.com/v20.0/oauth/access_token",
        grant_type="fb_exchange_token",
        credential_fields=(
            "app_id",
            "app_secret",
            "access_token",
            "expires_at",
            "static_token",
        ),
        secret_fields=("app_secret", "access_token"),
        required_credential_fields=("app_id", "app_secret", "access_token"),
        operations={
            "get_me": OAuth2Operation(
                "get_me", "Get Current User", "GET", "/me",
                description="Get the token owner; pass fields as params.",
            ),
            "list_pages": OAuth2Operation(
                "list_pages", "List Pages", "GET", "/me/accounts",
                description="List Pages the user manages.",
            ),
            "get_page": OAuth2Operation(
                "get_page", "Get Page", "GET", "/{page_id}",
                ("page_id",),
                description="Get a Page; pass fields as params.",
            ),
            "list_page_posts": OAuth2Operation(
                "list_page_posts", "List Page Posts", "GET",
                "/{page_id}/posts", ("page_id",),
            ),
        },
    ),
    "meta_ads": OAuth2Batch2Spec(
        key="meta_ads",
        display_name="Meta Lead Ads",
        description=(
            "Meta (Facebook/Instagram) Lead Ads forms and lead retrieval via "
            "the Graph API. Read-only; requires a Page access token with "
            "leads_retrieval. Use the Facebook Lead Ads Trigger for real-time "
            "webhooks or a Schedule trigger to poll new leads."
        ),
        category="marketing",
        base_url="https://graph.facebook.com/v20.0",
        token_url="https://graph.facebook.com/v20.0/oauth/access_token",
        grant_type="fb_exchange_token",
        credential_fields=(
            "app_id",
            "app_secret",
            "access_token",
            "expires_at",
            "static_token",
        ),
        secret_fields=("app_secret", "access_token"),
        required_credential_fields=("access_token",),
        operations={
            "list_pages": OAuth2Operation(
                "list_pages", "List Managed Pages", "GET", "/me/accounts",
                description=(
                    "List Pages the token user manages; use the Page id for "
                    "the lead-form operations."
                ),
            ),
            "get_page": OAuth2Operation(
                "get_page", "Get Page", "GET", "/{page_id}", ("page_id",),
                description="Get a Page; pass fields as params.",
            ),
            "list_page_posts": OAuth2Operation(
                "list_page_posts", "List Page Posts", "GET", "/{page_id}/posts", ("page_id",),
                description="List posts published by a Page.",
            ),
            "list_leadgen_forms": OAuth2Operation(
                "list_leadgen_forms", "List Lead Forms", "GET",
                "/{page_id}/leadgen_forms", ("page_id",),
                description=(
                    "List lead-gen forms for a Page; pass limit/after and "
                    "fields as params."
                ),
            ),
            "get_leadgen_form": OAuth2Operation(
                "get_leadgen_form", "Get Lead Form", "GET",
                "/{form_id}", ("form_id",),
                description=(
                    "Get one lead-gen form, including its questions and "
                    "privacy-policy URL; pass fields as params."
                ),
            ),
            "list_leads": OAuth2Operation(
                "list_leads", "List Leads", "GET",
                "/{form_id}/leads", ("form_id",),
                description=(
                    "List leads submitted to a form. Pass since/until/limit/"
                    "after as params; poll with a stored cursor for new leads."
                ),
            ),
            "get_lead": OAuth2Operation(
                "get_lead", "Get Lead", "GET",
                "/{lead_id}", ("lead_id",),
                description=(
                    "Get one lead by id, including field_data, form_id, "
                    "ad_id, adset_id, campaign_id, and created_time."
                ),
            ),
        },
    ),
    "linkedin_ads": OAuth2Batch2Spec(
        key="linkedin_ads",
        display_name="LinkedIn Ads",
        description=(
            "Read-only LinkedIn Advertising and Lead Sync API operations: "
            "ad accounts, campaigns, campaign groups, analytics, lead forms, "
            "and lead form responses. Requires Marketing Developer Platform "
            "access; lead responses need the separate Lead Sync program."
        ),
        category="marketing",
        base_url="https://api.linkedin.com/rest",
        token_url="https://www.linkedin.com/oauth/v2/accessToken",
        grant_type="refresh_token",
        credential_fields=(
            "access_token",
            "client_id",
            "client_secret",
            "refresh_token",
            "expires_at",
        ),
        secret_fields=("access_token", "client_secret", "refresh_token"),
        required_credential_fields=("access_token",),
        extra_headers=(
            ("LinkedIn-Version", "202601"),
            ("X-Restli-Protocol-Version", "2.0.0"),
        ),
        operations={
            "list_ad_accounts": OAuth2Operation(
                "list_ad_accounts", "List Ad Accounts", "GET", "/adAccounts",
                static_query=(("q", "search"),),
                description="Search ad accounts; pass search, pageSize, or start as params.",
            ),
            "get_ad_account": OAuth2Operation(
                "get_ad_account", "Get Ad Account", "GET",
                "/adAccounts/{ad_account_id}", ("ad_account_id",),
            ),
            "list_campaigns": OAuth2Operation(
                "list_campaigns", "List Campaigns", "GET",
                "/adAccounts/{ad_account_id}/adCampaigns", ("ad_account_id",),
                static_query=(("q", "search"),),
                description="Search campaigns for an ad account; pass search/pageSize/start.",
            ),
            "get_campaign": OAuth2Operation(
                "get_campaign", "Get Campaign", "GET",
                "/adAccounts/{ad_account_id}/adCampaigns/{campaign_id}",
                ("ad_account_id", "campaign_id"),
            ),
            "list_campaign_groups": OAuth2Operation(
                "list_campaign_groups", "List Campaign Groups", "GET",
                "/adAccounts/{ad_account_id}/adCampaignGroups",
                ("ad_account_id",),
                static_query=(("q", "search"),),
                description="Search campaign groups; pass search/pageSize/start.",
            ),
            "get_campaign_group": OAuth2Operation(
                "get_campaign_group", "Get Campaign Group", "GET",
                "/adAccounts/{ad_account_id}/adCampaignGroups/{campaign_group_id}",
                ("ad_account_id", "campaign_group_id"),
            ),
            "get_ad_analytics": OAuth2Operation(
                "get_ad_analytics", "Get Ad Analytics", "GET", "/adAnalytics",
                static_query=(("q", "analytics"),),
                description=(
                    "Read campaign analytics; pass dateRange, accounts, fields, "
                    "timeGranularity, and optional pivots as params."
                ),
            ),
            "list_lead_forms": OAuth2Operation(
                "list_lead_forms", "List Lead Forms", "GET", "/leadForms",
                static_query=(("q", "owner"),),
                description=(
                    "Find lead forms by owner; pass owner (sponsoredAccount or "
                    "organization URN), count, and start as params."
                ),
            ),
            "get_lead_form": OAuth2Operation(
                "get_lead_form", "Get Lead Form", "GET",
                "/leadForms/{lead_form_id}", ("lead_form_id",),
            ),
            "list_lead_form_responses": OAuth2Operation(
                "list_lead_form_responses", "List Lead Responses", "GET",
                "/leadFormResponses",
                static_query=(("q", "owner"),),
                description=(
                    "Find lead responses by owner; pass owner, leadType, "
                    "versionedLeadGenFormUrn, submittedAtTimeRange, and "
                    "limitedToTestLeads as params."
                ),
            ),
            "get_lead_form_response": OAuth2Operation(
                "get_lead_form_response", "Get Lead Response", "GET",
                "/leadFormResponses/{lead_response_id}", ("lead_response_id",),
            ),
        },
    ),
    "high_level": OAuth2Batch2Spec(
        key="high_level",
        display_name="HighLevel",
        description="HighLevel contacts, locations, and calendars.",
        category="crm",
        base_url="https://services.leadconnectorhq.com",
        token_url="https://services.leadconnectorhq.com/oauth/token",
        grant_type="refresh_token",
        credential_fields=_OAUTH2_FIELDS + ("user_type", "redirect_uri"),
        secret_fields=_OAUTH2_SECRETS,
        required_credential_fields=("user_type",),
        extra_token_params=(
            ("user_type", "{user_type}"),
            ("redirect_uri", "{redirect_uri}"),
        ),
        extra_headers=(("Version", "2021-07-28"),),
        operations={
            "list_contacts": OAuth2Operation(
                "list_contacts", "List Contacts", "GET", "/contacts/",
                description="List contacts; pass locationId or query as params.",
            ),
            "get_contact": OAuth2Operation(
                "get_contact", "Get Contact", "GET", "/contacts/{contact_id}",
                ("contact_id",),
            ),
            "create_contact": OAuth2Operation(
                "create_contact", "Create Contact", "POST", "/contacts/",
                retryable=False, idempotency="non_idempotent",
            ),
            "get_location": OAuth2Operation(
                "get_location", "Get Location", "GET",
                "/locations/{location_id}", ("location_id",),
            ),
            "list_calendars": OAuth2Operation(
                "list_calendars", "List Calendars", "GET", "/calendars/",
                description="List calendars; pass locationId as params.",
            ),
        },
    ),
    "halo_p_s_a": OAuth2Batch2Spec(
        key="halo_p_s_a",
        display_name="HaloPSA",
        description="HaloPSA tickets, clients, and assets.",
        category="support",
        base_url="https://{host}/api",
        token_url="https://{host}/auth/token",
        grant_type="client_credentials",
        credential_fields=_CLIENT_CREDENTIAL_FIELDS + ("host", "tenant"),
        secret_fields=_CLIENT_CREDENTIAL_SECRETS,
        required_credential_fields=("host",),
        extra_token_params=(("scope", "all"),),
        token_query_params=(("tenant", "{tenant}"),),
        operations={
            "list_tickets": OAuth2Operation(
                "list_tickets", "List Tickets", "GET", "/Tickets",
                description="List tickets; pass page_no, page_size, or filters.",
            ),
            "get_ticket": OAuth2Operation(
                "get_ticket", "Get Ticket", "GET", "/Tickets/{ticket_id}",
                ("ticket_id",),
            ),
            "list_clients": OAuth2Operation(
                "list_clients", "List Clients", "GET", "/Client",
            ),
            "get_client": OAuth2Operation(
                "get_client", "Get Client", "GET", "/Client/{client_id}",
                ("client_id",),
            ),
            "list_assets": OAuth2Operation(
                "list_assets", "List Assets", "GET", "/Asset",
            ),
        },
    ),
    "pay_pal": OAuth2Batch2Spec(
        key="pay_pal",
        display_name="PayPal",
        description="PayPal orders and billing subscriptions.",
        category="finance",
        base_url="https://api-m.paypal.com",
        token_url="https://api-m.paypal.com/v1/oauth2/token",
        grant_type="client_credentials",
        token_auth="basic",
        credential_fields=_CLIENT_CREDENTIAL_FIELDS,
        secret_fields=_CLIENT_CREDENTIAL_SECRETS,
        operations={
            "create_order": OAuth2Operation(
                "create_order", "Create Order", "POST", "/v2/checkout/orders",
                retryable=False, idempotency="non_idempotent",
            ),
            "get_order": OAuth2Operation(
                "get_order", "Get Order", "GET",
                "/v2/checkout/orders/{order_id}", ("order_id",),
            ),
            "capture_order": OAuth2Operation(
                "capture_order", "Capture Order", "POST",
                "/v2/checkout/orders/{order_id}/capture", ("order_id",),
                retryable=False, idempotency="non_idempotent",
            ),
            "get_subscription": OAuth2Operation(
                "get_subscription", "Get Subscription", "GET",
                "/v1/billing/subscriptions/{subscription_id}",
                ("subscription_id",),
            ),
        },
    ),
    "bitwarden": OAuth2Batch2Spec(
        key="bitwarden",
        display_name="Bitwarden",
        description="Bitwarden organization members, groups, and collections.",
        category="security",
        base_url="https://api.bitwarden.com",
        token_url="https://identity.bitwarden.com/connect/token",
        grant_type="client_credentials",
        credential_fields=_CLIENT_CREDENTIAL_FIELDS,
        secret_fields=_CLIENT_CREDENTIAL_SECRETS,
        extra_token_params=(("scope", "api.organization"),),
        operations={
            "list_members": OAuth2Operation(
                "list_members", "List Members", "GET", "/public/members",
            ),
            "get_member": OAuth2Operation(
                "get_member", "Get Member", "GET", "/public/members/{member_id}",
                ("member_id",),
            ),
            "list_groups": OAuth2Operation(
                "list_groups", "List Groups", "GET", "/public/groups",
            ),
            "list_collections": OAuth2Operation(
                "list_collections", "List Collections", "GET",
                "/public/collections",
            ),
        },
    ),
    "venafi_tls_protect_datacenter": OAuth2Batch2Spec(
        key="venafi_tls_protect_datacenter",
        display_name="Venafi TLS Protect Datacenter",
        description="Venafi Trust Protection Platform certificates.",
        category="security",
        base_url="https://{host}/vedsdk",
        token_url="https://{host}/vedauth/authorize/oauth",
        grant_type="password",
        token_body_format="json",
        credential_fields=(
            "host",
            "client_id",
            "username",
            "password",
            "scope",
            "access_token",
            "refresh_token",
            "expires_at",
        ),
        secret_fields=("password", "access_token", "refresh_token"),
        required_credential_fields=(
            "host",
            "client_id",
            "username",
            "password",
            "scope",
        ),
        extra_token_params=(("scope", "{scope}"),),
        operations={
            "list_certificates": OAuth2Operation(
                "list_certificates", "List Certificates", "GET",
                "/certificates",
                description="List certificates; pass filters as params.",
            ),
            "get_certificate": OAuth2Operation(
                "get_certificate", "Get Certificate", "GET",
                "/certificates/{guid}", ("guid",),
            ),
            "request_certificate": OAuth2Operation(
                "request_certificate", "Request Certificate", "POST",
                "/certificates/request", retryable=False,
                idempotency="non_idempotent",
            ),
        },
    ),
}


# Keys listed in the phase-31 candidate set but not implemented here. The four
# OAuth2 vendors already have native connectors in vendor_rest_batch27.py; they
# are recorded as skipped instead of being duplicated with different contracts.
UNSUPPORTED_BATCH34_KEYS: dict[str, str] = {
    "help_scout": (
        "Already implemented natively in vendor_rest_batch27.py "
        "(OAuth2 refresh-token grant at https://api.helpscout.net/v2)."
    ),
    "keap": (
        "Already implemented natively in vendor_rest_batch27.py "
        "(OAuth2 refresh-token grant with Basic client authentication)."
    ),
    "microsoft_to_do": (
        "Already implemented natively in vendor_rest_batch27.py "
        "(Microsoft Graph refresh-token grant)."
    ),
    "quick_books": (
        "Already implemented natively in vendor_rest_batch27.py "
        "(QuickBooks Online refresh-token grant with realm-scoped base URL)."
    ),
}


def build_batch34_connectors() -> (
    list[tuple[OAuth2RESTBatch2Connector, ConnectorDefinitionV1]]
):
    """Return native OAuth2 connector/definition pairs for this batch."""
    return build_oauth2_batch2_connectors(VENDOR_SPECS)
