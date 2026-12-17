"""Tests for native provider polling triggers (Phase 42, W20).

These are unit tests: provider HTTP and IMAP are faked, so request
construction, cursor advancement, deduplication, and failure mapping are all
observable without network access or live credentials.
"""

from __future__ import annotations

import imaplib
import json
import time
from email.message import EmailMessage

import pytest

from app.connectors import ConnectorErrorCode
from app.nodes.http_poll_trigger import HttpPollTriggerNode
from app.nodes.native_polling_triggers import (
    NATIVE_POLLING_NODE_CLASSES,
    register_native_polling_nodes,
)
from app.nodes.registry import NODE_REGISTRY
from app.triggers import native_pollers
from app.triggers.native_pollers import (
    NATIVE_POLLER_NODE_TYPES,
    UNSUPPORTED_NATIVE_POLLERS,
    EmailReadImapPoller,
    GmailPoller,
    GoogleCalendarPoller,
    MicrosoftOutlookPoller,
    PollingError,
    RssFeedReadPoller,
    bootstrap_native_cursor,
    decode_cursor,
    encode_cursor,
    fetch_native_poll,
    get_native_poller,
    native_poller_key_for_node,
    next_poll_delay,
    poller_options_from_node,
    raise_for_status,
    rate_limit_metadata,
    reset_token_cache,
    validate_native_poller_key,
)


# These tests exercise the provider contract with fake HTTP/IMAP only.  The
# shared API harness truncates every table before each test, which is both
# unnecessary here and hostile to concurrent test sessions, so the module
# shadows the database autouse fixtures with no-ops.
@pytest.fixture(scope="session", autouse=True)
def _pg_harness():
    yield {"cleanup_engine": None}


@pytest.fixture(autouse=True)
def _clean_db():
    yield


# ----------------------------------------------------------------------
# Fakes
# ----------------------------------------------------------------------


class FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        *,
        payload=None,
        content: bytes = b"",
        headers: dict[str, str] | None = None,
        text: str = "",
    ) -> None:
        self.status_code = status_code
        self._payload = payload
        self.content = content
        self.headers = dict(headers or {})
        self.text = text or content.decode("utf-8", errors="replace")

    def json(self):
        if isinstance(self._payload, BaseException):
            raise self._payload
        if self._payload is None:
            raise ValueError("no JSON payload")
        return self._payload


class FakeHttpClient:
    def __init__(self, *responses, default: FakeResponse | None = None) -> None:
        self.responses = list(responses)
        self.default = default
        self.requests: list[dict] = []

    async def request(self, method: str, url: str, **kwargs):
        self.requests.append({"method": method, "url": url, **kwargs})
        if self.responses:
            response = self.responses.pop(0)
        elif self.default is not None:
            response = self.default
        else:
            raise AssertionError(f"unexpected HTTP request: {method} {url}")
        if isinstance(response, BaseException):
            raise response
        return response

    async def post(self, url: str, **kwargs):
        return await self.request("POST", url, **kwargs)

    async def get(self, url: str, **kwargs):
        return await self.request("GET", url, **kwargs)

    async def aclose(self) -> None:
        return None


@pytest.fixture(autouse=True)
def _isolated_token_cache(monkeypatch):
    reset_token_cache()

    async def _allow_public_url(*args, **kwargs):
        return None

    monkeypatch.setattr("app.security.ssrf.assert_public_url", _allow_public_url)
    yield
    reset_token_cache()


# ----------------------------------------------------------------------
# Registration and no-fake-success constraints
# ----------------------------------------------------------------------


def test_native_nodes_register_with_exact_node_types():
    registered = register_native_polling_nodes()

    assert set(registered[:5]) == {
        "gmail_trigger",
        "google_calendar_trigger",
        "microsoft_outlook_trigger",
        "email_read_imap",
        "rss_feed_read_trigger",
    }
    assert set(registered) == set(NATIVE_POLLER_NODE_TYPES)
    assert set(NATIVE_POLLER_NODE_TYPES) == {
        "gmail_trigger",
        "google_calendar_trigger",
        "microsoft_outlook_trigger",
        "email_read_imap",
        "rss_feed_read_trigger",
        # Phase 46 W27 extras are registered by the built-in node loader.
        "google_drive_trigger",
        "google_sheets_trigger",
        "salesforce_poll_trigger",
        "microsoft_one_drive_trigger",
        "microsoft_share_point_trigger",
        "local_file_trigger",
        "sse_trigger",
        # Phase 50/51 pollers registered by the built-in node loader.
        "google_business_profile_trigger",
        "microsoft_teams_trigger",
    }

    for cls in NATIVE_POLLING_NODE_CLASSES:
        assert NODE_REGISTRY.get(cls.node_type) is cls
        assert issubclass(cls, HttpPollTriggerNode)
        assert cls.input_handles == []
        assert cls.parameters_schema.model_json_schema()["properties"]
        assert "endpoint_url" not in cls.parameters_schema.model_json_schema()["properties"]


