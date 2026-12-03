"""Focused tests for the Phase 50 W33 Google Business Profile reviews poller.

Every HTTP call is faked.  The tests assert the fixed provider path, the
refresh-token exchange, the 401 refresh/retry, the updateTime watermark and
review-id dedupe, pagination, cursor isolation between locations, and the
429/5xx backoff metadata the polling daemon consumes.
"""

from __future__ import annotations

import json

import pytest

from app.connectors import ConnectorErrorCode
from app.triggers import native_pollers as base_native_pollers
from app.triggers.native_business_profile_poller import (
    ALLOWED_GOOGLE_BUSINESS_PROFILE_HOSTS,
    GOOGLE_BUSINESS_PROFILE_NODE_OPTION_FIELDS,
    GOOGLE_BUSINESS_PROFILE_NODE_TYPES,
    GOOGLE_BUSINESS_PROFILE_REVIEWS_BASE,
    GOOGLE_BUSINESS_PROFILE_TRIGGER_KEY,
    GoogleBusinessProfileReviewsPoller,
    _assert_business_profile_url,
    business_profile_trigger_node_class,
    register_google_business_profile_poller,
    unregister_google_business_profile_poller,
)
from app.triggers.native_pollers import (
    PollingError,
    bootstrap_native_cursor,
    fetch_native_poll,
    get_native_poller,
    next_poll_delay,
    poller_options_from_node,
    reset_token_cache,
    validate_native_poller_key,
)

KEY = GOOGLE_BUSINESS_PROFILE_TRIGGER_KEY
ACCOUNT = "123"
LOCATION = "456"
T0 = "2026-01-01T00:00:00Z"
T1 = "2026-01-02T00:00:00Z"
T2 = "2026-01-03T00:00:00Z"
T5 = "2026-01-06T00:00:00Z"
FIXED_T0 = "2026-01-01T00:00:00.000000Z"
FIXED_T1 = "2026-01-02T00:00:00.000000Z"
FIXED_T2 = "2026-01-03T00:00:00.000000Z"
FIXED_T5 = "2026-01-06T00:00:00.000000Z"


# The shared API harness truncates every table before each test.  These unit
# tests fake every transport and do not need a database, so shadow the DB
# autouse fixtures with no-ops exactly like the other native poller tests.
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
def restore_business_profile_registry():
    """Snapshot the shared registries and restore them after a test."""
    from app.nodes import native_polling_triggers as node_module
    from app.nodes.registry import NODE_REGISTRY
    from app.triggers import registry as trigger_registry

    pollers = dict(base_native_pollers._POLLERS)
    node_types = dict(base_native_pollers.NATIVE_POLLER_NODE_TYPES)
    option_fields = dict(base_native_pollers._NODE_OPTION_FIELDS)
    unsupported = dict(base_native_pollers.UNSUPPORTED_NATIVE_POLLERS)
    node_classes = tuple(node_module.NATIVE_POLLING_NODE_CLASSES)
    registry = dict(NODE_REGISTRY)
    poll_trigger_types = set(trigger_registry.POLL_TRIGGER_TYPES)
    trigger_node_types = set(trigger_registry.TRIGGER_NODE_TYPES)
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
    trigger_registry.POLL_TRIGGER_TYPES.update(poll_trigger_types)
    trigger_registry.TRIGGER_NODE_TYPES.clear()
    trigger_registry.TRIGGER_NODE_TYPES.update(trigger_node_types)


# ----------------------------------------------------------------------
# Fakes
# ----------------------------------------------------------------------


class FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        *,
        payload=None,
        headers: dict[str, str] | None = None,
        text: str = "",
    ) -> None:
        self.status_code = status_code
        self._payload = payload
        self.headers = dict(headers or {})
        if text:
            self.text = text
        elif payload is not None:
            self.text = json.dumps(payload)
        else:
            self.text = ""

    def json(self):
        if isinstance(self._payload, BaseException):
            raise self._payload
        if self._payload is None:
            raise ValueError("no JSON payload")
        return self._payload


class FakeHttpClient:
    def __init__(self, *responses: FakeResponse) -> None:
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

    async def post(self, url: str, **kwargs):
        return await self.request("POST", url, **kwargs)

    async def aclose(self) -> None:
        return None


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------


