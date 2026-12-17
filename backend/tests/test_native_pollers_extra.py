"""Focused tests for the Phase 46 W27 native poller extensions.

Provider HTTP, Graph delta, filesystem and SSE transports are faked.  The
tests assert real cursor advancement, dedupe keys, delete detection, 410
resync flags, SSE Last-Event-ID replay/reconnect, and credential failures.
"""

from __future__ import annotations

import asyncio
import json
import os
import time

import pytest

from app.connectors import ConnectorErrorCode

# Import the node registry before the native polling node module so the
# built-in loader completes instead of re-entering a partially initialized
# module (the same order the first-wave tests use).
from app.nodes.registry import NODE_REGISTRY
from app.nodes.http_poll_trigger import HttpPollTriggerNode
from app.triggers import native_pollers as base_native_pollers
from app.triggers.native_pollers import (
    NativePoller,
    PollingError,
    bootstrap_native_cursor,
    get_native_poller,
    poller_options_from_node,
    reset_token_cache,
    validate_native_poller_key,
)
from app.triggers.native_pollers_extra import (
    EXTRA_NATIVE_POLLER_NODE_TYPES,
    EXTRA_NATIVE_POLLERS,
    EXTRA_NODE_OPTION_FIELDS,
    GoogleDrivePoller,
    GoogleSheetsPoller,
    LocalFilePoller,
    MicrosoftOneDrivePoller,
    MicrosoftSharePointPoller,
    SsePoller,
    UNSUPPORTED_EXTRA_NATIVE_POLLERS,
    extra_native_polling_node_classes,
    register_extra_native_pollers,
    unregister_extra_native_pollers,
)


# The shared API harness truncates every table before each test.  These unit
# tests fake every transport and do not need a database, so shadow the DB
# autouse fixtures with no-ops exactly like test_native_polling_triggers.py.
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
def restore_extra_registry():
    """Snapshot the shared registries and restore them after a test."""
    from app.nodes import native_polling_triggers as node_module

    pollers = dict(base_native_pollers._POLLERS)
    node_types = dict(base_native_pollers.NATIVE_POLLER_NODE_TYPES)
    option_fields = dict(base_native_pollers._NODE_OPTION_FIELDS)
    unsupported = dict(base_native_pollers.UNSUPPORTED_NATIVE_POLLERS)
    node_classes = tuple(node_module.NATIVE_POLLING_NODE_CLASSES)
    registry = dict(NODE_REGISTRY)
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

    async def aclose(self) -> None:
        return None


