"""Focused tests for the Phase 49 W32 Microsoft Teams native poller.

Every Graph response is faked.  The tests assert per-target delta cursor
isolation, 410 resync that only touches the affected target, pagination,
message-id dedupe, silent baselines, app-only mailbox chat filtering and
credential failures.
"""

from __future__ import annotations

import time
from urllib.parse import parse_qs

import pytest

from app.connectors import ConnectorErrorCode

# Import the node registry before the native polling node modules so the
# built-in loader completes instead of re-entering a partially initialized
# module (same ordering as the earlier native poller tests).
from app.nodes.registry import NODE_REGISTRY
from app.triggers import native_pollers as base_native_pollers
from app.triggers import registry as trigger_registry
from app.triggers.native_pollers import (
    PollingError,
    bootstrap_native_cursor,
    decode_cursor,
    encode_cursor,
    get_native_poller,
    poller_options_from_node,
    reset_token_cache,
    validate_native_poller_key,
)
from app.triggers.native_teams_poller import (
    TEAMS_NODE_OPTION_FIELDS,
    TEAMS_POLLER_KEY,
    TEAMS_POLLERS,
    MicrosoftTeamsPoller,
    MicrosoftTeamsTriggerParams,
    TeamsTarget,
    register_teams_native_pollers,
    teams_native_polling_node_classes,
    unregister_teams_native_pollers,
)

GRAPH = "https://graph.microsoft.com/v1.0"


# The shared API harness normally truncates every table before each test.
# These unit tests fake every transport and do not need a database.
@pytest.fixture(scope="session", autouse=True)
def _pg_harness():
    yield {"cleanup_engine": None}


@pytest.fixture(autouse=True)
def _clean_db():
    yield


@pytest.fixture(autouse=True)
def _isolated_token_cache(monkeypatch):
    reset_token_cache()

    async def _allow_public_url(*args, **kwargs):
        return None

    monkeypatch.setattr("app.security.ssrf.assert_public_url", _allow_public_url)
    yield
    reset_token_cache()


@pytest.fixture
def restore_shared_registry():
    from app.nodes import native_polling_triggers as node_module
    from app.triggers import registry as trigger_registry

    pollers = dict(base_native_pollers._POLLERS)
    node_types = dict(base_native_pollers.NATIVE_POLLER_NODE_TYPES)
    option_fields = dict(base_native_pollers._NODE_OPTION_FIELDS)
    unsupported = dict(base_native_pollers.UNSUPPORTED_NATIVE_POLLERS)
    node_classes = tuple(node_module.NATIVE_POLLING_NODE_CLASSES)
    registry = dict(NODE_REGISTRY)
    poll_types = set(trigger_registry.POLL_TRIGGER_TYPES)
    trigger_types = set(trigger_registry.TRIGGER_NODE_TYPES)
    yield
    base_native_pollers._POLLERS.clear()
    base_native_pollers._POLLERS.update(pollers)
    base_native_pollers.NATIVE_POLLER_NODE_TYPES.clear()
    base_native_pollers.NATIVE_POLLER_NODE_TYPES.update(node_types)
    base_native_pollers._NODE_OPTION_FIELDS.clear()
    base_native_pollers._NODE_OPTION_FIELDS.update(option_fields)
    base_native_pollers.UNSUPPORTED_NATIVE_POLLERS.clear()
    base_native_pollers.UNSUPPORTED_NATIVE_POLLERS.update(unsupported)
    node_module.NATIVE_POLLING_NODE_CLASSES = node_classes
    NODE_REGISTRY.clear()
    NODE_REGISTRY.update(registry)
    trigger_registry.POLL_TRIGGER_TYPES.clear()
    trigger_registry.POLL_TRIGGER_TYPES.update(poll_types)
    trigger_registry.TRIGGER_NODE_TYPES.clear()
    trigger_registry.TRIGGER_NODE_TYPES.update(trigger_types)


# ----------------------------------------------------------------------
# Fakes and helpers
# ----------------------------------------------------------------------


class FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        *,
        payload=None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self._payload = payload
        self.headers = dict(headers or {})

    def json(self):
        if isinstance(self._payload, BaseException):
            raise self._payload
        if self._payload is None:
            raise ValueError("no JSON payload")
        return self._payload


class FakeHttpClient:
    def __init__(self, *responses) -> None:
        self.responses = list(responses)
        self.requests: list[dict] = []

    async def request(self, method: str, url: str, **kwargs):
        self.requests.append({"method": method, "url": url, **kwargs})
        if not self.responses:
            raise AssertionError(f"unexpected HTTP request: {method} {url}")
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response

    async def aclose(self) -> None:
        return None