def _review(
    review_id: str,
    update_time: str,
    *,
    create_time: str = "2025-12-01T00:00:00Z",
    rating: str = "FIVE",
    comment: str = "",
    location: str = LOCATION,
) -> dict:
    return {
        "name": f"accounts/{ACCOUNT}/locations/{location}/reviews/{review_id}",
        "reviewId": review_id,
        "reviewer": {"displayName": f"reviewer-{review_id}"},
        "starRating": rating,
        "comment": comment,
        "createTime": create_time,
        "updateTime": update_time,
    }


def _cursor(
    update_time: str = T0,
    at_cursor_ids: list[str] | None = None,
    *,
    account: str = ACCOUNT,
    location: str = LOCATION,
) -> dict:
    return {
        "account_id": account,
        "location_id": location,
        "update_time": update_time,
        "at_cursor_ids": list(at_cursor_ids or []),
        "initialized_at": FIXED_T0,
    }


def _poller(client: FakeHttpClient | None = None, **options):
    values = {"account_id": ACCOUNT, "location_id": LOCATION}
    values.update(options)
    return GoogleBusinessProfileReviewsPoller(
        options=values, http_client=client
    )


# ----------------------------------------------------------------------
# Fixed provider path / no endpoint_url
# ----------------------------------------------------------------------


def test_build_request_uses_fixed_host_and_provider_path():
    poller = _poller(page_size=25)
    request = poller.build_request(
        {"access_token": "tok"}, {"page_token": "page-2"}
    )

    assert request.method == "GET"
    assert request.url == (
        f"{GOOGLE_BUSINESS_PROFILE_REVIEWS_BASE}"
        "/accounts/123/locations/456/reviews"
    )
    assert request.params == {
        "pageSize": 25,
        "orderBy": "updateTime desc",
        "pageToken": "page-2",
    }
    assert request.headers == {
        "Authorization": "Bearer tok",
        "Accept": "application/json",
        "Accept-Encoding": "identity",
    }
    assert request.timeout == 30.0

    with pytest.raises(PollingError) as missing:
        poller.build_request({}, {})
    assert missing.value.code == ConnectorErrorCode.NOT_CONFIGURED.value


def test_resource_ids_are_normalized_and_validated():
    poller = _poller(
        account_id="accounts/abc",
        location_id="accounts/abc/locations/def",
    )
    request = poller.build_request({"access_token": "tok"}, {})
    assert request.url.endswith("/accounts/abc/locations/def/reviews")

    with pytest.raises(PollingError) as missing:
        _poller(account_id="").build_request({"access_token": "tok"}, {})
    assert missing.value.code == ConnectorErrorCode.NOT_CONFIGURED.value
    assert "account_id" in str(missing.value)

    for location in ("bad id", "456/extra", "../etc"):
        with pytest.raises(PollingError) as invalid:
            _poller(location_id=location).build_request(
                {"access_token": "tok"}, {}
            )
        assert invalid.value.code == ConnectorErrorCode.NOT_CONFIGURED.value


def test_endpoint_url_cannot_override_the_provider_host():
    poller = _poller(endpoint_url="https://attacker.example/v4/reviews")
    request = poller.build_request({"access_token": "tok"}, {})
    assert request.url.startswith(
        "https://mybusiness.googleapis.com/v4/accounts/123/"
    )

    schema = business_profile_trigger_node_class().parameters_schema
    properties = schema.model_json_schema()["properties"]
    assert "endpoint_url" not in properties
    assert {"account_id", "location_id", "page_size", "max_pages"} <= set(
        properties
    )

    assert ALLOWED_GOOGLE_BUSINESS_PROFILE_HOSTS == {"mybusiness.googleapis.com"}
    assert _assert_business_profile_url(request.url) == request.url
    for hostile in (
        "https://attacker.example/v4/accounts/1/locations/2/reviews",
        "http://mybusiness.googleapis.com/v4/accounts/1/locations/2/reviews",
        "https://user:pass@mybusiness.googleapis.com/v4/accounts/1/reviews",
    ):
        with pytest.raises(PollingError) as excinfo:
            _assert_business_profile_url(hostile)
        assert excinfo.value.code == ConnectorErrorCode.BAD_REQUEST.value