class FakeSseResponse:
    def __init__(
        self,
        lines: list[str] | None = None,
        *,
        status_code: int = 200,
        payload=None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self.lines = list(lines or [])
        self._payload = payload
        self.headers = {"content-type": "text/event-stream", **dict(headers or {})}

    async def aiter_lines(self):
        for line in self.lines:
            yield line

    def json(self):
        if isinstance(self._payload, BaseException):
            raise self._payload
        if self._payload is None:
            raise ValueError("no JSON payload")
        return self._payload


class FakeStreamContext:
    def __init__(self, response: FakeSseResponse) -> None:
        self.response = response

    async def __aenter__(self):
        return self.response

    async def __aexit__(self, *exc_info):
        return False


class FakeSseClient:
    def __init__(self, *responses: FakeSseResponse) -> None:
        self.responses = list(responses)
        self.requests: list[dict] = []

    def stream(self, method: str, url: str, **kwargs):
        self.requests.append({"method": method, "url": url, **kwargs})
        if not self.responses:
            raise AssertionError(f"unexpected SSE request: {method} {url}")
        return FakeStreamContext(self.responses.pop(0))


# ----------------------------------------------------------------------
# Registration and unsupported keys
# ----------------------------------------------------------------------


def test_extra_registration_is_explicit_and_idempotent(restore_extra_registry):
    # The built-in node loader registers the extras at startup.  This test
    # exercises the explicit opt-in/opt-out path from a clean first-wave state.
    unregister_extra_native_pollers()
    assert validate_native_poller_key("google_drive_trigger") is False
    assert "google_drive_trigger" in base_native_pollers.UNSUPPORTED_NATIVE_POLLERS

    keys = register_extra_native_pollers()
    assert set(keys) == set(EXTRA_NATIVE_POLLERS)

    for key in keys:
        assert validate_native_poller_key(key) is True
        assert key not in base_native_pollers.UNSUPPORTED_NATIVE_POLLERS
        assert key in base_native_pollers.NATIVE_POLLER_NODE_TYPES
        assert isinstance(get_native_poller(key), NativePoller)
        assert NODE_REGISTRY.get(key).node_type == key

    assert register_extra_native_pollers() == keys
    assert "microsoft_teams_trigger" not in UNSUPPORTED_EXTRA_NATIVE_POLLERS
    assert validate_native_poller_key("microsoft_teams_trigger") is True


def test_extra_node_schemas_have_provider_fields_and_no_endpoint_url():
    classes = extra_native_polling_node_classes()
    schemas = {cls.node_type: cls.parameters_schema.model_json_schema() for cls in classes}
    expected_fields = {
        "google_drive_trigger": {"drive_id", "max_results"},
        "google_sheets_trigger": {
            "spreadsheet_id",
            "range",
            "key_column",
            "max_rows",
            "event",
            "columns_to_watch",
        },
        "salesforce_poll_trigger": {
            "object_name",
            "event_type",
            "fields",
            "max_pages",
        },
        "microsoft_one_drive_trigger": {"drive_id", "user_id", "folder_id"},
        "microsoft_share_point_trigger": {
            "site_id",
            "site_hostname",
            "site_path",
            "drive_id",
        },
        "local_file_trigger": {"path", "recursive", "pattern", "max_files"},
        "sse_trigger": {
            "url",
            "max_events",
            "idle_timeout_seconds",
            "reconnect_attempts",
            "retry_ms",
        },
    }
    for cls in classes:
        assert issubclass(cls, HttpPollTriggerNode)
        assert cls.input_handles == []
        assert cls.output_handles == ["main"]
        schema = schemas[cls.node_type]
        assert "endpoint_url" not in schema["properties"]
        assert "interval_seconds" in schema["properties"]
        assert expected_fields[cls.node_type] <= set(schema["properties"])
    assert set(schemas) == set(EXTRA_NATIVE_POLLER_NODE_TYPES)


def test_extra_poller_option_mapping_drops_daemon_fields(restore_extra_registry):
    register_extra_native_pollers()
    options = poller_options_from_node(
        "google_sheets_trigger",
        {
            "spreadsheet_id": "sheet-1",
            "range": "Sheet1!A1:B10",
            "key_column": 1,
            "interval_seconds": 300,
        },
    )
    assert options == {
        "spreadsheet_id": "sheet-1",
        "range": "Sheet1!A1:B10",
        "key_column": 1,
    }
    assert set(EXTRA_NODE_OPTION_FIELDS["local_file_trigger"]) >= {"path", "recursive"}


def test_teams_moved_from_unsupported_extra_to_native_poller():
    # Phase 51 W34: Teams is a native multi-target poller in its own module,
    # so it is no longer an unsupported extra key.
    assert UNSUPPORTED_EXTRA_NATIVE_POLLERS == {}
    assert "microsoft_teams_trigger" not in EXTRA_NATIVE_POLLERS
    assert "microsoft_teams_trigger" not in EXTRA_NATIVE_POLLER_NODE_TYPES
    assert validate_native_poller_key("microsoft_teams_trigger") is True
    assert NODE_REGISTRY.get("microsoft_teams_trigger") is not None


# ----------------------------------------------------------------------
# Google Drive
# ----------------------------------------------------------------------


def test_drive_build_request_uses_start_page_token_and_change_fields():
    poller = GoogleDrivePoller(options={"drive_id": "drive-1", "max_results": 25})
    request = poller.build_request({"access_token": "tok"}, {"start_page_token": "100"})
    assert request.url == "https://www.googleapis.com/drive/v3/changes"
    assert request.params["pageToken"] == "100"
    assert request.params["pageSize"] == 25
    assert request.params["includeRemoved"] == "true"
    assert request.params["driveId"] == "drive-1"
    assert "newStartPageToken" in request.params["fields"]
    assert request.headers["Authorization"] == "Bearer tok"

    with pytest.raises(PollingError) as missing:
        poller.build_request({"access_token": "tok"}, {})
    assert missing.value.code == ConnectorErrorCode.NOT_CONFIGURED.value


@pytest.mark.asyncio
async def test_drive_initial_cursor_and_first_fetch_bootstrap():
    client = FakeHttpClient(
        FakeResponse(200, payload={"startPageToken": "100"}),
        FakeResponse(
            200,
            payload={
                "changes": [
                    {
                        "changeType": "file",
                        "fileId": "f1",
                        "file": {"id": "f1", "modifiedTime": "2026-01-01T00:00:00Z"},
                    }
                ],
                "newStartPageToken": "200",
            },
        ),
    )
    poller = GoogleDrivePoller(http_client=client)
    result = await poller.fetch({"access_token": "tok"}, {})

    assert client.requests[0]["url"].endswith("/changes/startPageToken")
    assert client.requests[1]["url"].endswith("/changes")
    assert client.requests[1]["params"]["pageToken"] == "100"
    assert [item["fileId"] for item in result.items] == ["f1"]
    assert result.next_cursor == {"start_page_token": "200"}


def test_drive_parse_pagination_removals_and_dedupe():
    poller = GoogleDrivePoller()
    paged = poller.parse_response(
        {
            "changes": [
                {"changeType": "file", "fileId": "f1", "file": {"id": "f1"}}
            ],
            "nextPageToken": "page-2",
        },
        {"start_page_token": "100"},
    )
    assert paged.next_cursor == {"start_page_token": "100", "page_token": "page-2"}
    assert paged.metadata["mode"] == "paged"

    removed = poller.parse_response(
        {
            "changes": [
                {"changeType": "file", "fileId": "f1", "removed": True, "time": "t1"}
            ],
            "newStartPageToken": "300",
        },
        paged.next_cursor,
    )
    assert removed.items[0]["removed"] is True
    assert removed.metadata["removed_count"] == 1
    assert removed.next_cursor == {"start_page_token": "300"}

    assert poller.dedupe_key({"fileId": "f1", "removed": True}) == "drive:deleted:f1"
    assert (
        poller.dedupe_key(
            {"fileId": "f1", "file": {"modifiedTime": "2026-01-01T00:00:00Z"}}
        )
        == "drive:file:f1:2026-01-01T00:00:00Z"
    )


@pytest.mark.asyncio
async def test_drive_410_marks_cursor_for_reset():
    client = FakeHttpClient(
        FakeResponse(410, payload={"error": {"message": "page token expired"}})
    )
    poller = GoogleDrivePoller(http_client=client)
    with pytest.raises(PollingError) as excinfo:
        await poller.fetch({"access_token": "tok"}, {"start_page_token": "100"})
    assert excinfo.value.status_code == 410
    assert excinfo.value.reset_cursor is True
    assert excinfo.value.retryable is True


@pytest.mark.asyncio
async def test_drive_missing_refresh_token_is_a_typed_failure():
    poller = GoogleDrivePoller(http_client=FakeHttpClient())
    with pytest.raises(PollingError) as excinfo:
        await poller.resolve_credentials({})
    assert excinfo.value.code == ConnectorErrorCode.NOT_CONFIGURED.value
    assert "refresh_token" in str(excinfo.value)


# ----------------------------------------------------------------------
# Google Sheets
# ----------------------------------------------------------------------


def test_sheets_build_request_uses_a1_range():
    poller = GoogleSheetsPoller(
        options={"spreadsheet_id": "sheet-1", "range": "Sheet1!A1:D100"}
    )
    request = poller.build_request({"access_token": "tok"}, {})
    assert request.url == (
        "https://sheets.googleapis.com/v4/spreadsheets/sheet-1/values/"
        "Sheet1!A1:D100"
    )
    assert request.params["majorDimension"] == "ROWS"
    assert request.params["valueRenderOption"] == "FORMATTED_VALUE"

    with pytest.raises(PollingError) as missing:
        GoogleSheetsPoller(options={"spreadsheet_id": "sheet-1"}).build_request(
            {"access_token": "tok"}, {}
        )
    assert missing.value.code == ConnectorErrorCode.NOT_CONFIGURED.value


@pytest.mark.asyncio
async def test_sheets_first_fetch_is_a_baseline_then_diffs_rows():
    values = [
        ["id", "name"],
        ["1", "Alpha"],
        ["2", "Beta"],
    ]
    client = FakeHttpClient(
        FakeResponse(200, payload={"range": "Sheet1!A1:B10", "values": values})
    )
    poller = GoogleSheetsPoller(
        options={
            "spreadsheet_id": "sheet-1",
            "range": "Sheet1!A1:B10",
            "key_column": 0,
        },
        http_client=client,
    )
    baseline = await poller.fetch({"access_token": "tok"}, {})
    assert baseline.items == []
    assert baseline.metadata["baseline"] is True
    assert [row["key"] for row in baseline.next_cursor["snapshot"]] == ["id", "1", "2"]

    changed = [
        ["id", "name"],
        ["1", "Alpha 2"],
        ["3", "Gamma"],
    ]
    result = poller.parse_response(
        {"range": "Sheet1!A1:B10", "values": changed},
        baseline.next_cursor,
    )
    events = [(item["event"], item["key"]) for item in result.items]
    assert events == [
        ("row_updated", "1"),
        ("row_added", "3"),
        ("row_deleted", "2"),
    ]
    assert result.items[0]["values"] == ["1", "Alpha 2"]
    assert result.metadata == {
        "mode": "diff",
        "revision": result.metadata["revision"],
        "raw_count": 3,
        "added": 1,
        "updated": 1,
        "deleted": 1,
    }
    assert [row["key"] for row in result.next_cursor["snapshot"]] == ["id", "1", "3"]

    unchanged = poller.parse_response(
        {"range": "Sheet1!A1:B10", "values": changed},
        result.next_cursor,
    )
    assert unchanged.items == []
    assert unchanged.metadata["added"] == unchanged.metadata["updated"] == 0


def test_sheets_unkeyed_middle_delete_uses_content_matching():
    poller = GoogleSheetsPoller(
        options={"spreadsheet_id": "sheet-1", "range": "Sheet1!A1:A10"}
    )
    baseline = poller.parse_response(
        {"values": [["a"], ["b"], ["c"]]}, {"spreadsheet_id": "sheet-1"}
    )
    assert baseline.metadata["baseline"] is True

    result = poller.parse_response(
        {"values": [["a"], ["c"]]}, baseline.next_cursor
    )
    assert [(item["event"], item["key"]) for item in result.items] == [
        ("row_deleted", "row:1")
    ]
    assert result.metadata["added"] == 0
    assert result.metadata["updated"] == 0
    assert result.metadata["deleted"] == 1


def test_sheets_dedupe_keys_distinguish_events_and_versions():
    poller = GoogleSheetsPoller(options={"spreadsheet_id": "sheet-1"})
    created = {
        "event": "row_added",
        "spreadsheet_id": "sheet-1",
        "key": "1",
        "values": ["1", "A"],
    }
    updated = {**created, "event": "row_updated", "values": ["1", "B"]}
    deleted = {"event": "row_deleted", "spreadsheet_id": "sheet-1", "key": "1"}
    assert poller.dedupe_key(created) != poller.dedupe_key(updated)
    assert poller.dedupe_key(deleted) != poller.dedupe_key(created)
    assert poller.dedupe_key(created) == poller.dedupe_key(dict(created))


@pytest.mark.asyncio
async def test_sheets_missing_refresh_token_is_a_typed_failure():
    poller = GoogleSheetsPoller(
        options={"spreadsheet_id": "sheet-1", "range": "A1:B2"},
        http_client=FakeHttpClient(),
    )
    with pytest.raises(PollingError) as excinfo:
        await poller.resolve_credentials({})
    assert excinfo.value.code == ConnectorErrorCode.NOT_CONFIGURED.value
    assert "refresh_token" in str(excinfo.value)


# ----------------------------------------------------------------------
# Microsoft OneDrive
# ----------------------------------------------------------------------


def test_one_drive_builds_delegated_and_app_only_delta_urls():
    delegated = MicrosoftOneDrivePoller()
    request = delegated.build_request(
        {"access_token": "tok", "refresh_token": "rt"}, {}
    )
    assert request.url == "https://graph.microsoft.com/v1.0/me/drive/root/delta"
    assert request.params["$top"] == 200

    app_only = MicrosoftOneDrivePoller(options={"drive_id": "drive-1", "folder_id": "folder-1"})
    request = app_only.build_request({"access_token": "tok"}, {})
    assert request.url == (
        "https://graph.microsoft.com/v1.0/drives/drive-1/items/folder-1/delta"
    )

    with pytest.raises(PollingError) as excinfo:
        MicrosoftOneDrivePoller().build_request({"access_token": "tok"}, {})
    assert excinfo.value.code == ConnectorErrorCode.NOT_CONFIGURED.value

    delta = "https://graph.microsoft.com/v1.0/me/drive/root/delta?$deltatoken=abc"
    resumed = delegated.build_request({"access_token": "tok"}, {"delta_link": delta})
    assert resumed.url == delta
    assert resumed.params == {}


@pytest.mark.asyncio
async def test_one_drive_initial_cursor_uses_token_latest_and_first_fetch():
    delta = "https://graph.microsoft.com/v1.0/me/drive/root/delta?$deltatoken=latest"
    client = FakeHttpClient(
        FakeResponse(200, payload={"@odata.deltaLink": delta}),
        FakeResponse(
            200,
            payload={
                "value": [
                    {"id": "i1", "eTag": "v1", "name": "a.txt"},
                    {"id": "i2", "@removed": {"reason": "deleted"}},
                ],
                "@odata.deltaLink": "https://graph.microsoft.com/v1.0/me/drive/root/delta?$deltatoken=next",
            },
        ),
    )
    poller = MicrosoftOneDrivePoller(http_client=client)
    result = await poller.fetch(
        {"access_token": "tok", "refresh_token": "rt"}, {}
    )

    assert client.requests[0]["url"].endswith("/delta")
    assert client.requests[0]["params"] == {"token": "latest"}
    assert client.requests[1]["url"] == delta
    assert [item["id"] for item in result.items] == ["i1", "i2"]
    assert result.items[1]["deleted"] is True
    assert result.metadata["removed_count"] == 1
    assert result.next_cursor["delta_link"].endswith("$deltatoken=next")


def test_one_drive_parse_next_link_and_410_reset():
    poller = MicrosoftOneDrivePoller()
    paged = poller.parse_response(
        {
            "value": [{"id": "i1"}],
            "@odata.nextLink": "https://graph.microsoft.com/v1.0/me/drive/root/delta?$skiptoken=x",
        },
        {"delta_link": "https://graph.microsoft.com/v1.0/me/drive/root/delta?$deltatoken=old"},
    )
    assert paged.next_cursor["next_link"].endswith("$skiptoken=x")
    assert paged.next_cursor["delta_link"].endswith("$deltatoken=old")

    assert poller.dedupe_key({"id": "i1", "eTag": "v1"}) == "onedrive:item:i1:v1"
    assert (
        poller.dedupe_key({"id": "i1", "eTag": "v2"})
        != poller.dedupe_key({"id": "i1", "eTag": "v1"})
    )
    assert poller.dedupe_key({"id": "i1", "deleted": True}) == "onedrive:deleted:i1"


@pytest.mark.asyncio
async def test_one_drive_410_marks_cursor_for_reset():
    client = FakeHttpClient(
        FakeResponse(410, payload={"error": {"message": "resync required"}})
    )
    poller = MicrosoftOneDrivePoller(http_client=client)
    with pytest.raises(PollingError) as excinfo:
        await poller.fetch(
            {"access_token": "tok", "refresh_token": "rt"},
            {"delta_link": "https://graph.microsoft.com/v1.0/me/drive/root/delta?$deltatoken=x"},
        )
    assert excinfo.value.status_code == 410
    assert excinfo.value.reset_cursor is True


@pytest.mark.asyncio
async def test_one_drive_missing_app_credentials_is_a_typed_failure():
    poller = MicrosoftOneDrivePoller(http_client=FakeHttpClient())
    with pytest.raises(PollingError) as excinfo:
        await poller.resolve_credentials({"tenant_id": "contoso"})
    assert excinfo.value.code == ConnectorErrorCode.NOT_CONFIGURED.value
    assert "microsoft_graph" in str(excinfo.value)


# ----------------------------------------------------------------------
# Microsoft SharePoint
# ----------------------------------------------------------------------


def test_share_point_builds_site_and_hostname_delta_urls():
    by_id = MicrosoftSharePointPoller(
        options={"site_id": "contoso.sharepoint.com,site-guid,web-guid", "drive_id": "drive-1"}
    )
    request = by_id.build_request({"access_token": "tok"}, {})
    assert request.url == (
        "https://graph.microsoft.com/v1.0/sites/"
        "contoso.sharepoint.com,site-guid,web-guid/drives/drive-1/root/delta"
    )

    by_host = MicrosoftSharePointPoller(
        options={"site_hostname": "contoso.sharepoint.com", "site_path": "/sites/Team"}
    )
    request = by_host.build_request({"access_token": "tok"}, {})
    assert request.url == (
        "https://graph.microsoft.com/v1.0/sites/contoso.sharepoint.com:/sites/Team:"
        "/drive/root/delta"
    )

    with pytest.raises(PollingError) as excinfo:
        MicrosoftSharePointPoller().build_request({"access_token": "tok"}, {})
    assert excinfo.value.code == ConnectorErrorCode.NOT_CONFIGURED.value
    assert "site_id" in str(excinfo.value)


@pytest.mark.asyncio
async def test_share_point_initial_cursor_and_delta_parse():
    delta = "https://graph.microsoft.com/v1.0/sites/site-1/drive/root/delta?$deltatoken=latest"
    client = FakeHttpClient(
        FakeResponse(200, payload={"@odata.deltaLink": delta}),
        FakeResponse(
            200,
            payload={
                "value": [
                    {"id": "s1", "eTag": "v1", "name": "doc.docx"},
                    {"id": "s2", "@removed": {"reason": "deleted"}},
                ],
                "@odata.deltaLink": "https://graph.microsoft.com/v1.0/sites/site-1/drive/root/delta?$deltatoken=next",
            },
        ),
    )
    poller = MicrosoftSharePointPoller(
        options={"site_id": "site-1"}, http_client=client
    )
    result = await poller.fetch(
        {"access_token": "tok", "refresh_token": "rt"}, {}
    )
    assert client.requests[0]["params"] == {"token": "latest"}
    assert [item["id"] for item in result.items] == ["s1", "s2"]
    assert result.items[1]["deleted"] is True
    assert result.next_cursor["delta_link"].endswith("$deltatoken=next")


@pytest.mark.asyncio
async def test_share_point_410_marks_cursor_for_reset():
    client = FakeHttpClient(
        FakeResponse(410, payload={"error": {"message": "resync required"}})
    )
    poller = MicrosoftSharePointPoller(
        options={"site_id": "site-1"}, http_client=client
    )
    with pytest.raises(PollingError) as excinfo:
        await poller.fetch(
            {"access_token": "tok", "refresh_token": "rt"},
            {"delta_link": "https://graph.microsoft.com/v1.0/sites/site-1/drive/root/delta?$deltatoken=x"},
        )
    assert excinfo.value.status_code == 410
    assert excinfo.value.reset_cursor is True


# ----------------------------------------------------------------------
# Local filesystem
# ----------------------------------------------------------------------


def _touch_ns(path):
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))