def delegated_credentials() -> dict:
    return {
        "access_token": "delegated-token",
        "expires_at": time.time() + 3600,
        "refresh_token": "refresh-token",
        "tenant_id": "contoso.onmicrosoft.com",
        "client_id": "client-id",
        "client_secret": "client-secret",
    }


def app_credentials() -> dict:
    return {
        "access_token": "app-token",
        "expires_at": time.time() + 3600,
        "tenant_id": "contoso.onmicrosoft.com",
        "client_id": "client-id",
        "client_secret": "client-secret",
    }


def channel(team_id: str, channel_id: str) -> dict:
    return {"team_id": team_id, "channel_id": channel_id}


def channel_key(team_id: str, channel_id: str) -> str:
    return TeamsTarget(kind="channel", team_id=team_id, channel_id=channel_id).key


def chat_key(chat_id: str) -> str:
    return TeamsTarget(kind="chat", chat_id=chat_id).key


def message(message_id: str, chat_id: str | None = None, **extra) -> dict:
    item = {
        "id": message_id,
        "messageType": "message",
        "createdDateTime": "2026-01-01T00:00:00Z",
        "body": {"contentType": "text", "content": message_id},
    }
    if chat_id:
        item["chatId"] = chat_id
    item.update(extra)
    return item


def channel_delta(team_id: str, channel_id: str, token: str) -> str:
    return (
        f"{GRAPH}/teams/{team_id}/channels/{channel_id}/messages/delta"
        f"?$deltatoken={token}"
    )


def chat_delta(chat_id: str, token: str) -> str:
    return f"{GRAPH}/chats/{chat_id}/messages/delta?$deltatoken={token}"


def mailbox_delta(mailbox: str, token: str) -> str:
    return (
        f"{GRAPH}/users/{mailbox}/chats/getAllMessages/delta"
        f"?$deltatoken={token}"
    )


def cursor_entry(
    kind: str,
    *,
    team_id: str = "",
    channel_id: str = "",
    chat_id: str = "",
    delta_link: str = "",
    next_link: str = "",
    bootstrap: bool = False,
    mailbox: str = "",
) -> dict:
    entry: dict = {"kind": kind}
    if kind == "channel":
        entry["team_id"] = team_id
        entry["channel_id"] = channel_id
    else:
        entry["chat_id"] = chat_id
        if mailbox:
            entry["mailbox"] = mailbox
            entry["stream"] = "mailbox_chats"
    if delta_link:
        entry["delta_link"] = delta_link
    if next_link:
        entry["next_link"] = next_link
    if bootstrap:
        entry["bootstrap"] = True
    return entry


def cursor_for(entries: dict[str, dict]) -> dict:
    return {"version": 1, "targets": dict(entries)}


# ----------------------------------------------------------------------
# Request construction and schema
# ----------------------------------------------------------------------


def test_teams_builds_channel_and_chat_delta_requests_without_endpoint_url():
    poller = MicrosoftTeamsPoller(
        options={
            "targets": [
                channel("team-1", "channel-1"),
                "19:abc@thread.v2",
            ],
            "mailbox": "user@contoso.com",
        }
    )
    request = poller.build_request(delegated_credentials(), {})
    assert request.url == (
        f"{GRAPH}/teams/team-1/channels/channel-1/messages/delta"
    )
    assert request.params == {"$top": 50}
    assert request.headers["Authorization"] == "Bearer delegated-token"

    delta = channel_delta("team-1", "channel-1", "a0")
    resumed = poller.build_request(
        delegated_credentials(), {"delta_link": delta}
    )
    assert resumed.url == delta
    assert resumed.params == {}

    chat_delta_link = chat_delta("19:abc@thread.v2", "chat0")
    selected = poller.build_request(
        delegated_credentials(),
        {
            "targets": {
                chat_key("19:abc@thread.v2"): {
                    "kind": "chat",
                    "chat_id": "19:abc@thread.v2",
                    "delta_link": chat_delta_link,
                }
            },
            "_teams_target_key": chat_key("19:abc@thread.v2"),
        },
    )
    assert selected.url == chat_delta_link

    app_poller = MicrosoftTeamsPoller(
        options={"targets": ["19:abc@thread.v2"], "mailbox": "user@contoso.com"}
    )
    app_request = app_poller.build_request(app_credentials(), {})
    assert app_request.url == (
        f"{GRAPH}/users/user%40contoso.com/chats/getAllMessages/delta"
    )
    assert app_request.headers["Authorization"] == "Bearer app-token"

    guest = MicrosoftTeamsPoller(
        options={
            "targets": ["19:abc@thread.v2"],
            "mailbox": "user_domain.com#EXT#@tenant.onmicrosoft.com",
        }
    )
    guest_request = guest.build_request(app_credentials(), {})
    assert (
        "user_domain.com%23EXT%23%40tenant.onmicrosoft.com"
        in guest_request.url
    )

    schema = MicrosoftTeamsTriggerParams.model_json_schema()
    assert "endpoint_url" not in schema["properties"]
    assert {"targets", "mailbox", "max_results", "max_pages"} <= set(
        schema["properties"]
    )
    params = MicrosoftTeamsTriggerParams(
        targets=[{"team_id": "team-1", "channel_id": "channel-1"}],
        mailbox="user@contoso.com",
    )
    assert params.targets[0].channel_id == "channel-1"