# ----------------------------------------------------------------------
# Baseline / watermark
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_first_fetch_takes_a_baseline_and_emits_nothing():
    client = FakeHttpClient(
        FakeResponse(
            200,
            payload={
                "reviews": [
                    _review("r1", T1),
                    _review("r2", T1),
                    _review("r3", T0),
                ],
                "averageRating": 4.5,
                "totalReviewCount": 3,
                "nextPageToken": "ignored-for-baseline",
            },
        ),
        FakeResponse(
            200,
            payload={
                "reviews": [
                    _review("r1", T1),
                    _review("r2", T1),
                    _review("r3", T0),
                ]
            },
        ),
    )
    poller = _poller(client)

    baseline = await poller.fetch({"access_token": "tok"}, {})
    assert baseline.items == []
    assert baseline.metadata["baseline"] is True
    assert baseline.metadata["mode"] == "baseline"
    assert baseline.metadata["reason"] == "cursor_uninitialized"
    assert baseline.next_cursor["account_id"] == ACCOUNT
    assert baseline.next_cursor["location_id"] == LOCATION
    assert baseline.next_cursor["update_time"] == FIXED_T1
    assert baseline.next_cursor["at_cursor_ids"] == ["r1", "r2"]
    assert "page_token" not in baseline.next_cursor
    assert client.requests[0]["params"] == {
        "pageSize": 50,
        "orderBy": "updateTime desc",
    }

    unchanged = await poller.fetch(
        {"access_token": "tok"}, baseline.next_cursor
    )
    assert unchanged.items == []
    assert unchanged.metadata["mode"] == "reviews"
    assert unchanged.metadata["skipped_count"] == 3
    assert unchanged.metadata["paged"] is False
    assert unchanged.next_cursor["update_time"] == FIXED_T1
    assert unchanged.next_cursor["at_cursor_ids"] == ["r1", "r2"]
    assert "pageToken" not in client.requests[1]["params"]


def test_poll_emits_only_reviews_newer_than_the_watermark():
    poller = _poller()
    result = poller.parse_response(
        {
            "reviews": [
                _review("r1", T0),
                _review("r2", T1, comment="edited"),
                _review("r3", T2, create_time=T1),
            ]
        },
        _cursor(T0, ["r1"]),
    )

    assert [(item["review_id"], item["event"]) for item in result.items] == [
        ("r2", "review_updated"),
        ("r3", "review_created"),
    ]
    assert result.items[0]["account_id"] == ACCOUNT
    assert result.items[0]["location_id"] == LOCATION
    assert result.items[0]["comment"] == "edited"
    assert result.items[1]["create_time"] == FIXED_T1
    assert result.next_cursor["update_time"] == FIXED_T2
    assert result.next_cursor["at_cursor_ids"] == ["r3"]
    assert result.metadata == {
        "mode": "reviews",
        "raw_count": 3,
        "emitted_count": 2,
        "skipped_count": 1,
        "malformed_count": 0,
        "watermark": FIXED_T2,
        "paged": False,
        "truncated": False,
    }


def test_review_at_the_watermark_with_a_new_id_is_emitted():
    poller = _poller()
    result = poller.parse_response(
        {"reviews": [_review("r-new", T0)]},
        _cursor(T0, ["r-old"]),
    )
    assert [(item["review_id"], item["event"]) for item in result.items] == [
        ("r-new", "review_updated")
    ]
    assert result.next_cursor["update_time"] == FIXED_T0
    assert result.next_cursor["at_cursor_ids"] == ["r-new", "r-old"]


def test_malformed_reviews_are_not_emitted_as_fake_events():
    poller = _poller()
    result = poller.parse_response(
        {
            "reviews": [
                "not-a-review",
                {"reviewId": "no-time"},
                {"name": "", "updateTime": T1},
                _review("ok", T1),
            ]
        },
        _cursor(T0),
    )
    assert [(item["review_id"], item["event"]) for item in result.items] == [
        ("ok", "review_updated")
    ]
    assert result.metadata["malformed_count"] == 3


# ----------------------------------------------------------------------
# Pagination
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_pagination_reuses_next_page_token_and_advances_watermark():
    client = FakeHttpClient(
        FakeResponse(200, payload={"reviews": [_review("r0", T0)]}),
        FakeResponse(
            200,
            payload={
                "reviews": [_review("r1", T2)],
                "nextPageToken": "page-2",
            },
        ),
        FakeResponse(
            200,
            payload={
                "reviews": [_review("r2", T1), _review("r0", T0)],
            },
        ),
    )
    poller = _poller(client)

    baseline = await poller.fetch({"access_token": "tok"}, {})
    page_one = await poller.fetch({"access_token": "tok"}, baseline.next_cursor)
    assert [item["review_id"] for item in page_one.items] == ["r1"]
    assert page_one.metadata["paged"] is True
    assert page_one.next_cursor["page_token"] == "page-2"
    assert page_one.next_cursor["update_time"] == FIXED_T0
    assert "pageToken" not in client.requests[1]["params"]

    page_two = await poller.fetch({"access_token": "tok"}, page_one.next_cursor)
    assert [item["review_id"] for item in page_two.items] == ["r2"]
    assert page_two.metadata["paged"] is False
    assert page_two.metadata["truncated"] is False
    assert client.requests[2]["params"]["pageToken"] == "page-2"
    assert "page_token" not in page_two.next_cursor
    assert page_two.next_cursor["update_time"] == FIXED_T2
    assert page_two.next_cursor["at_cursor_ids"] == ["r1"]