@pytest.mark.asyncio
async def test_local_file_baseline_create_modify_delete(tmp_path):
    root = tmp_path / "watched"
    root.mkdir()
    first = root / "a.txt"
    first.write_text("a", encoding="utf-8")

    poller = LocalFilePoller(options={"path": str(root), "recursive": True})
    baseline = await poller.fetch({}, {})
    assert baseline.items == []
    assert baseline.metadata["baseline"] is True
    assert baseline.metadata["watcher"] == "mtime_poll"
    assert "a.txt" in baseline.next_cursor["snapshot"]

    _touch_ns(first)
    second = root / "b.txt"
    second.write_text("b", encoding="utf-8")

    changed = await poller.fetch({}, baseline.next_cursor)
    events = {(item["event"], item["relative_path"]) for item in changed.items}
    assert events == {("modified", "a.txt"), ("created", "b.txt")}
    assert changed.metadata["modified"] == 1
    assert changed.metadata["created"] == 1
    assert "no inotify" in changed.metadata["note"]

    second.unlink()
    deleted = await poller.fetch({}, changed.next_cursor)
    assert [(item["event"], item["relative_path"]) for item in deleted.items] == [
        ("deleted", "b.txt")
    ]
    assert deleted.metadata["deleted"] == 1


@pytest.mark.asyncio
async def test_local_file_pattern_recursive_and_missing_path(tmp_path):
    root = tmp_path / "watched"
    nested = root / "nested"
    nested.mkdir(parents=True)
    (root / "keep.txt").write_text("1", encoding="utf-8")
    (nested / "deep.txt").write_text("2", encoding="utf-8")
    (root / "skip.log").write_text("3", encoding="utf-8")

    poller = LocalFilePoller(
        options={"path": str(root), "recursive": True, "pattern": "*.txt"}
    )
    baseline = await poller.fetch({}, {})
    assert set(baseline.next_cursor["snapshot"]) == {"keep.txt", "nested/deep.txt"}

    shallow = LocalFilePoller(
        options={"path": str(root), "recursive": False, "pattern": "*.txt"}
    )
    baseline = await shallow.fetch({}, {})
    assert set(baseline.next_cursor["snapshot"]) == {"keep.txt"}

    missing = LocalFilePoller(options={"path": str(tmp_path / "nope")})
    with pytest.raises(PollingError) as excinfo:
        await missing.fetch({}, {})
    assert excinfo.value.code == ConnectorErrorCode.NOT_FOUND.value