def test_teams_rejects_invalid_or_ambiguous_targets():
    with pytest.raises(PollingError) as missing:
        MicrosoftTeamsPoller(options={}).build_request(delegated_credentials(), {})
    assert getattr(missing.value, "code", "") == ConnectorErrorCode.NOT_CONFIGURED.value

    with pytest.raises(PollingError) as partial:
        MicrosoftTeamsPoller(
            options={"targets": [{"team_id": "team-1"}]}
        ).build_request(delegated_credentials(), {})
    assert getattr(partial.value, "code", "") == ConnectorErrorCode.NOT_CONFIGURED.value

    with pytest.raises(PollingError) as ambiguous:
        MicrosoftTeamsPoller(
            options={
                "targets": [
                    {
                        "team_id": "team-1",
                        "channel_id": "channel-1",
                        "chat_id": "chat-1",
                    }
                ]
            }
        ).build_request(delegated_credentials(), {})
    assert getattr(ambiguous.value, "code", "") == ConnectorErrorCode.NOT_CONFIGURED.value


# ----------------------------------------------------------------------
# Per-target cursor isolation, pagination and dedupe
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_polls_each_target_with_its_own_cursor_and_paginates():
    a0 = channel_delta("team-1", "channel-1", "a0")
    a1 = (
        f"{GRAPH}/teams/team-1/channels/channel-1/messages/delta"
        "?$skiptoken=a1"
    )
    a2 = channel_delta("team-1", "channel-1", "a2")
    b0 = channel_delta("team-2", "channel-2", "b0")
    b1 = channel_delta("team-2", "channel-2", "b1")

    client = FakeHttpClient(
        FakeResponse(
            200,
            payload={
                "value": [message("m1", team_id="wrong")],
                "@odata.nextLink": a1,
            },
        ),
        FakeResponse(
            200,
            payload={
                "value": [message("m1"), message("m2")],
                "@odata.deltaLink": a2,
            },
        ),
        FakeResponse(
            200,
            payload={"value": [message("m3")], "@odata.deltaLink": b1},
        ),
    )
    poller = MicrosoftTeamsPoller(
        options={
            "targets": [
                channel("team-1", "channel-1"),
                channel("team-2", "channel-2"),
            ]
        },
        http_client=client,
    )
    cursor = cursor_for(
        {
            channel_key("team-1", "channel-1"): cursor_entry(
                "channel",
                team_id="team-1",
                channel_id="channel-1",
                delta_link=a0,
            ),
            channel_key("team-2", "channel-2"): cursor_entry(
                "channel",
                team_id="team-2",
                channel_id="channel-2",
                delta_link=b0,
            ),
        }
    )

    result = await poller.fetch(delegated_credentials(), cursor)

    assert [item["id"] for item in result.items] == ["m1", "m2", "m3"]
    assert result.items[0]["target_key"] == channel_key("team-1", "channel-1")
    assert result.items[0]["team_id"] == "team-1"
    assert result.items[0]["channel_id"] == "channel-1"
    assert result.items[2]["team_id"] == "team-2"
    assert [request["url"] for request in client.requests] == [a0, a1, b0]
    assert result.metadata["pages"] == 3
    assert result.metadata["duplicate_count"] == 1
    assert result.metadata["resynced_targets"] == []

    targets = result.next_cursor["targets"]
    assert targets[channel_key("team-1", "channel-1")]["delta_link"] == a2
    assert targets[channel_key("team-2", "channel-2")]["delta_link"] == b1
    assert "next_link" not in targets[channel_key("team-1", "channel-1")]
    # A did not overwrite B's cursor or vice versa.
    assert targets[channel_key("team-1", "channel-1")]["delta_link"] != targets[
        channel_key("team-2", "channel-2")
    ]["delta_link"]

    # A page in flight keeps the round's delta link for observability while
    # the continuation is the next request.
    paged = poller.parse_response(
        {"value": [], "@odata.nextLink": a1},
        {"kind": "channel", "delta_link": a0},
    )
    assert paged.next_cursor["delta_link"] == a0
    assert paged.next_cursor["next_link"] == a1
    assert poller.build_request(
        delegated_credentials(), paged.next_cursor
    ).url == a1