def test_node_schemas_have_provider_fields_and_no_endpoint_url():
    schemas = {
        cls.node_type: cls.parameters_schema.model_json_schema()
        for cls in NATIVE_POLLING_NODE_CLASSES
    }

    assert {"query", "max_results", "interval_seconds"} <= set(
        schemas["gmail_trigger"]["properties"]
    )
    assert {"calendar_id", "lookback_days"} <= set(
        schemas["google_calendar_trigger"]["properties"]
    )
    assert {"folder", "mailbox", "max_results"} <= set(
        schemas["microsoft_outlook_trigger"]["properties"]
    )
    assert {"folder", "unseen_only", "limit"} <= set(
        schemas["email_read_imap"]["properties"]
    )
    assert {"url", "limit"} <= set(schemas["rss_feed_read_trigger"]["properties"])

    for schema in schemas.values():
        assert "endpoint_url" not in schema["properties"]
        assert "endpoint_url" not in schema.get("required", [])


def test_poller_option_mapping_drops_daemon_only_fields():
    options = poller_options_from_node(
        "gmail_trigger",
        {"query": "from:alerts", "max_results": 25, "interval_seconds": 300},
    )
    assert options == {"query": "from:alerts", "max_results": 25}
    assert poller_options_from_node("unknown_trigger", {"query": "x"}) == {}
    assert native_poller_key_for_node("rss_feed_read_trigger") == "rss_feed_read_trigger"


def test_unknown_native_key_fails_instead_of_faking_success():
    with pytest.raises(PollingError) as excinfo:
        get_native_poller("not_a_poller_trigger")
    assert excinfo.value.code == ConnectorErrorCode.NOT_CONFIGURED.value
    assert "not_a_poller_trigger" in str(excinfo.value)
    assert validate_native_poller_key("not_a_poller_trigger") is False


@pytest.mark.asyncio
async def test_fetch_unknown_poller_raises():
    with pytest.raises(PollingError) as excinfo:
        await fetch_native_poll("not_a_poller", credentials={})
    assert excinfo.value.code == ConnectorErrorCode.NOT_CONFIGURED.value


# ----------------------------------------------------------------------
# Cursor and backoff helpers
# ----------------------------------------------------------------------


def test_cursor_encoding_roundtrip():
    cursor = {"sync_token": "abc", "last_uid": 3}
    encoded = encode_cursor(cursor)
    assert json.loads(encoded) == cursor
    assert decode_cursor(encoded) == cursor
    assert decode_cursor(cursor) == cursor
    with pytest.raises(PollingError):
        decode_cursor("{not-json")


def test_rate_limit_and_backoff_metadata():
    metadata = rate_limit_metadata(
        {"Retry-After": "42", "X-RateLimit-Remaining": "0", "ETag": '"v1"'}
    )
    assert metadata == {"retry_after": 42.0, "remaining": "0"}

    limited = PollingError(
        ConnectorErrorCode.RATE_LIMITED,
        "slow down",
        retryable=True,
        retry_after=120,
    )
    assert next_poll_delay(60, limited) == 120
    assert next_poll_delay(60, limited, max_delay=90) == 90

    transient = PollingError(
        ConnectorErrorCode.UNAVAILABLE, "temporary", retryable=True
    )
    assert next_poll_delay(60, transient, attempt=2) == 240
    assert next_poll_delay(60, transient, attempt=20) == 3600

    terminal = PollingError(ConnectorErrorCode.AUTH_FAILED, "bad token", retryable=False)
    assert next_poll_delay(60, terminal, attempt=4) == 60


def test_status_mapping_marks_expired_cursors_for_reset():
    with pytest.raises(PollingError) as excinfo:
        raise_for_status(
            FakeResponse(
                410,
                payload={"error": {"message": "Sync token is no longer valid"}},
                headers={"Retry-After": "7"},
            ),
            "google_calendar",
            reset_on=(410,),
        )
    error = excinfo.value
    assert error.code == ConnectorErrorCode.PROVIDER_ERROR.value
    assert error.retryable is True
    assert error.reset_cursor is True
    assert error.status_code == 410
    assert error.retry_after == 7.0


def test_status_mapping_throttles_provider_403():
    with pytest.raises(PollingError) as excinfo:
        raise_for_status(
            FakeResponse(
                403,
                payload={
                    "error": {
                        "message": "User-rate limit exceeded",
                        "errors": [{"reason": "userRateLimitExceeded"}],
                    }
                },
            ),
            "gmail",
        )
    assert excinfo.value.code == ConnectorErrorCode.RATE_LIMITED.value
    assert excinfo.value.retryable is True