def test_local_file_dedupe_key_uses_event_and_signature():
    poller = LocalFilePoller()
    created = {
        "event": "created",
        "relative_path": "a.txt",
        "mtime_ns": 1,
        "size": 2,
    }
    modified = {**created, "event": "modified", "mtime_ns": 2}
    deleted = {"event": "deleted", "relative_path": "a.txt"}
    assert poller.dedupe_key(created) != poller.dedupe_key(modified)
    assert poller.dedupe_key(deleted) != poller.dedupe_key(created)
    assert poller.dedupe_key(created) == poller.dedupe_key(dict(created))


# ----------------------------------------------------------------------
# SSE
# ----------------------------------------------------------------------


def test_sse_build_request_sets_last_event_id_and_rejects_bad_urls():
    poller = SsePoller(options={"url": "https://events.example/stream"})
    request = poller.build_request(
        {"bearer_token": "tok"}, {"last_event_id": "42"}
    )
    assert request.url == "https://events.example/stream"
    assert request.headers["Accept"] == "text/event-stream"
    assert request.headers["Last-Event-ID"] == "42"
    assert request.headers["Authorization"] == "Bearer tok"

    with pytest.raises(PollingError) as bad:
        SsePoller(options={"url": "ftp://events.example/stream"}).build_request({}, {})
    assert bad.value.code == ConnectorErrorCode.BAD_REQUEST.value

    with pytest.raises(PollingError) as credentials:
        SsePoller(
            options={"url": "https://user:pass@events.example/stream"}
        ).build_request({}, {})
    assert credentials.value.code == ConnectorErrorCode.BAD_REQUEST.value