@pytest.mark.asyncio
async def test_410_resets_only_the_affected_target_and_rebaselines_next_poll():
    a0 = channel_delta("team-1", "channel-1", "a0")
    a1 = (
        f"{GRAPH}/teams/team-1/channels/channel-1/messages/delta"
        "?$skiptoken=a1"
    )
    a2 = channel_delta("team-1", "channel-1", "a2")
    b0 = channel_delta("team-2", "channel-2", "b0")
    b1 = channel_delta("team-2", "channel-2", "b1")
    b2 = channel_delta("team-2", "channel-2", "b2")

    client = FakeHttpClient(
        FakeResponse(410, payload={"error": {"message": "resync required"}}),
        FakeResponse(
            200,
            payload={"value": [message("new-b")], "@odata.deltaLink": b1},
        ),
    )
    poller = MicrosoftTeamsPoller(
        options={
            "targets": [
                channel("team-1", "channel-1"),
                channel("team-2", "channel-2"),
            ]
        },
        http_client=client,
    )
    cursor = cursor_for(
        {
            channel_key("team-1", "channel-1"): cursor_entry(
                "channel",
                team_id="team-1",
                channel_id="channel-1",
                delta_link=a0,
            ),
            channel_key("team-2", "channel-2"): cursor_entry(
                "channel",
                team_id="team-2",
                channel_id="channel-2",
                delta_link=b0,
            ),
        }
    )

    result = await poller.fetch(delegated_credentials(), cursor)

    assert [item["id"] for item in result.items] == ["new-b"]
    assert result.metadata["resynced_targets"] == [
        channel_key("team-1", "channel-1")
    ]
    # No extra request was made for A; only B was polled after the 410.
    assert [request["url"] for request in client.requests] == [a0, b0]

    targets = result.next_cursor["targets"]
    a_entry = targets[channel_key("team-1", "channel-1")]
    b_entry = targets[channel_key("team-2", "channel-2")]
    assert "delta_link" not in a_entry
    assert "next_link" not in a_entry
    assert a_entry["bootstrap"] is True
    assert a_entry["reset_count"] == 1
    assert a_entry.get("resynced_at")
    # B kept its independent cursor and advanced normally.
    assert b_entry["delta_link"] == b1
    assert "reset_count" not in b_entry

    # The next poll takes a silent baseline for A while B keeps advancing.
    next_client = FakeHttpClient(
        FakeResponse(
            200,
            payload={"value": [message("old-a1")], "@odata.nextLink": a1},
        ),
        FakeResponse(
            200,
            payload={"value": [message("old-a2")], "@odata.deltaLink": a2},
        ),
        FakeResponse(
            200,
            payload={"value": [message("new-b2")], "@odata.deltaLink": b2},
        ),
    )
    poller.http_client = next_client
    resumed = await poller.fetch(delegated_credentials(), result.next_cursor)

    assert [item["id"] for item in resumed.items] == ["new-b2"]
    resumed_targets = resumed.next_cursor["targets"]
    a_resumed = resumed_targets[channel_key("team-1", "channel-1")]
    b_resumed = resumed_targets[channel_key("team-2", "channel-2")]
    assert a_resumed["delta_link"] == a2
    assert "bootstrap" not in a_resumed
    assert a_resumed["reset_count"] == 1
    assert b_resumed["delta_link"] == b2
    assert [request["url"] for request in next_client.requests] == [
        f"{GRAPH}/teams/team-1/channels/channel-1/messages/delta",
        a1,
        b1,
    ]