def test_pagination_stops_when_the_page_is_older_than_the_watermark():
    poller = _poller()
    result = poller.parse_response(
        {
            "reviews": [_review("r-old", T0)],
            "nextPageToken": "older-pages",
        },
        _cursor(T2, ["r2"]),
    )
    assert result.items == []
    assert result.metadata["paged"] is False
    assert result.metadata["truncated"] is False
    assert "page_token" not in result.next_cursor
    assert result.next_cursor["update_time"] == FIXED_T2
    assert result.next_cursor["at_cursor_ids"] == ["r2"]


def test_page_cap_keeps_the_old_watermark_without_a_page_token():
    poller = _poller(max_pages=1)
    result = poller.parse_response(
        {
            "reviews": [_review("r1", T2)],
            "nextPageToken": "page-2",
        },
        _cursor(T0, ["r0"]),
    )
    assert [item["review_id"] for item in result.items] == ["r1"]
    assert result.metadata["truncated"] is True
    assert result.metadata["paged"] is False
    assert "page_token" not in result.next_cursor
    assert result.next_cursor["update_time"] == FIXED_T0
    assert result.next_cursor["at_cursor_ids"] == ["r0"]


@pytest.mark.asyncio
async def test_stale_page_token_restarts_the_drain_from_the_first_page():
    cursor = {
        **_cursor(T0),
        "page_token": "stale-token",
        "page_count": 1,
        "drain_max_update_time": T1,
        "drain_at_ids": ["r9"],
    }
    client = FakeHttpClient(
        FakeResponse(
            400,
            payload={"error": {"message": "Invalid page token"}},
        ),
        FakeResponse(
            200,
            payload={"reviews": [_review("r1", T2, create_time=T1)]},
        ),
    )
    poller = _poller(client)

    result = await poller.fetch({"access_token": "tok"}, cursor)
    assert client.requests[0]["params"]["pageToken"] == "stale-token"
    assert "pageToken" not in client.requests[1]["params"]
    assert [item["review_id"] for item in result.items] == ["r1"]
    assert result.next_cursor["update_time"] == FIXED_T2
    assert result.next_cursor["at_cursor_ids"] == ["r1"]


# ----------------------------------------------------------------------
# Cursor isolation / dedupe
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cursor_is_isolated_by_account_and_location():
    client = FakeHttpClient(
        FakeResponse(
            200,
            payload={
                "reviews": [
                    _review("x1", T5, location="789"),
                ]
            },
        )
    )
    poller = _poller(client, location_id="789")
    old_cursor = _cursor(T0, ["old-review"], location="456")

    result = await poller.fetch({"access_token": "tok"}, old_cursor)
    assert result.items == []
    assert result.metadata["baseline"] is True
    assert result.metadata["reason"] == "cursor_uninitialized"
    assert client.requests[0]["url"].endswith("/accounts/123/locations/789/reviews")
    assert result.next_cursor["account_id"] == ACCOUNT
    assert result.next_cursor["location_id"] == "789"
    assert result.next_cursor["update_time"] == FIXED_T5
    assert result.next_cursor["at_cursor_ids"] == ["x1"]

    parsed = poller.parse_response(
        {"reviews": [_review("x1", T5, location="789")]},
        _cursor(T0, ["old-review"], account="999", location="456"),
    )
    assert parsed.items == []
    assert parsed.metadata["baseline"] is True
    assert parsed.next_cursor["account_id"] == ACCOUNT
    assert parsed.next_cursor["location_id"] == "789"


def test_duplicate_review_id_in_one_response_is_emitted_once():
    poller = _poller()
    result = poller.parse_response(
        {
            "reviews": [
                _review("r9", T2, comment="newest"),
                _review("r9", T1, comment="stale"),
            ]
        },
        _cursor(T0),
    )
    assert [(item["review_id"], item["update_time"]) for item in result.items] == [
        ("r9", FIXED_T2)
    ]
    assert result.items[0]["comment"] == "newest"
    assert result.metadata["skipped_count"] == 1