def test_sse_parse_response_multiline_and_cursor():
    poller = SsePoller(options={"url": "https://events.example/stream"})
    body = (
        ": keep-alive\n"
        "id: 1\n"
        "event: tick\n"
        "data: hello\n"
        "\n"
        "data: no-id\n"
        "data: second line\n"
        "\n"
        "retry: 2500\n"
        "id: 2\n"
        "data: last\n"
        "\n"
    )
    result = poller.parse_response({"body": body})
    assert [(item["id"], item["event"], item["data"]) for item in result.items] == [
        ("1", "tick", "hello"),
        (None, "message", "no-id\nsecond line"),
        ("2", "message", "last"),
    ]
    assert result.next_cursor == {"last_event_id": "2", "retry_ms": 2500}
    assert poller.dedupe_key({"id": "1"}) == "sse:event:1"
    assert poller.dedupe_key({"event": "message", "data": "x"}) == poller.dedupe_key(
        {"event": "message", "data": "x"}
    )


@pytest.mark.asyncio
async def test_sse_reconnects_with_last_event_id_and_advances_cursor():
    client = FakeSseClient(
        FakeSseResponse(lines=["id: 1", "event: message", "data: one", ""]),
        FakeSseResponse(lines=["id: 2", "event: message", "data: two", ""]),
    )
    poller = SsePoller(
        options={
            "url": "https://events.example/stream",
            "reconnect_attempts": 1,
            "retry_ms": 0,
            "idle_timeout_seconds": 1,
            "max_events": 10,
        },
        http_client=client,
    )
    result = await poller.fetch({}, {"last_event_id": "0"})

    assert [item["id"] for item in result.items] == ["1", "2"]
    assert client.requests[0]["headers"]["Last-Event-ID"] == "0"
    assert client.requests[1]["headers"]["Last-Event-ID"] == "1"
    assert result.next_cursor["last_event_id"] == "2"
    assert result.metadata["reconnects"] == 1
    assert all("_last_event_id" not in item for item in result.items)