@pytest.mark.asyncio
async def test_initial_cursor_is_a_silent_baseline_then_new_messages_only(
    restore_shared_registry,
):
    a0 = (
        f"{GRAPH}/teams/team-1/channels/channel-1/messages/delta"
        "?$skiptoken=a0"
    )
    a1 = channel_delta("team-1", "channel-1", "a1")
    a2 = channel_delta("team-1", "channel-1", "a2")
    b0 = channel_delta("team-2", "channel-2", "b0")
    b1 = channel_delta("team-2", "channel-2", "b1")

    initial_client = FakeHttpClient(
        FakeResponse(
            200,
            payload={"value": [message("old-a0")], "@odata.nextLink": a0},
        ),
        FakeResponse(
            200,
            payload={"value": [message("old-a1")], "@odata.deltaLink": a1},
        ),
        FakeResponse(
            200,
            payload={"value": [message("old-b")], "@odata.deltaLink": b0},
        ),
    )
    poller = MicrosoftTeamsPoller(
        options={
            "targets": [
                channel("team-1", "channel-1"),
                channel("team-2", "channel-2"),
            ]
        },
        http_client=initial_client,
    )
    cursor = await poller.initial_cursor(delegated_credentials())

    assert cursor["targets"][channel_key("team-1", "channel-1")][
        "delta_link"
    ] == a1
    assert cursor["targets"][channel_key("team-2", "channel-2")][
        "delta_link"
    ] == b0
    assert all(
        "bootstrap" not in entry for entry in cursor["targets"].values()
    )

    fetch_client = FakeHttpClient(
        FakeResponse(
            200,
            payload={"value": [message("new-a")], "@odata.deltaLink": a2},
        ),
        FakeResponse(
            200,
            payload={"value": [message("new-b")], "@odata.deltaLink": b1},
        ),
    )
    poller.http_client = fetch_client
    result = await poller.fetch(delegated_credentials(), cursor)

    assert [item["id"] for item in result.items] == ["new-a", "new-b"]
    assert "old-a0" not in {item["id"] for item in result.items}
    assert result.metadata["baseline_targets"] == []

    # Bootstrap through the registry returns a multi-target cursor, not a
    # single uniform delta link.
    register_teams_native_pollers()
    poller.http_client = FakeHttpClient(
        FakeResponse(200, payload={"@odata.deltaLink": a1}),
        FakeResponse(200, payload={"@odata.deltaLink": b0}),
    )
    bootstrapped = await bootstrap_native_cursor(
        TEAMS_POLLER_KEY,
        credentials=delegated_credentials(),
        options={
            "targets": [
                channel("team-1", "channel-1"),
                channel("team-2", "channel-2"),
            ]
        },
        http_client=poller.http_client,
    )
    assert isinstance(
        bootstrapped["targets"][channel_key("team-1", "channel-1")], dict
    )
    assert isinstance(
        bootstrapped["targets"][channel_key("team-2", "channel-2")], dict
    )


@pytest.mark.asyncio
async def test_minimal_cursor_entry_takes_a_silent_baseline():
    link = channel_delta("team-1", "channel-1", "baseline")
    client = FakeHttpClient(
        FakeResponse(
            200,
            payload={"value": [message("historical")], "@odata.deltaLink": link},
        )
    )
    poller = MicrosoftTeamsPoller(
        options={"targets": [channel("team-1", "channel-1")]},
        http_client=client,
    )
    key = channel_key("team-1", "channel-1")
    result = await poller.fetch(
        delegated_credentials(),
        cursor_for({key: {}}),
    )

    assert result.items == []
    assert result.next_cursor["targets"][key]["delta_link"] == link
    assert result.next_cursor["targets"][key]["kind"] == "channel"
    assert "bootstrap" not in result.next_cursor["targets"][key]


@pytest.mark.asyncio
async def test_message_id_dedupe_spans_pages_and_response_items():
    d0 = channel_delta("team-1", "channel-1", "d0")
    d1 = (
        f"{GRAPH}/teams/team-1/channels/channel-1/messages/delta"
        "?$skiptoken=d1"
    )
    d2 = channel_delta("team-1", "channel-1", "d2")
    client = FakeHttpClient(
        FakeResponse(
            200,
            payload={
                "value": [message("m1"), message("m1"), message("m2")],
                "@odata.nextLink": d1,
            },
        ),
        FakeResponse(
            200,
            payload={"value": [message("m1"), message("m3")], "@odata.deltaLink": d2},
        ),
    )
    poller = MicrosoftTeamsPoller(
        options={"targets": [channel("team-1", "channel-1")]},
        http_client=client,
    )

    result = await poller.fetch(
        delegated_credentials(),
        cursor_for(
            {
                channel_key("team-1", "channel-1"): cursor_entry(
                    "channel",
                    team_id="team-1",
                    channel_id="channel-1",
                    delta_link=d0,
                )
            }
        ),
    )

    assert [item["id"] for item in result.items] == ["m1", "m2", "m3"]
    assert result.metadata["duplicate_count"] == 2

    parsed = poller.parse_response(
        {
            "value": [message("m1"), message("m1"), message("m2")],
            "@odata.deltaLink": d2,
        },
        {"delta_link": d0, "kind": "channel"},
    )
    assert [item["id"] for item in parsed.items] == ["m1", "m2"]
    assert parsed.metadata["duplicate_count"] == 1
    assert parsed.next_cursor["delta_link"] == d2
    assert "next_link" not in parsed.next_cursor

    # A bare page is tolerated by the public parser but does not leave a
    # consumed continuation behind to loop on.
    bare = poller.parse_response(
        {"value": [message("m4")]},
        {"delta_link": d0, "next_link": d1},
    )
    assert [item["id"] for item in bare.items] == ["m4"]
    assert bare.next_cursor["delta_link"] == d0
    assert "next_link" not in bare.next_cursor

    # A single-target cursor map is unambiguous and is updated in place.
    single = poller.parse_response(
        {"value": [], "@odata.deltaLink": d2},
        cursor_for(
            {
                channel_key("team-1", "channel-1"): cursor_entry(
                    "channel",
                    team_id="team-1",
                    channel_id="channel-1",
                    delta_link=d0,
                )
            }
        ),
    )
    assert single.next_cursor["delta_link"] == d2
    assert single.next_cursor["channel_id"] == "channel-1"