# ----------------------------------------------------------------------
# Gmail
# ----------------------------------------------------------------------


def test_gmail_builds_messages_and_history_requests():
    creds = {"access_token": "ya29.test"}
    poller = GmailPoller(options={"query": "from:alerts@example.com", "max_results": 25})

    messages = poller.build_request(creds, {})
    assert messages.method == "GET"
    assert messages.url == "https://gmail.googleapis.com/gmail/v1/users/me/messages"
    assert messages.params["maxResults"] == 25
    assert messages.params["q"] == "from:alerts@example.com"
    assert messages.headers["Authorization"] == "Bearer ya29.test"

    history = poller.build_request(
        creds,
        {"history_id": "100", "start_history_id": "90", "page_token": "p2"},
    )
    assert history.url == "https://gmail.googleapis.com/gmail/v1/users/me/history"
    assert history.params == {
        "startHistoryId": "90",
        "historyTypes": "messageAdded",
        "maxResults": 25,
        "pageToken": "p2",
    }


def test_gmail_build_without_token_is_a_typed_failure():
    with pytest.raises(PollingError) as excinfo:
        GmailPoller().build_request({}, {})
    assert excinfo.value.code == ConnectorErrorCode.NOT_CONFIGURED.value


@pytest.mark.asyncio
async def test_gmail_refreshes_oauth_and_builds_bearer_request():
    client = FakeHttpClient(
        FakeResponse(
            200,
            payload={"access_token": "ya29.fresh", "expires_in": 3600},
        )
    )
    poller = GmailPoller(http_client=client)
    creds = await poller.resolve_credentials(
        {
            "refresh_token": "refresh-1",
            "client_id": "client-id",
            "client_secret": "client-secret",
        }
    )

    assert creds["access_token"] == "ya29.fresh"
    token_request = client.requests[0]
    assert token_request["method"] == "POST"
    assert token_request["url"] == "https://oauth2.googleapis.com/token"
    data = token_request["data"]
    if isinstance(data, str):
        from urllib.parse import parse_qs

        data = {key: values[0] for key, values in parse_qs(data).items()}
    assert data["grant_type"] == "refresh_token"
    assert data["refresh_token"] == "refresh-1"
    assert "Authorization" not in token_request["headers"]

    request = poller.build_request(creds, {})
    assert request.headers["Authorization"] == "Bearer ya29.fresh"


@pytest.mark.asyncio
async def test_gmail_missing_or_expired_credential_fails_cleanly():
    poller = GmailPoller(http_client=FakeHttpClient())

    with pytest.raises(PollingError) as missing:
        await poller.resolve_credentials({})
    assert missing.value.code == ConnectorErrorCode.NOT_CONFIGURED.value
    assert "refresh_token" in str(missing.value)

    with pytest.raises(PollingError) as expired:
        await poller.resolve_credentials(
            {"access_token": "stale", "expires_at": time.time() - 60}
        )
    assert expired.value.code == ConnectorErrorCode.NOT_CONFIGURED.value


@pytest.mark.asyncio
async def test_gmail_initial_cursor_uses_profile_history_id():
    client = FakeHttpClient(
        FakeResponse(200, payload={"emailAddress": "a@example.com", "historyId": "4242"})
    )
    cursor = await bootstrap_native_cursor(
        "gmail_trigger",
        credentials={"access_token": "ya29.test"},
        http_client=client,
    )
    assert cursor == {"history_id": "4242"}
    assert client.requests[0]["url"] == "https://gmail.googleapis.com/gmail/v1/users/me/profile"


@pytest.mark.asyncio
async def test_gmail_first_fetch_bootstraps_history_cursor():
    client = FakeHttpClient(
        FakeResponse(200, payload={"historyId": "900"}),
        FakeResponse(
            200,
            payload={
                "history": [
                    {"id": "901", "messagesAdded": [{"message": {"id": "m1"}}]}
                ],
                "historyId": "902",
            },
        ),
    )
    poller = GmailPoller(http_client=client)
    result = await poller.fetch({"access_token": "ya29.test"}, {})

    assert [item["id"] for item in result.items] == ["m1"]
    assert result.next_cursor == {"history_id": "902"}
    assert client.requests[0]["url"] == "https://gmail.googleapis.com/gmail/v1/users/me/profile"
    assert client.requests[1]["url"] == "https://gmail.googleapis.com/gmail/v1/users/me/history"
    assert client.requests[1]["params"]["startHistoryId"] == "900"