@pytest.mark.asyncio
async def test_sse_dedupes_replayed_event_across_reconnect():
    client = FakeSseClient(
        FakeSseResponse(lines=["id: 1", "data: one", ""]),
        FakeSseResponse(lines=["id: 1", "data: one", "", "id: 2", "data: two", ""]),
    )
    poller = SsePoller(
        options={
            "url": "https://events.example/stream",
            "reconnect_attempts": 1,
            "retry_ms": 0,
            "idle_timeout_seconds": 1,
            "max_events": 10,
        },
        http_client=client,
    )
    result = await poller.fetch({}, {})
    assert [item["id"] for item in result.items] == ["1", "2"]
    assert result.next_cursor["last_event_id"] == "2"


@pytest.mark.asyncio
async def test_sse_non_streaming_client_fallback_reads_body():
    client = FakeHttpClient(
        FakeResponse(
            200,
            text="id: 9\ndata: buffered\n\n",
            headers={"content-type": "text/event-stream"},
        )
    )
    poller = SsePoller(
        options={
            "url": "https://events.example/stream",
            "reconnect_attempts": 0,
        },
        http_client=client,
    )
    result = await poller.fetch({}, {"last_event_id": "8"})
    assert [(item["id"], item["data"]) for item in result.items] == [("9", "buffered")]
    assert result.next_cursor["last_event_id"] == "9"
    assert client.requests[0]["headers"]["Last-Event-ID"] == "8"