def test_dedupe_key_includes_message_and_target_identity():
    poller = MicrosoftTeamsPoller()
    first = {
        "id": "m1",
        "target_key": channel_key("team-1", "channel-1"),
        "team_id": "team-1",
        "channel_id": "channel-1",
    }
    second = {
        "id": "m1",
        "target_key": channel_key("team-2", "channel-2"),
        "team_id": "team-2",
        "channel_id": "channel-2",
    }
    assert poller.dedupe_key(first) != poller.dedupe_key(second)
    assert poller.dedupe_key(first) == poller.dedupe_key(dict(first))
    assert poller.dedupe_key({"id": "m1"}) == "teams:message:m1"
    assert poller.dedupe_key({"message_id": "m2"}) == "teams:message:m2"


# ----------------------------------------------------------------------
# App-only chat polling through the mailbox-wide Graph stream
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_app_only_chats_keep_isolated_cursors_and_filter_by_chat_id():
    chat_one = "19:one@thread.v2"
    chat_two = "19:two@thread.v2"
    mailbox = "user@contoso.com"
    m0 = mailbox_delta(mailbox, "mail0")
    m1 = mailbox_delta(mailbox, "mail1")
    m2 = mailbox_delta(mailbox, "mail2")
    m3 = mailbox_delta(mailbox, "mail3")

    initial_client = FakeHttpClient(
        FakeResponse(
            200,
            payload={
                "value": [message("old-one", chat_two)],
                "@odata.deltaLink": m0,
            },
        ),
        FakeResponse(
            200,
            payload={
                "value": [message("old-two", chat_one)],
                "@odata.deltaLink": m1,
            },
        ),
    )
    poller = MicrosoftTeamsPoller(
        options={"targets": [chat_one, chat_two], "mailbox": mailbox},
        http_client=initial_client,
    )
    cursor = await poller.initial_cursor(app_credentials())

    one_entry = cursor["targets"][chat_key(chat_one)]
    two_entry = cursor["targets"][chat_key(chat_two)]
    assert one_entry["delta_link"] == m0
    assert two_entry["delta_link"] == m1
    assert one_entry["stream"] == two_entry["stream"] == "mailbox_chats"
    assert one_entry["mailbox"] == two_entry["mailbox"] == mailbox

    fetch_client = FakeHttpClient(
        FakeResponse(
            200,
            payload={
                "value": [
                    message("one-new", chat_one),
                    message("not-configured", "19:other@thread.v2"),
                    message("two-in-one-stream", chat_two),
                ],
                "@odata.deltaLink": m2,
            },
        ),
        FakeResponse(
            200,
            payload={
                "value": [
                    message("two-new", chat_two),
                    message("one-other", chat_one),
                ],
                "@odata.deltaLink": m3,
            },
        ),
    )
    poller.http_client = fetch_client
    result = await poller.fetch(app_credentials(), cursor)

    assert [item["id"] for item in result.items] == [
        "one-new",
        "two-new",
    ]
    assert result.items[0]["chat_id"] == chat_one
    assert result.items[1]["chat_id"] == chat_two
    assert result.metadata["filtered_chat_count"] == 3
    assert [request["url"] for request in fetch_client.requests] == [m0, m1]
    assert all(
        request["headers"]["Authorization"] == "Bearer app-token"
        for request in fetch_client.requests
    )

    next_targets = result.next_cursor["targets"]
    assert next_targets[chat_key(chat_one)]["delta_link"] == m2
    assert next_targets[chat_key(chat_two)]["delta_link"] == m3
    assert next_targets[chat_key(chat_one)]["delta_link"] != next_targets[
        chat_key(chat_two)
    ]["delta_link"]