@pytest.mark.asyncio
async def test_gmail_query_mode_uses_messages_list_without_profile():
    client = FakeHttpClient(
        FakeResponse(200, payload={"messages": [{"id": "q1"}], "nextPageToken": "p2"})
    )
    poller = GmailPoller(options={"query": "from:alerts"}, http_client=client)
    result = await poller.fetch({"access_token": "ya29.test"}, {})

    assert [item["id"] for item in result.items] == ["q1"]
    assert result.next_cursor == {"page_token": "p2"}
    assert client.requests[0]["url"] == "https://gmail.googleapis.com/gmail/v1/users/me/messages"
    assert client.requests[0]["params"]["q"] == "from:alerts"


def test_gmail_parses_history_with_pagination_and_dedupe():
    poller = GmailPoller()
    payload = {
        "history": [
            {
                "id": "101",
                "messagesAdded": [
                    {"message": {"id": "m1", "threadId": "t1"}},
                    {"message": {"id": "m1", "threadId": "t1"}},
                ],
            },
            {"id": "102", "messagesAdded": [{"message": {"id": "m2", "threadId": "t2"}}]},
        ],
        "historyId": "105",
        "nextPageToken": "page-2",
    }
    result = poller.parse_response(payload, {"history_id": "100"})
    assert [item["id"] for item in result.items] == ["m1", "m2"]
    assert result.next_cursor == {
        "history_id": "105",
        "start_history_id": "100",
        "page_token": "page-2",
    }

    final = poller.parse_response({"history": [], "historyId": "110"})
    assert final.items == []
    assert final.next_cursor == {"history_id": "110"}

    unchanged = poller.parse_response({"historyId": "111"}, {"history_id": "110"})
    assert unchanged.items == []
    assert unchanged.next_cursor == {"history_id": "111"}

    assert poller.dedupe_key({"id": "m1"}) == "gmail:message:m1"
    assert poller.dedupe_key({"id": "m2"}) != poller.dedupe_key({"id": "m1"})


def test_gmail_parses_messages_fallback_and_next_page():
    poller = GmailPoller()
    result = poller.parse_response(
        {
            "messages": [
                {"id": "a", "threadId": "ta"},
                {"id": "a", "threadId": "ta"},
                {"id": "b", "threadId": "tb"},
            ],
            "nextPageToken": "next",
        }
    )
    assert [item["id"] for item in result.items] == ["a", "b"]
    assert result.next_cursor == {"page_token": "next"}
    assert result.metadata["mode"] == "messages"


# ----------------------------------------------------------------------
# Google Calendar
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_calendar_missing_or_expired_credential_fails_cleanly():
    poller = GoogleCalendarPoller(http_client=FakeHttpClient())
    with pytest.raises(PollingError) as missing:
        await poller.resolve_credentials({})
    assert missing.value.code == ConnectorErrorCode.NOT_CONFIGURED.value

    with pytest.raises(PollingError) as expired:
        await poller.resolve_credentials(
            {"access_token": "stale", "expires_at": time.time() - 60}
        )
    assert expired.value.code == ConnectorErrorCode.NOT_CONFIGURED.value


def test_calendar_builds_full_sync_and_incremental_requests():
    poller = GoogleCalendarPoller(
        options={"calendar_id": "team@example.com", "lookback_days": 3, "max_results": 100}
    )
    full = poller.build_request({"access_token": "tok"}, {})
    assert full.url == "https://www.googleapis.com/calendar/v3/calendars/team%40example.com/events"
    assert full.params["maxResults"] == 100
    assert full.params["singleEvents"] == "true"
    assert full.params["showDeleted"] == "true"
    assert full.params["orderBy"] == "startTime"
    assert full.params["timeMin"].endswith("Z")
    assert full.cursor_hint["window_start"] == full.params["timeMin"]

    incremental = poller.build_request(
        {"access_token": "tok"}, {"sync_token": "sync-1", "page_token": "p2"}
    )
    assert incremental.params["syncToken"] == "sync-1"
    assert incremental.params["pageToken"] == "p2"
    assert "timeMin" not in incremental.params
    assert "orderBy" not in incremental.params


def test_calendar_parses_sync_token_cancellations_and_pagination():
    poller = GoogleCalendarPoller()
    result = poller.parse_response(
        {
            "items": [
                {"id": "e1", "status": "confirmed", "updated": "2026-01-01T00:00:00Z"},
                {"id": "e2", "status": "cancelled", "updated": "2026-01-01T00:00:00Z"},
            ],
            "nextSyncToken": "sync-2",
        },
        {"sync_token": "sync-1"},
    )
    assert [item["id"] for item in result.items] == ["e1"]
    assert result.metadata["cancelled_count"] == 1
    assert result.next_cursor == {"sync_token": "sync-2"}

    paged = poller.parse_response(
        {"items": [], "nextPageToken": "page-2"},
        {"sync_token": "sync-2"},
    )
    assert paged.next_cursor == {"sync_token": "sync-2", "page_token": "page-2"}

    assert (
        poller.dedupe_key({"id": "e1", "updated": "v1"})
        != poller.dedupe_key({"id": "e1", "updated": "v2"})
    )


