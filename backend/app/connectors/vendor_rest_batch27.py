"""Native OAuth2 connectors for catalog conversion batch 27.

Each vendor below has a fixed API host, a verified token endpoint, and a small
explicit operation map. The shared OAuth2 lifecycle lives in
:mod:`app.connectors.oauth2_rest`; this module only declares vendor contracts.

Keys without a confidently documented fixed REST host plus token lifecycle are
left in :data:`UNSUPPORTED_BATCH27_KEYS` with a concrete reason instead of
inventing endpoints.
"""

from __future__ import annotations

from app.connectors import ConnectorDefinitionV1
from app.connectors.oauth2_rest import (
    OAuth2Operation,
    OAuth2RESTConnector,
    OAuth2Spec,
    build_oauth2_connectors,
)


BATCH27_CATALOG_KEYS = frozenset({
    "cisco_webex",
    "go_to_webinar",
    "help_scout",
    "keap",
    "microsoft_to_do",
    "quick_books",
    "raindrop",
    "reddit",
    "spotify",
    "strava",
})

# Aliases matching the naming used by earlier catalog-conversion batches.
BATCH27_KEYS = BATCH27_CATALOG_KEYS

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


VENDOR_SPECS: dict[str, OAuth2Spec] = {
    "help_scout": OAuth2Spec(
        key="help_scout",
        display_name="Help Scout",
        description="Help Scout conversations, customers, and mailbox users.",
        category="communication",
        base_url="https://api.helpscout.net/v2",
        token_url="https://api.helpscout.net/v2/oauth2/token",
        grant_type="refresh_token",
        credential_fields=_OAUTH2_FIELDS,
        secret_fields=_OAUTH2_SECRETS,
        operations={
            "get_current_user": OAuth2Operation(
                "get_current_user", "Get Current User", "GET", "/users/me",
            ),
            "list_conversations": OAuth2Operation(
                "list_conversations", "List Conversations", "GET", "/conversations",
                description="List conversations; pass status, mailbox, or page as params.",
            ),
            "get_conversation": OAuth2Operation(
                "get_conversation", "Get Conversation", "GET",
                "/conversations/{conversation_id}", ("conversation_id",),
            ),
            "create_conversation": OAuth2Operation(
                "create_conversation", "Create Conversation", "POST", "/conversations",
                retryable=False, idempotency="non_idempotent",
            ),
            "list_customers": OAuth2Operation(
                "list_customers", "List Customers", "GET", "/customers",
            ),
        },
    ),
    "keap": OAuth2Spec(
        key="keap",
        display_name="Keap",
        description="Keap CRM contacts, tags, and opportunities.",
        category="crm",
        base_url="https://api.keap.com/crm/rest/v2",
        token_url="https://api.infusionsoft.com/token",
        grant_type="refresh_token",
        token_auth="basic",
        credential_fields=_OAUTH2_FIELDS,
        secret_fields=_OAUTH2_SECRETS,
        operations={
            "list_contacts": OAuth2Operation(
                "list_contacts", "List Contacts", "GET", "/contacts",
                description="List contacts; pass filter, page_size, or page_token as params.",
            ),
            "get_contact": OAuth2Operation(
                "get_contact", "Get Contact", "GET", "/contacts/{contact_id}",
                ("contact_id",),
            ),
            "create_contact": OAuth2Operation(
                "create_contact", "Create Contact", "POST", "/contacts",
                retryable=False, idempotency="non_idempotent",
            ),
            "list_tags": OAuth2Operation(
                "list_tags", "List Tags", "GET", "/tags",
            ),
            "list_opportunities": OAuth2Operation(
                "list_opportunities", "List Opportunities", "GET", "/opportunities",
            ),
        },
    ),
    "reddit": OAuth2Spec(
        key="reddit",
        display_name="Reddit",
        description="Reddit posts, subreddit metadata, and the authenticated user.",
        category="communication",
        base_url="https://oauth.reddit.com",
        token_url="https://www.reddit.com/api/v1/access_token",
        grant_type="refresh_token",
        token_auth="basic",
        credential_fields=_OAUTH2_FIELDS + ("user_agent",),
        secret_fields=_OAUTH2_SECRETS,
        required_credential_fields=("user_agent",),
        token_headers=(("User-Agent", "{user_agent}"),),
        extra_headers=(("User-Agent", "{user_agent}"),),
        operations={
            "get_me": OAuth2Operation(
                "get_me", "Get Current User", "GET", "/api/v1/me",
            ),
            "list_hot": OAuth2Operation(
                "list_hot", "List Hot Posts", "GET", "/r/{subreddit}/hot",
                ("subreddit",),
                description="List hot posts; pass limit or after as params.",
            ),
            "get_subreddit": OAuth2Operation(
                "get_subreddit", "Get Subreddit", "GET", "/r/{subreddit}/about",
                ("subreddit",),
            ),
            "search": OAuth2Operation(
                "search", "Search Posts", "GET", "/search",
                ("q",), static_query=(("type", "link"),),
            ),
        },
    ),
    "spotify": OAuth2Spec(
        key="spotify",
        display_name="Spotify",
        description=(
            "Spotify catalog search, tracks, artists, albums, and new releases "
            "using the client-credentials grant."
        ),
        category="media",
        base_url="https://api.spotify.com/v1",
        token_url="https://accounts.spotify.com/api/token",
        grant_type="client_credentials",
        token_auth="basic",
        credential_fields=_CLIENT_CREDENTIAL_FIELDS,
        secret_fields=_CLIENT_CREDENTIAL_SECRETS,
        operations={
            "search": OAuth2Operation(
                "search", "Search Catalog", "GET", "/search",
                ("q",), static_query=(("type", "track"),),
                description="Search tracks by query; pass limit or market as params.",
            ),
            "get_track": OAuth2Operation(
                "get_track", "Get Track", "GET", "/tracks/{track_id}",
                ("track_id",),
            ),
            "get_artist": OAuth2Operation(
                "get_artist", "Get Artist", "GET", "/artists/{artist_id}",
                ("artist_id",),
            ),
            "get_album": OAuth2Operation(
                "get_album", "Get Album", "GET", "/albums/{album_id}",
                ("album_id",),
            ),
            "get_new_releases": OAuth2Operation(
                "get_new_releases", "Get New Releases", "GET", "/browse/new-releases",
            ),
        },
    ),
    "strava": OAuth2Spec(
        key="strava",
        display_name="Strava",
        description="Strava athlete profile, activities, and clubs.",
        category="productivity",
        base_url="https://www.strava.com/api/v3",
        token_url="https://www.strava.com/oauth/token",
        grant_type="refresh_token",
        credential_fields=_OAUTH2_FIELDS,
        secret_fields=_OAUTH2_SECRETS,
        operations={
            "get_athlete": OAuth2Operation(
                "get_athlete", "Get Athlete", "GET", "/athlete",
            ),
            "list_activities": OAuth2Operation(
                "list_activities", "List Activities", "GET", "/athlete/activities",
                description="List activities; pass page, per_page, before, or after.",
            ),
            "get_activity": OAuth2Operation(
                "get_activity", "Get Activity", "GET", "/activities/{activity_id}",
                ("activity_id",),
            ),
            "list_clubs": OAuth2Operation(
                "list_clubs", "List Clubs", "GET", "/athlete/clubs",
            ),
        },
    ),
    "raindrop": OAuth2Spec(
        key="raindrop",
        display_name="Raindrop.io",
        description="Raindrop.io collections, bookmarks, and account profile.",
        category="productivity",
        base_url="https://api.raindrop.io/rest/v1",
        token_url="https://raindrop.io/oauth/access_token",
        grant_type="refresh_token",
        token_body_format="json",
        credential_fields=_OAUTH2_FIELDS,
        secret_fields=_OAUTH2_SECRETS,
        operations={
            "get_current_user": OAuth2Operation(
                "get_current_user", "Get Current User", "GET", "/user",
            ),
            "list_collections": OAuth2Operation(
                "list_collections", "List Collections", "GET", "/collections",
            ),
            "list_raindrops": OAuth2Operation(
                "list_raindrops", "List Bookmarks", "GET", "/raindrops/{collection_id}",
                ("collection_id",),
                description="List bookmarks; pass page, perpage, search, or sort as params.",
            ),
            "get_raindrop": OAuth2Operation(
                "get_raindrop", "Get Bookmark", "GET",
                "/raindrops/{collection_id}/{raindrop_id}",
                ("collection_id", "raindrop_id"),
            ),
            "create_raindrop": OAuth2Operation(
                "create_raindrop", "Create Bookmark", "POST",
                "/raindrops/{collection_id}", ("collection_id",),
                retryable=False, idempotency="non_idempotent",
            ),
        },
    ),
    "microsoft_to_do": OAuth2Spec(
        key="microsoft_to_do",
        display_name="Microsoft To Do",
        description="Microsoft To Do task lists and tasks through Microsoft Graph.",
        category="productivity",
        base_url="https://graph.microsoft.com/v1.0",
        token_url="https://login.microsoftonline.com/common/oauth2/v2.0/token",
        grant_type="refresh_token",
        credential_fields=_OAUTH2_FIELDS,
        secret_fields=_OAUTH2_SECRETS,
        extra_token_params=(
            ("scope", "https://graph.microsoft.com/.default"),
        ),
        operations={
            "list_lists": OAuth2Operation(
                "list_lists", "List Task Lists", "GET", "/me/todo/lists",
            ),
            "list_tasks": OAuth2Operation(
                "list_tasks", "List Tasks", "GET", "/me/todo/lists/{list_id}/tasks",
                ("list_id",),
            ),
            "get_task": OAuth2Operation(
                "get_task", "Get Task", "GET",
                "/me/todo/lists/{list_id}/tasks/{task_id}",
                ("list_id", "task_id"),
            ),
            "create_task": OAuth2Operation(
                "create_task", "Create Task", "POST",
                "/me/todo/lists/{list_id}/tasks", ("list_id",),
                retryable=False, idempotency="non_idempotent",
            ),
            "update_task": OAuth2Operation(
                "update_task", "Update Task", "PATCH",
                "/me/todo/lists/{list_id}/tasks/{task_id}",
                ("list_id", "task_id"),
                idempotency="idempotent",
            ),
        },
    ),
    "cisco_webex": OAuth2Spec(
        key="cisco_webex",
        display_name="Webex by Cisco",
        description="Webex meetings, rooms, and people.",
        category="communication",
        base_url="https://webexapis.com/v1",
        token_url="https://webexapis.com/v1/access_token",
        grant_type="refresh_token",
        credential_fields=_OAUTH2_FIELDS,
        secret_fields=_OAUTH2_SECRETS,
        operations={
            "list_meetings": OAuth2Operation(
                "list_meetings", "List Meetings", "GET", "/meetings",
                description="List meetings; pass meetingType, state, or max as params.",
            ),
            "get_meeting": OAuth2Operation(
                "get_meeting", "Get Meeting", "GET", "/meetings/{meeting_id}",
                ("meeting_id",),
            ),
            "create_meeting": OAuth2Operation(
                "create_meeting", "Create Meeting", "POST", "/meetings",
                retryable=False, idempotency="non_idempotent",
            ),
            "list_rooms": OAuth2Operation(
                "list_rooms", "List Rooms", "GET", "/rooms",
            ),
            "list_people": OAuth2Operation(
                "list_people", "List People", "GET", "/people",
                description="List people; pass email, displayName, or max as params.",
            ),
        },
    ),
    "go_to_webinar": OAuth2Spec(
        key="go_to_webinar",
        display_name="GoTo Webinar",
        description="GoTo Webinar sessions, registrants, and organizer details.",
        category="communication",
        base_url="https://api.getgo.com/G2W/rest/v2",
        token_url="https://authentication.logmeininc.com/oauth/token",
        grant_type="refresh_token",
        token_auth="basic",
        credential_fields=_OAUTH2_FIELDS + ("organizer_key",),
        secret_fields=_OAUTH2_SECRETS,
        required_credential_fields=("organizer_key",),
        operations={
            "list_webinars": OAuth2Operation(
                "list_webinars", "List Webinars", "GET",
                "/organizers/{organizer_key}/webinars",
            ),
            "get_webinar": OAuth2Operation(
                "get_webinar", "Get Webinar", "GET",
                "/organizers/{organizer_key}/webinars/{webinar_key}",
                ("webinar_key",),
            ),
            "list_registrants": OAuth2Operation(
                "list_registrants", "List Registrants", "GET",
                "/organizers/{organizer_key}/webinars/{webinar_key}/registrants",
                ("webinar_key",),
            ),
            "create_registrant": OAuth2Operation(
                "create_registrant", "Create Registrant", "POST",
                "/organizers/{organizer_key}/webinars/{webinar_key}/registrants",
                ("webinar_key",), retryable=False, idempotency="non_idempotent",
            ),
        },
    ),
    "quick_books": OAuth2Spec(
        key="quick_books",
        display_name="QuickBooks Online",
        description="QuickBooks Online company info, queries, customers, and invoices.",
        category="finance",
        base_url="https://quickbooks.api.intuit.com/v3/company/{realm_id}",
        token_url="https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer",
        grant_type="refresh_token",
        token_auth="basic",
        credential_fields=_OAUTH2_FIELDS + ("realm_id",),
        secret_fields=_OAUTH2_SECRETS,
        required_credential_fields=("realm_id",),
        operations={
            "query": OAuth2Operation(
                "query", "Run Query", "GET", "/query", ("query",),
                description=(
                    "Run a QuickBooks query. Pass the SQL statement as params.query, "
                    "for example select * from Customer."
                ),
            ),
            "get_company_info": OAuth2Operation(
                "get_company_info", "Get Company Info", "GET",
                "/companyinfo/{realm_id}", ("realm_id",),
            ),
            "get_invoice": OAuth2Operation(
                "get_invoice", "Get Invoice", "GET", "/invoice/{invoice_id}",
                ("invoice_id",),
            ),
            "create_invoice": OAuth2Operation(
                "create_invoice", "Create Invoice", "POST", "/invoice",
                retryable=False, idempotency="non_idempotent",
            ),
            "get_customer": OAuth2Operation(
                "get_customer", "Get Customer", "GET", "/customer/{customer_id}",
                ("customer_id",),
            ),
        },
    ),
}


# Keys intentionally left catalog-only. Reasons are concrete: either the token
# lifecycle is undocumented/unsafe to guess, or the vendor requires product
# approvals that change which endpoints exist for an app.
UNSUPPORTED_BATCH27_KEYS: dict[str, str] = {
    "linked_in": (
        "LinkedIn's remaining generally available endpoints are limited to OIDC "
        "userinfo, while profile, organization, and post operations live under "
        "the versioned /rest contract and require partner-gated products "
        "(Community Management, Marketing). There is no stable 2-5 operation "
        "surface to expose without app-specific product approvals, so this "
        "connector is not invented."
    ),
    "twist": (
        "Twist's public OAuth documentation documents the authorization-code "
        "exchange at https://twist.com/oauth/access_token and test tokens, but "
        "does not publish a refresh-token grant contract. Without a documented "
        "refresh lifecycle the connector could not renew access silently, so it "
        "remains catalog-only rather than guessing a grant."
    ),
}


def build_batch27_connectors() -> (
    list[tuple[OAuth2RESTConnector, ConnectorDefinitionV1]]
):
    """Return native OAuth2 connector/definition pairs for this batch."""
    return build_oauth2_connectors(VENDOR_SPECS)