# ----------------------------------------------------------------------
# Credential and option failures
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_credentials_require_tenant_client_and_mailbox():
    target = [channel("team-1", "channel-1")]

    no_app = MicrosoftTeamsPoller(
        options={"targets": target, "mailbox": "user@contoso.com"},
        http_client=FakeHttpClient(),
    )
    with pytest.raises(PollingError) as missing_app:
        await no_app.resolve_credentials({})
    assert missing_app.value.code == ConnectorErrorCode.NOT_CONFIGURED.value
    message_text = str(missing_app.value)
    assert "tenant_id" in message_text
    assert "client_id" in message_text
    assert "client_secret" in message_text
    assert "mailbox" in message_text

    no_mailbox = MicrosoftTeamsPoller(
        options={"targets": ["19:abc@thread.v2"]},
        http_client=FakeHttpClient(),
    )
    with pytest.raises(PollingError) as missing_mailbox:
        await no_mailbox.resolve_credentials(app_credentials())
    assert missing_mailbox.value.code == ConnectorErrorCode.NOT_CONFIGURED.value
    assert "mailbox" in str(missing_mailbox.value)

    me_mailbox = MicrosoftTeamsPoller(
        options={"targets": ["19:abc@thread.v2"], "mailbox": "me"},
        http_client=FakeHttpClient(),
    )
    with pytest.raises(PollingError) as invalid_mailbox:
        await me_mailbox.resolve_credentials(app_credentials())
    assert invalid_mailbox.value.code == ConnectorErrorCode.NOT_CONFIGURED.value
    assert "explicit" in str(invalid_mailbox.value)

    missing_secret = delegated_credentials()
    missing_secret.pop("client_secret")
    with pytest.raises(PollingError) as secret:
        await no_app.resolve_credentials(missing_secret)
    assert secret.value.code == ConnectorErrorCode.NOT_CONFIGURED.value
    assert "client_secret" in str(secret.value)

    # The fully configured shapes resolve without a network token call
    # because the access token is still fresh.
    resolved = await MicrosoftTeamsPoller(
        options={"targets": target, "mailbox": "user@contoso.com"},
        http_client=FakeHttpClient(),
    ).resolve_credentials(delegated_credentials())
    assert resolved["access_token"] == "delegated-token"

    app_poller = MicrosoftTeamsPoller(
        options={"targets": ["19:abc@thread.v2"], "mailbox": "user@contoso.com"},
        http_client=FakeHttpClient(),
    )
    resolved_app = await app_poller.resolve_credentials(app_credentials())
    assert resolved_app["access_token"] == "app-token"


@pytest.mark.asyncio
async def test_app_only_chat_without_mailbox_fails_before_http():
    client = FakeHttpClient()
    poller = MicrosoftTeamsPoller(
        options={"targets": ["19:abc@thread.v2"]},
        http_client=client,
    )
    with pytest.raises(PollingError) as excinfo:
        await poller.fetch(app_credentials(), {})
    assert excinfo.value.code == ConnectorErrorCode.NOT_CONFIGURED.value
    assert "mailbox" in str(excinfo.value)
    assert client.requests == []

    with pytest.raises(PollingError) as build_error:
        poller.build_request(app_credentials(), {})
    assert build_error.value.code == ConnectorErrorCode.NOT_CONFIGURED.value


@pytest.mark.asyncio
async def test_delegated_refresh_and_app_only_client_credentials_are_used():
    a0 = channel_delta("team-1", "channel-1", "a0")
    a1 = channel_delta("team-1", "channel-1", "a1")

    delegated_client = FakeHttpClient(
        FakeResponse(
            200,
            payload={"access_token": "refreshed-delegated", "expires_in": 3600},
        ),
        FakeResponse(200, payload={"value": [], "@odata.deltaLink": a1}),
    )
    delegated = delegated_credentials()
    delegated.pop("access_token")
    delegated["expires_at"] = 0
    result = await MicrosoftTeamsPoller(
        options={"targets": [channel("team-1", "channel-1")]},
        http_client=delegated_client,
    ).fetch(delegated, {"delta_link": a0})

    assert result.items == []
    token_request = delegated_client.requests[0]
    assert token_request["method"] == "POST"
    token_form = parse_qs(token_request["data"])
    assert token_form["grant_type"] == ["refresh_token"]
    assert token_form["refresh_token"] == ["refresh-token"]
    assert delegated_client.requests[1]["headers"]["Authorization"] == (
        "Bearer refreshed-delegated"
    )

    app_client = FakeHttpClient(
        FakeResponse(
            200,
            payload={"access_token": "refreshed-app", "expires_in": 3600},
        ),
        FakeResponse(200, payload={"value": [], "@odata.deltaLink": a1}),
    )
    app_only = app_credentials()
    app_only.pop("access_token")
    app_only["expires_at"] = 0
    await MicrosoftTeamsPoller(
        options={
            "targets": [channel("team-1", "channel-1")],
            "mailbox": "user@contoso.com",
        },
        http_client=app_client,
    ).fetch(app_only, {"delta_link": a0})

    token_form = parse_qs(app_client.requests[0]["data"])
    assert token_form["grant_type"] == ["client_credentials"]
    assert app_client.requests[1]["headers"]["Authorization"] == (
        "Bearer refreshed-app"
    )