def test_calendar_full_sync_keeps_window_across_pages():
    poller = GoogleCalendarPoller()
    request = poller.build_request({"access_token": "tok"}, {})
    cursor = dict(request.cursor_hint)
    result = poller.parse_response({"items": [], "nextPageToken": "page-2"}, cursor)
    assert result.next_cursor["window_start"] == request.params["timeMin"]
    assert result.next_cursor["page_token"] == "page-2"
    # The next request stays on the same window, not a freshly computed one.
    next_request = poller.build_request({"access_token": "tok"}, result.next_cursor)
    assert next_request.params["timeMin"] == request.params["timeMin"]


# ----------------------------------------------------------------------
# Microsoft Outlook / Graph
# ----------------------------------------------------------------------


def test_outlook_builds_delta_request_and_uses_delta_link():
    poller = MicrosoftOutlookPoller(options={"folder": "Inbox", "max_results": 25})
    first = poller.build_request(
        {"access_token": "graph-token", "refresh_token": "delegated"}, {}
    )
    assert first.url == (
        "https://graph.microsoft.com/v1.0/me/mailFolders/Inbox/messages/delta"
    )
    assert first.params["$top"] == 25
    assert "receivedDateTime" in first.params["$select"]
    assert first.headers["Authorization"] == "Bearer graph-token"

    delta = "https://graph.microsoft.com/v1.0/me/mailFolders/Inbox/messages/delta?$deltatoken=abc"
    resumed = poller.build_request({"access_token": "graph-token"}, {"delta_link": delta})
    assert resumed.url == delta
    assert resumed.params == {}


def test_outlook_app_only_requires_mailbox_and_builds_user_path():
    poller = MicrosoftOutlookPoller(options={"mailbox": "alerts@example.com"})
    request = poller.build_request({"access_token": "graph-token"}, {})
    assert request.url == (
        "https://graph.microsoft.com/v1.0/users/alerts%40example.com/"
        "mailFolders/Inbox/messages/delta"
    )

    with pytest.raises(PollingError) as excinfo:
        MicrosoftOutlookPoller().build_request({"access_token": "graph-token"}, {})
    assert excinfo.value.code == ConnectorErrorCode.NOT_CONFIGURED.value


def test_outlook_rejects_non_graph_delta_link():
    poller = MicrosoftOutlookPoller()
    with pytest.raises(PollingError) as excinfo:
        poller.build_request(
            {"access_token": "tok"},
            {"delta_link": "https://evil.example/v1.0/me/messages?$deltatoken=x"},
        )
    assert excinfo.value.code == ConnectorErrorCode.BAD_REQUEST.value


def test_outlook_parses_delta_link_removals_and_next_link():
    poller = MicrosoftOutlookPoller()
    delta_link = "https://graph.microsoft.com/v1.0/me/mailFolders/Inbox/messages/delta?$deltatoken=next"
    result = poller.parse_response(
        {
            "value": [
                {"id": "m1", "subject": "hello", "lastModifiedDateTime": "v1"},
                {"id": "m2", "@removed": {"reason": "deleted"}},
            ],
            "@odata.deltaLink": delta_link,
        }
    )
    assert [item["id"] for item in result.items] == ["m1"]
    assert result.metadata["removed_count"] == 1
    assert result.next_cursor == {"delta_link": delta_link}

    paged = poller.parse_response(
        {
            "value": [{"id": "m3"}],
            "@odata.nextLink": "https://graph.microsoft.com/v1.0/me/mailFolders/Inbox/messages/delta?$skiptoken=x",
        },
        {"delta_link": delta_link},
    )
    assert paged.next_cursor["delta_link"] == delta_link
    assert paged.next_cursor["next_link"].endswith("$skiptoken=x")

    assert (
        poller.dedupe_key({"id": "m1", "lastModifiedDateTime": "v1"})
        == poller.dedupe_key({"id": "m1", "lastModifiedDateTime": "v2"})
        == "outlook:message:m1"
    )