def test_dedupe_keys_use_review_id_and_update_time():
    poller = _poller()
    first = poller.dedupe_key(
        {"review_id": "r9", "update_time": T1, "comment": "a"}
    )
    same = poller.dedupe_key(
        {"review_id": "r9", "update_time": "2026-01-02T00:00:00.000000Z"}
    )
    updated = poller.dedupe_key(
        {"review_id": "r9", "update_time": T2, "comment": "a"}
    )
    other = poller.dedupe_key({"review_id": "r10", "update_time": T1})
    assert first == f"gbp:review:r9:{FIXED_T1}"
    assert first == same
    assert first != updated
    assert first != other
    assert poller.dedupe_key({"comment": "no-id"}).startswith("gbp:review:")


# ----------------------------------------------------------------------
# OAuth / credential failures / retry metadata
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_oauth_refresh_token_mints_an_access_token():
    client = FakeHttpClient(
        FakeResponse(200, payload={"access_token": "fresh", "expires_in": 3600}),
        FakeResponse(200, payload={"reviews": []}),
    )
    poller = _poller(client)

    result = await poller.fetch(
        {
            "refresh_token": "rt",
            "client_id": "client-id",
            "client_secret": "client-secret",
        },
        {},
    )
    assert result.metadata["baseline"] is True
    assert client.requests[0]["method"] == "POST"
    assert client.requests[0]["url"] == "https://oauth2.googleapis.com/token"
    assert client.requests[0]["data"]["grant_type"] == "refresh_token"
    assert client.requests[0]["data"]["refresh_token"] == "rt"
    assert client.requests[1]["headers"]["Authorization"] == "Bearer fresh"


@pytest.mark.asyncio
async def test_401_forces_one_refresh_and_retries_the_same_request():
    client = FakeHttpClient(
        FakeResponse(401, payload={"error": {"message": "token expired"}}),
        FakeResponse(200, payload={"access_token": "fresh", "expires_in": 3600}),
        FakeResponse(
            200,
            payload={"reviews": [_review("r2", T2, create_time=T1)]},
        ),
    )
    poller = _poller(client)

    result = await poller.fetch(
        {
            "access_token": "stale",
            "refresh_token": "rt",
            "client_id": "client-id",
            "client_secret": "client-secret",
        },
        _cursor(T0),
    )

    assert [request["method"] for request in client.requests] == [
        "GET",
        "POST",
        "GET",
    ]
    assert client.requests[0]["headers"]["Authorization"] == "Bearer stale"
    assert client.requests[1]["url"] == "https://oauth2.googleapis.com/token"
    assert client.requests[2]["headers"]["Authorization"] == "Bearer fresh"
    assert client.requests[2]["params"]["pageSize"] == 50
    assert [item["review_id"] for item in result.items] == ["r2"]
    assert result.next_cursor["update_time"] == FIXED_T2


@pytest.mark.asyncio
async def test_missing_or_rejected_credentials_are_typed_failures():
    poller = _poller(FakeHttpClient())
    with pytest.raises(PollingError) as missing:
        await poller.resolve_credentials({})
    assert missing.value.code == ConnectorErrorCode.NOT_CONFIGURED.value
    assert missing.value.retryable is False
    assert "refresh_token" in str(missing.value)
    assert "business.manage" in str(missing.value)

    rejected = _poller(
        FakeHttpClient(
            FakeResponse(
                400,
                payload={"error": "invalid_grant"},
                text='{"error":"invalid_grant"}',
            )
        )
    )
    with pytest.raises(PollingError) as failed:
        await rejected.resolve_credentials(
            {
                "refresh_token": "revoked",
                "client_id": "client-id",
                "client_secret": "client-secret",
            }
        )
    assert failed.value.code == ConnectorErrorCode.AUTH_FAILED.value
    assert failed.value.retryable is False
    assert "reconnect" in str(failed.value)