@pytest.mark.asyncio
async def test_sse_401_is_a_non_retryable_auth_failure():
    client = FakeSseClient(
        FakeSseResponse(
            status_code=401,
            payload={"error": {"message": "token expired"}},
        )
    )
    poller = SsePoller(
        options={"url": "https://events.example/stream"}, http_client=client
    )
    with pytest.raises(PollingError) as excinfo:
        await poller.fetch({"bearer_token": "expired"}, {})
    assert excinfo.value.code == ConnectorErrorCode.AUTH_FAILED.value
    assert excinfo.value.retryable is False


@pytest.mark.asyncio
async def test_sse_idle_timeout_returns_without_blocking_the_daemon():
    class BlockingResponse(FakeSseResponse):
        async def aiter_lines(self):
            await asyncio.sleep(10)
            yield "id: never"

    client = FakeSseClient(BlockingResponse())
    poller = SsePoller(
        options={
            "url": "https://events.example/stream",
            "idle_timeout_seconds": 0.05,
            "reconnect_attempts": 0,
        },
        http_client=client,
    )
    started = time.monotonic()
    result = await poller.fetch({}, {})
    assert result.items == []
    assert time.monotonic() - started < 2.0


# ----------------------------------------------------------------------
# Shared registry bootstrap
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_extra_poller_works_through_shared_registry(restore_extra_registry):
    register_extra_native_pollers()
    client = FakeHttpClient(
        FakeResponse(200, payload={"startPageToken": "500"}),
    )
    cursor = await bootstrap_native_cursor(
        "google_drive_trigger",
        credentials={"access_token": "tok"},
        http_client=client,
    )
    assert cursor == {"start_page_token": "500"}
    assert client.requests[0]["url"].endswith("/changes/startPageToken")
    assert isinstance(get_native_poller("google_drive_trigger"), GoogleDrivePoller)


def test_extra_keys_round_trip_through_cursor_helpers():
    from app.triggers.native_pollers import decode_cursor, encode_cursor

    cursor = {"delta_link": "https://graph.microsoft.com/v1.0/me/drive/root/delta?x=1"}
    assert decode_cursor(encode_cursor(cursor)) == cursor
    assert json.loads(encode_cursor(cursor)) == cursor