# ----------------------------------------------------------------------
# Registration and cursor round-trip
# ----------------------------------------------------------------------


def test_teams_registration_is_explicit_idempotent_and_reversible(
    restore_shared_registry,
):
    # The built-in node loader registers Teams at startup.  Restore the
    # explicit opt-in/opt-out path from a clean first-wave state.
    unregister_teams_native_pollers()
    assert validate_native_poller_key(TEAMS_POLLER_KEY) is False
    assert TEAMS_POLLER_KEY in base_native_pollers.UNSUPPORTED_NATIVE_POLLERS

    registered = register_teams_native_pollers()
    assert registered == (TEAMS_POLLER_KEY,)
    assert register_teams_native_pollers() == registered
    assert validate_native_poller_key(TEAMS_POLLER_KEY) is True
    assert TEAMS_POLLER_KEY not in base_native_pollers.UNSUPPORTED_NATIVE_POLLERS
    assert TEAMS_POLLER_KEY in base_native_pollers.NATIVE_POLLER_NODE_TYPES
    assert TEAMS_POLLER_KEY in trigger_registry.POLL_TRIGGER_TYPES
    assert TEAMS_POLLER_KEY in trigger_registry.TRIGGER_NODE_TYPES
    assert isinstance(get_native_poller(TEAMS_POLLER_KEY), MicrosoftTeamsPoller)
    assert NODE_REGISTRY.get(TEAMS_POLLER_KEY).node_type == TEAMS_POLLER_KEY
    assert set(TEAMS_POLLERS) == {TEAMS_POLLER_KEY}

    options = poller_options_from_node(
        TEAMS_POLLER_KEY,
        {
            "targets": ["19:abc@thread.v2"],
            "mailbox": "user@contoso.com",
            "max_results": 25,
            "interval_seconds": 300,
        },
    )
    assert options == {
        "targets": ["19:abc@thread.v2"],
        "mailbox": "user@contoso.com",
        "max_results": 25,
    }
    assert set(TEAMS_NODE_OPTION_FIELDS[TEAMS_POLLER_KEY]) >= {
        "targets",
        "mailbox",
        "max_pages",
        "bootstrap_pages",
    }

    classes = teams_native_polling_node_classes()
    assert len(classes) == 1
    schema = classes[0].parameters_schema.model_json_schema()
    assert "endpoint_url" not in schema["properties"]
    assert {"targets", "mailbox"} <= set(schema["properties"])

    unregister_teams_native_pollers()
    assert validate_native_poller_key(TEAMS_POLLER_KEY) is False
    assert TEAMS_POLLER_KEY in base_native_pollers.UNSUPPORTED_NATIVE_POLLERS
    assert TEAMS_POLLER_KEY not in trigger_registry.POLL_TRIGGER_TYPES
    assert TEAMS_POLLER_KEY not in trigger_registry.TRIGGER_NODE_TYPES
    assert TEAMS_POLLER_KEY not in NODE_REGISTRY
    from app.nodes import native_polling_triggers as node_module

    assert all(
        cls.node_type != TEAMS_POLLER_KEY
        for cls in node_module.NATIVE_POLLING_NODE_CLASSES
        if hasattr(cls, "node_type")
    )


def test_teams_multi_target_cursor_round_trips_through_cursor_helpers():
    cursor = {
        "version": 1,
        "targets": {
            channel_key("team-1", "channel-1"): cursor_entry(
                "channel",
                team_id="team-1",
                channel_id="channel-1",
                delta_link=channel_delta("team-1", "channel-1", "a0"),
            ),
            chat_key("19:abc@thread.v2"): cursor_entry(
                "chat",
                chat_id="19:abc@thread.v2",
                delta_link=chat_delta("19:abc@thread.v2", "c0"),
            ),
        },
    }
    assert decode_cursor(encode_cursor(cursor)) == cursor