@pytest.mark.asyncio
async def test_outlook_client_credentials_request_construction():
    client = FakeHttpClient(
        FakeResponse(200, payload={"access_token": "graph-fresh", "expires_in": 3600})
    )
    poller = MicrosoftOutlookPoller(
        options={"mailbox": "alerts@example.com"}, http_client=client
    )
    creds = await poller.resolve_credentials(
        {
            "tenant_id": "contoso.onmicrosoft.com",
            "client_id": "client-id",
            "client_secret": "client-secret",
        }
    )
    assert creds["access_token"] == "graph-fresh"
    token_request = client.requests[0]
    assert token_request["url"] == (
        "https://login.microsoftonline.com/contoso.onmicrosoft.com/oauth2/v2.0/token"
    )
    assert "grant_type=client_credentials" in token_request["data"]
    assert "scope=https%3A%2F%2Fgraph.microsoft.com%2F.default" in token_request["data"]

    request = poller.build_request(creds, {})
    assert request.headers["Authorization"] == "Bearer graph-fresh"


@pytest.mark.asyncio
async def test_outlook_refresh_grant_uses_refresh_token():
    client = FakeHttpClient(
        FakeResponse(200, payload={"access_token": "graph-refreshed", "expires_in": 3600})
    )
    poller = MicrosoftOutlookPoller(http_client=client)
    creds = await poller.resolve_credentials(
        {
            "tenant_id": "contoso.onmicrosoft.com",
            "client_id": "client-id",
            "client_secret": "client-secret",
            "refresh_token": "refresh-graph",
        }
    )
    assert creds["access_token"] == "graph-refreshed"
    assert "grant_type=refresh_token" in client.requests[0]["data"]
    assert "refresh_token=refresh-graph" in client.requests[0]["data"]


@pytest.mark.asyncio
async def test_outlook_missing_credential_fails_without_http():
    client = FakeHttpClient()
    poller = MicrosoftOutlookPoller(http_client=client)
    with pytest.raises(PollingError) as excinfo:
        await poller.resolve_credentials({"tenant_id": "contoso"})
    assert excinfo.value.code == ConnectorErrorCode.NOT_CONFIGURED.value
    assert client.requests == []


def test_outlook_410_marks_cursor_for_reset():
    with pytest.raises(PollingError) as excinfo:
        raise_for_status(
            FakeResponse(410, payload={"error": {"message": "Resync required"}}),
            "microsoft_graph",
            reset_on=(410,),
        )
    assert excinfo.value.reset_cursor is True
    assert excinfo.value.retryable is True


# ----------------------------------------------------------------------
# IMAP
# ----------------------------------------------------------------------


def _raw_email(message_id: str, subject: str, body: str) -> bytes:
    message = EmailMessage()
    message["Message-ID"] = message_id
    message["From"] = "alerts@example.com"
    message["To"] = "inbox@example.com"
    message["Subject"] = subject
    message.set_content(body)
    return message.as_bytes()


class FakeImap:
    def __init__(
        self,
        messages: dict[int, bytes],
        *,
        uidvalidity: str = "777",
        fail_login: bool = False,
    ) -> None:
        self.messages = messages
        self.uidvalidity = uidvalidity
        self.fail_login = fail_login
        self.calls: list[tuple] = []

    def login(self, username, password):
        self.calls.append(("login", username, password))
        if self.fail_login:
            raise imaplib.IMAP4.error("bad credentials")
        return ("OK", [b"logged in"])

    def select(self, mailbox, readonly=True):
        self.calls.append(("select", mailbox, readonly))
        return ("OK", [str(len(self.messages)).encode()])

    def response(self, code):
        self.calls.append(("response", code))
        return ("UIDVALIDITY", [self.uidvalidity.encode()])

    def uid(self, command, *args):
        self.calls.append(("uid", command, *args))
        upper = command.upper()
        if upper == "SEARCH":
            return ("OK", [b" ".join(str(uid).encode() for uid in sorted(self.messages))])
        if upper == "FETCH":
            uid = int(args[0])
            raw = self.messages[uid]
            return ("OK", [(b"1 (UID %d RFC822 {10}" % uid, raw), b")"])
        if upper == "STORE":
            return ("OK", [b"stored"])
        return ("BAD", [b"unknown"])

    def close(self):
        self.calls.append(("close",))

    def logout(self):
        self.calls.append(("logout",))


