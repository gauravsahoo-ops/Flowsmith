"""Declarative credential UI metadata.

The credential form has historically used two paths: hand-built Connected App
modals for a few OAuth providers, and a schema-driven generic form for
everything else. That routing lived in frontend hardcoded lists and produced
inconsistent UX.

This module is the single source of truth for how a credential type should be
presented:

- ``flow``: connected_app | managed_oauth | oauth_token | basic | api_key
- ``supports_connect``: whether the dedicated Connect/Connected App modal applies
- ``docs_url``: provider setup documentation
- ``scopes``: minimum scopes/permissions for a live test
- ``field_widgets``: presentation overrides (boolean, epoch)

It does not change auth behavior. It only makes the UI intent explicit.
"""

from __future__ import annotations

from typing import Any

_GOOGLE_MANAGED = frozenset({
    "google_calendar",
    "google_sheets",
    "gmail",
    "google_drive",
    "google_docs",
    "google_ads",
    "google_analytics",
})

_UI: dict[str, dict[str, Any]] = {
    "hubspot": {
        "flow": "connected_app",
        "flow_label": "Connected App OAuth",
        "supports_connect": True,
        "docs_url": "https://developers.hubspot.com/docs/apps/developer-platform/build-apps/authentication/oauth/working-with-oauth",
        "scopes": [
            "crm.objects.contacts.read",
            "crm.objects.contacts.write",
            "crm.objects.companies.read",
            "crm.objects.companies.write",
            "crm.objects.deals.read",
            "crm.objects.deals.write",
            "crm.lists.read",
            "crm.lists.write",
            "crm.schemas.contacts.read",
        ],
        "field_widgets": {"private_token": "password"},
    },
    "hubspot_developer": {
        "flow": "api_key",
        "flow_label": "Developer App",
        "supports_connect": False,
        "docs_url": "https://developers.hubspot.com/docs/api/webhooks",
        "scopes": [],
        "field_widgets": {"api_key": "password", "client_secret": "password"},
    },
    "salesforce": {
        "flow": "connected_app",
        "flow_label": "Connected App OAuth",
        "supports_connect": True,
        "docs_url": "https://help.salesforce.com/s/articleView?id=sf.connected_app_create.htm",
        "scopes": ["api", "refresh_token", "offline_access"],
        "field_widgets": {
            "client_secret": "password",
            "password": "password",
            "refresh_token": "password",
            "private_key": "password",
            "jwt": "boolean",
        },
    },
    "dynamics_crm": {
        "flow": "connected_app",
        "flow_label": "Connected App OAuth",
        "supports_connect": True,
        "docs_url": "https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app",
        "scopes": ["offline_access", "https://<organization>.crm.dynamics.com/.default"],
        "field_widgets": {"client_secret": "password", "refresh_token": "password"},
    },
    "google_sheets": {
        "flow": "managed_oauth",
        "flow_label": "Managed Google OAuth",
        "supports_connect": True,
        "docs_url": "https://console.cloud.google.com/apis/credentials",
        "scopes": [
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive.metadata.readonly",
            "https://www.googleapis.com/auth/drive.file",
        ],
        "field_widgets": {"refresh_token": "password", "service_account_json": "password"},
    },
    "wordpress": {
        "flow": "basic",
        "flow_label": "Application Password / OAuth2",
        "supports_connect": False,
        "docs_url": "https://developer.wordpress.com/docs/api/oauth2/",
        "scopes": [],
        "field_widgets": {"password": "password", "access_token": "password", "oauth": "boolean"},
    },
    "mailchimp": {
        "flow": "api_key",
        "flow_label": "API Key / OAuth2 Token",
        "supports_connect": False,
        "docs_url": "https://mailchimp.com/developer/marketing/guides/access-user-data-oauth-2/",
        "scopes": [],
        "field_widgets": {"api_key": "password", "access_token": "password"},
    },
    "meta_ads": {
        "flow": "oauth_token",
        "flow_label": "Page Token",
        "supports_connect": False,
        "docs_url": "https://developers.facebook.com/docs/marketing-api/guides/lead-ads/",
        "scopes": ["leads_retrieval", "pages_show_list", "pages_read_engagement"],
        "field_widgets": {
            "app_secret": "password",
            "access_token": "password",
            "static_token": "boolean",
            "expires_at": "epoch",
        },
    },
    "facebook_graph_api": {
        "flow": "oauth_token",
        "flow_label": "Access Token",
        "supports_connect": False,
        "docs_url": "https://developers.facebook.com/docs/graph-api/",
        "scopes": [],
        "field_widgets": {
            "app_secret": "password",
            "access_token": "password",
            "static_token": "boolean",
            "expires_at": "epoch",
        },
    },
    "google_ads": {
        "flow": "managed_oauth",
        "flow_label": "Managed Google OAuth",
        "supports_connect": True,
        "docs_url": "https://console.cloud.google.com/google/ads-apis/overview",
        "scopes": ["https://www.googleapis.com/auth/adwords"],
        "field_widgets": {
            "client_secret": "password",
            "refresh_token": "password",
            "access_token": "password",
            "developer_token": "password",
            "expires_at": "epoch",
        },
    },
    "google_analytics": {
        "flow": "managed_oauth",
        "flow_label": "Managed Google OAuth",
        "supports_connect": True,
        "docs_url": "https://console.cloud.google.com/apis/library/analyticsdata.googleapis.com",
        "scopes": ["https://www.googleapis.com/auth/analytics.readonly"],
        "field_widgets": {
            "client_secret": "password",
            "refresh_token": "password",
            "access_token": "password",
            "expires_at": "epoch",
        },
    },
    "linkedin_ads": {
        "flow": "oauth_token",
        "flow_label": "Partner-gated OAuth",
        "supports_connect": False,
        "docs_url": "https://learn.microsoft.com/en-us/linkedin/marketing/",
        "scopes": ["r_ads", "rw_ads", "r_marketing_leadgen_automation"],
        "field_widgets": {
            "access_token": "password",
            "client_secret": "password",
            "refresh_token": "password",
            "expires_at": "epoch",
        },
    },
    "linked_in": {
        "flow": "oauth_token",
        "flow_label": "OIDC Access Token",
        "supports_connect": False,
        "docs_url": "https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/sign-in-with-linkedin-v2",
        "scopes": ["openid", "profile"],
        "field_widgets": {"access_token": "password"},
    },
}


def get_credential_ui(
    type_key: str,
    *,
    auth_method: str = "",
    supports_oauth: bool = False,
) -> dict[str, Any]:
    """Return UI metadata for a credential type.

    Known types get an explicit contract. Unknown types fall back to a safe
    derivation from the existing auth metadata so the page never breaks.
    """
    if type_key in _UI:
        return dict(_UI[type_key])
    if type_key in _GOOGLE_MANAGED:
        return {
            "flow": "managed_oauth",
            "flow_label": "Managed Google OAuth",
            "supports_connect": True,
            "docs_url": "https://console.cloud.google.com/apis/credentials",
            "scopes": [],
            "field_widgets": {"refresh_token": "password"},
        }
    auth = str(auth_method or "").lower()
    if "basic" in auth or "username" in auth:
        flow, label = "basic", "Basic Auth"
    elif supports_oauth or "oauth" in auth:
        flow, label = "oauth_token", "Token-based OAuth"
    else:
        flow, label = "api_key", "API Key"
    return {
        "flow": flow,
        "flow_label": label,
        "supports_connect": False,
        "docs_url": "",
        "scopes": [],
        "field_widgets": {},
    }