@pytest.mark.asyncio
async def test_429_and_5xx_keep_backoff_metadata():
    throttled = _poller(
        FakeHttpClient(
            FakeResponse(
                429,
                payload={"error": {"message": "Quota exceeded"}},
                headers={"Retry-After": "90"},
            )
        )
    )
    with pytest.raises(PollingError) as limited:
        await throttled.fetch({"access_token": "tok"}, _cursor(T0))
    error = limited.value
    assert error.code == ConnectorErrorCode.RATE_LIMITED.value
    assert error.retryable is True
    assert error.status_code == 429
    assert error.retry_after == 90.0
    assert error.reset_cursor is False
    assert next_poll_delay(60, error) == 90

    unavailable = _poller(
        FakeHttpClient(
            FakeResponse(503, payload={"error": {"message": "unavailable"}})
        )
    )
    with pytest.raises(PollingError) as down:
        await unavailable.fetch({"access_token": "tok"}, _cursor(T0))
    error = down.value
    assert error.code == ConnectorErrorCode.UNAVAILABLE.value
    assert error.retryable is True
    assert error.status_code == 503
    assert error.reset_cursor is False
    assert next_poll_delay(60, error, attempt=1) == 120


# ----------------------------------------------------------------------
# Registration / shared runtime
# ----------------------------------------------------------------------


def test_registration_is_explicit_and_idempotent(restore_business_profile_registry):
    from app.nodes import native_polling_triggers as node_module
    from app.nodes.registry import NODE_REGISTRY
    from app.triggers import registry as trigger_registry

    unregister_google_business_profile_poller()

    assert validate_native_poller_key(KEY) is False

    keys = register_google_business_profile_poller()
    assert keys == (KEY,)
    assert validate_native_poller_key(KEY) is True
    assert KEY not in base_native_pollers.UNSUPPORTED_NATIVE_POLLERS
    assert KEY in base_native_pollers.NATIVE_POLLER_NODE_TYPES
    assert isinstance(get_native_poller(KEY), GoogleBusinessProfileReviewsPoller)
    assert NODE_REGISTRY.get(KEY).node_type == KEY
    assert KEY in trigger_registry.POLL_TRIGGER_TYPES
    assert KEY in trigger_registry.TRIGGER_NODE_TYPES
    assert (
        sum(
            cls.node_type == KEY
            for cls in node_module.NATIVE_POLLING_NODE_CLASSES
        )
        == 1
    )
    assert GOOGLE_BUSINESS_PROFILE_NODE_TYPES == {KEY: KEY}
    assert set(GOOGLE_BUSINESS_PROFILE_NODE_OPTION_FIELDS[KEY]) >= {
        "account_id",
        "location_id",
        "page_size",
        "max_pages",
    }

    assert register_google_business_profile_poller() == keys
    assert (
        sum(
            cls.node_type == KEY
            for cls in node_module.NATIVE_POLLING_NODE_CLASSES
        )
        == 1
    )

    options = poller_options_from_node(
        KEY,
        {
            "account_id": "123",
            "location_id": "456",
            "interval_seconds": 600,
        },
    )
    assert options == {"account_id": "123", "location_id": "456"}

    unregister_google_business_profile_poller()
    assert validate_native_poller_key(KEY) is False
    assert KEY not in base_native_pollers.NATIVE_POLLER_NODE_TYPES
    assert KEY not in trigger_registry.POLL_TRIGGER_TYPES
    assert KEY not in trigger_registry.TRIGGER_NODE_TYPES
    assert KEY not in NODE_REGISTRY


@pytest.mark.asyncio
async def test_registered_trigger_works_through_shared_helpers(
    restore_business_profile_registry,
):
    register_google_business_profile_poller()

    baseline_client = FakeHttpClient(
        FakeResponse(200, payload={"reviews": [_review("r0", T0)]})
    )
    cursor = await bootstrap_native_cursor(
        KEY,
        credentials={"access_token": "tok"},
        options={"account_id": ACCOUNT, "location_id": LOCATION},
        http_client=baseline_client,
    )
    assert cursor["update_time"] == FIXED_T0
    assert cursor["at_cursor_ids"] == ["r0"]
    assert baseline_client.requests[0]["url"].endswith(
        "/accounts/123/locations/456/reviews"
    )

    poll_client = FakeHttpClient(
        FakeResponse(
            200,
            payload={"reviews": [_review("r1", T1, create_time=T1)]},
        )
    )
    result = await fetch_native_poll(
        KEY,
        credentials={"access_token": "tok"},
        cursor=cursor,
        options={"account_id": ACCOUNT, "location_id": LOCATION},
        http_client=poll_client,
    )
    assert [item["review_id"] for item in result.items] == ["r1"]
    assert result.items[0]["event"] == "review_created"
    assert result.next_cursor["update_time"] == FIXED_T1
    assert poll_client.requests[0]["params"] == {
        "pageSize": 50,
        "orderBy": "updateTime desc",
    }