@pytest.mark.asyncio
async def test_imap_fetches_by_uid_cursor_and_parses_messages(monkeypatch):
    fake = FakeImap(
        {
            1: _raw_email("<old@example.com>", "Old", "old body"),
            2: _raw_email("<new@example.com>", "New", "new body"),
        }
    )
    monkeypatch.setattr(native_pollers, "_imap_connect", lambda creds, timeout: fake)
    poller = EmailReadImapPoller(
        options={"folder": "INBOX", "unseen_only": True, "limit": 10}
    )
    creds = {"host": "imap.example.com", "username": "u", "password": "p"}
    result = await poller.fetch(creds, {"uidvalidity": "777", "last_uid": 1})

    assert [item["uid"] for item in result.items] == [2]
    assert result.items[0]["message_id"] == "<new@example.com>"
    assert result.items[0]["body_text"].strip() == "new body"
    assert result.next_cursor == {"mailbox": "INBOX", "uidvalidity": "777", "last_uid": 2}
    assert result.metadata["uidvalidity_reset"] is False

    search = [call for call in fake.calls if call[0] == "uid" and call[1] == "SEARCH"]
    assert search == [("uid", "SEARCH", None, "UNSEEN")]
    select = [call for call in fake.calls if call[0] == "select"]
    assert select == [("select", '"INBOX"', True)]
    assert fake.calls[-1][0] == "logout"


@pytest.mark.asyncio
async def test_imap_limit_drains_backlog_oldest_first(monkeypatch):
    fake = FakeImap(
        {
            1: _raw_email("<m1@example.com>", "One", "1"),
            2: _raw_email("<m2@example.com>", "Two", "2"),
            3: _raw_email("<m3@example.com>", "Three", "3"),
        }
    )
    monkeypatch.setattr(native_pollers, "_imap_connect", lambda creds, timeout: fake)
    poller = EmailReadImapPoller(options={"limit": 2})
    first = await poller.fetch(
        {"host": "imap.example.com", "username": "u", "password": "p"}, {}
    )
    assert [item["uid"] for item in first.items] == [1, 2]
    assert first.next_cursor["last_uid"] == 2

    second = await poller.fetch(
        {"host": "imap.example.com", "username": "u", "password": "p"},
        first.next_cursor,
    )
    assert [item["uid"] for item in second.items] == [3]
    assert second.next_cursor["last_uid"] == 3


def test_imap_build_request_has_no_password_in_url():
    poller = EmailReadImapPoller(options={"folder": "Alerts", "limit": 5})
    request = poller.build_request(
        {
            "host": "imap.example.com",
            "port": 993,
            "username": "user@example.com",
            "password": "secret",
            "use_tls": True,
        },
        {"uidvalidity": "10", "last_uid": 4},
    )
    assert request.transport == "imap"
    assert request.url == "imaps://imap.example.com:993/Alerts"
    assert "secret" not in request.url
    assert request.params["criteria"] == "UNSEEN"
    assert request.params["last_uid"] == 4
    assert request.params["uidvalidity"] == "10"


def test_imap_missing_credentials_is_typed_failure():
    with pytest.raises(PollingError) as excinfo:
        EmailReadImapPoller().build_request({"host": "imap.example.com"}, {})
    assert excinfo.value.code == ConnectorErrorCode.NOT_CONFIGURED.value


@pytest.mark.asyncio
async def test_imap_uidvalidity_change_resets_cursor(monkeypatch):
    fake = FakeImap({1: _raw_email("<m@example.com>", "S", "B")}, uidvalidity="888")
    monkeypatch.setattr(native_pollers, "_imap_connect", lambda creds, timeout: fake)
    poller = EmailReadImapPoller()
    result = await poller.fetch(
        {"host": "imap.example.com", "username": "u", "password": "p"},
        {"uidvalidity": "777", "last_uid": 50},
    )
    assert result.metadata["uidvalidity_reset"] is True
    assert [item["uid"] for item in result.items] == [1]
    assert result.next_cursor["uidvalidity"] == "888"
    assert result.next_cursor["last_uid"] == 1


@pytest.mark.asyncio
async def test_imap_login_failure_is_auth_failure(monkeypatch):
    fake = FakeImap({}, fail_login=True)
    monkeypatch.setattr(native_pollers, "_imap_connect", lambda creds, timeout: fake)
    poller = EmailReadImapPoller()
    with pytest.raises(PollingError) as excinfo:
        await poller.fetch(
            {"host": "imap.example.com", "username": "u", "password": "wrong"}, {}
        )
    assert excinfo.value.code == ConnectorErrorCode.AUTH_FAILED.value
    assert excinfo.value.retryable is False


def test_imap_dedupe_prefers_message_id():
    poller = EmailReadImapPoller()
    assert poller.dedupe_key({"message_id": "<a@example.com>"}) == (
        "imap:message:<a@example.com>"
    )
    assert poller.dedupe_key({"message_id": "<a@example.com>"}) != poller.dedupe_key(
        {"message_id": "<b@example.com>"}
    )


# ----------------------------------------------------------------------
# RSS / Atom
# ----------------------------------------------------------------------


RSS_XML = b"""<?xml version="1.0"?>
<rss version="2.0">
  <channel>
    <title>Alerts</title>
    <item>
      <title>First</title>
      <link>https://example.com/first</link>
      <guid>guid-1</guid>
      <description>hello</description>
      <pubDate>Mon, 01 Jan 2026 00:00:00 GMT</pubDate>
    </item>
  </channel>
</rss>
"""

ATOM_XML = b"""<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Atom feed</title>
  <entry>
    <id>tag:example.com,2026:1</id>
    <title>Atom entry</title>
    <link rel="alternate" href="https://example.com/atom-entry"/>
    <summary>summary text</summary>
    <updated>2026-01-01T00:00:00Z</updated>
    <author><name>Alerts</name></author>
  </entry>
</feed>
"""


def test_rss_builds_conditional_get_and_rejects_bad_urls():
    poller = RssFeedReadPoller(
        options={"url": "https://example.com/feed.xml", "timeout_seconds": 10}
    )
    request = poller.build_request(
        {},
        {"etag": '"v1"', "last_modified": "Mon, 01 Jan 2026 00:00:00 GMT"},
    )
    assert request.url == "https://example.com/feed.xml"
    assert request.headers["If-None-Match"] == '"v1"'
    assert request.headers["If-Modified-Since"] == "Mon, 01 Jan 2026 00:00:00 GMT"

    with pytest.raises(PollingError) as ftp:
        RssFeedReadPoller(options={"url": "ftp://example.com/feed"}).build_request({}, {})
    assert ftp.value.code == ConnectorErrorCode.BAD_REQUEST.value

    with pytest.raises(PollingError) as credentials:
        RssFeedReadPoller(
            options={"url": "https://user:pass@example.com/feed.xml"}
        ).build_request({}, {})
    assert credentials.value.code == ConnectorErrorCode.BAD_REQUEST.value


def test_rss_parses_rss_and_atom():
    poller = RssFeedReadPoller()
    rss = poller.parse_response(
        {"content": RSS_XML, "headers": {"ETag": '"v2"'}}
    )
    assert rss.items[0]["title"] == "First"
    assert rss.items[0]["link"] == "https://example.com/first"
    assert rss.items[0]["guid"] == "guid-1"
    assert rss.next_cursor == {"etag": '"v2"'}

    atom = poller.parse_response(ATOM_XML)
    assert atom.items[0]["title"] == "Atom entry"
    assert atom.items[0]["link"] == "https://example.com/atom-entry"
    assert atom.items[0]["guid"] == "tag:example.com,2026:1"
    assert atom.items[0]["author"] == "Alerts"

    assert poller.dedupe_key({"guid": "g1"}) == poller.dedupe_key({"guid": "g1"})
    assert poller.dedupe_key({"guid": "g1"}) != poller.dedupe_key({"guid": "g2"})
    assert poller.dedupe_key({"link": "https://example.com/a"}) != poller.dedupe_key(
        {"link": "https://example.com/b"}
    )


def test_rss_invalid_xml_is_a_non_retryable_error():
    with pytest.raises(PollingError) as excinfo:
        RssFeedReadPoller().parse_response(b"<rss><channel>")
    assert excinfo.value.code == ConnectorErrorCode.PROVIDER_ERROR.value
    assert excinfo.value.retryable is False


@pytest.mark.asyncio
async def test_rss_304_preserves_cursor_without_items():
    client = FakeHttpClient(
        FakeResponse(304, headers={"ETag": '"v1"'}, content=b"")
    )
    poller = RssFeedReadPoller(
        options={"url": "https://example.com/feed.xml"}, http_client=client
    )
    result = await poller.fetch({}, {"etag": '"v1"'})
    assert result.items == []
    assert result.next_cursor == {"etag": '"v1"'}
    assert result.metadata["not_modified"] is True
    assert client.requests[0]["headers"]["If-None-Match"] == '"v1"'


@pytest.mark.asyncio
async def test_rss_fetch_advances_etag():
    client = FakeHttpClient(
        FakeResponse(200, content=RSS_XML, headers={"ETag": '"v2"'})
    )
    poller = RssFeedReadPoller(
        options={"url": "https://example.com/feed.xml"}, http_client=client
    )
    result = await poller.fetch({}, {})
    assert [item["guid"] for item in result.items] == ["guid-1"]
    assert result.next_cursor == {"etag": '"v2"'}


# ----------------------------------------------------------------------
# Unsupported keys
# ----------------------------------------------------------------------


def test_no_first_wave_pollers_remain_unsupported():
    # Phase 51 W34 registered the final outstanding poller (Microsoft Teams),
    # leaving no unsupported keys in the shared polling runtime.
    assert UNSUPPORTED_NATIVE_POLLERS == {}
    assert "microsoft_teams_trigger" in NATIVE_POLLER_NODE_TYPES
    assert validate_native_poller_key("microsoft_teams_trigger") is True
