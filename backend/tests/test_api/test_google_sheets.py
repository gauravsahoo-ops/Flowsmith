"""Google Sheets connector tests (Phase 39).

OAuth reuses the shared Google app (config_prefix=google) with a sheets
scope set; provider covers read/append/update + taxonomy; full stack
runs an append through queue/engine with expressions and secret-leak
check.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.config import Settings
from app.connectors import ConnectorError, ConnectorErrorCode, get_registry, register_builtin_connectors
from tests.test_api.conftest import auth_headers, register


def _settings(**kw) -> Settings:
    return Settings(google_client_id="G_CID", google_client_secret="G_SECRET", **kw)


class FakeHTTPClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *e):
        pass

    async def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _json(status, payload):
    return httpx.Response(status, json=payload, request=httpx.Request("GET", "http://fake"))


def _patch(responses):
    fake = FakeHTTPClient(responses)
    cm = MagicMock()
    cm.__aenter__.return_value = fake
    cm.__aexit__ = AsyncMock(return_value=False)
    p = patch("app.providers.base.get_safe_http_client", return_value=cm)
    p.start()
    return p, fake


CREDS = {"oauth": True, "refresh_token": "RT_S", "user": "me@gmail.com"}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    r = get_registry()
    r.initialize()
    register_builtin_connectors()
    monkeypatch.setattr("app.providers.google_sheets._get_settings", lambda: _settings())
    yield


def test_append_row_refreshes_then_posts():
    patcher, fake = _patch([
        _json(200, {"access_token": "AT", "expires_in": 3600}),
        _json(200, {"updates": {"updatedCells": 3, "updatedRange": "Sheet1!A5:C5"}}),
    ])
    try:
        from app.providers.google_sheets import GoogleSheetsProviderClient

        result = asyncio.new_event_loop().run_until_complete(
            GoogleSheetsProviderClient().append_row(CREDS, "ssid123", "Sheet1!A:C", ["a", 1, True])
        )
    finally:
        patcher.stop()

    assert result["appended"] is True
    m2, u2, k2 = fake.calls[1]
    assert ":append" in u2
    assert k2["json"]["values"] == [["a", 1, True]]
    assert k2["params"]["valueInputOption"] == "USER_ENTERED"


def test_read_maps_rows():
    patcher, fake = _patch([
        _json(200, {"access_token": "AT", "expires_in": 3600}),
        _json(200, {"values": [["n", "e"], ["Ada", "a@b.com"]], "range": "Sheet1!A2:B3"}),
    ])
    try:
        from app.providers.google_sheets import GoogleSheetsProviderClient

        result = asyncio.new_event_loop().run_until_complete(
            GoogleSheetsProviderClient().read_values(CREDS, "ssid123", "Sheet1!A2:B100")
        )
    finally:
        patcher.stop()

    assert result["count"] == 2
    assert result["start_row"] == 2
    assert result["row_numbers"] == [2, 3]
    assert result["rows"] == [
        {"row_number": 2, "values": ["n", "e"]},
        {"row_number": 3, "values": ["Ada", "a@b.com"]},
    ]


def test_range_start_row_handles_a1_forms():
    from app.providers.google_sheets import range_start_row

    assert range_start_row("Sheet1!A2:S1000") == 2
    assert range_start_row("'Data 2026'!B10:D20") == 10
    assert range_start_row("A5:C") == 5
    assert range_start_row("Sheet1") == 1
    assert range_start_row("") == 1


def test_taxonomy_and_bad_spreadsheet_id():
    for status_code, expected_code, retryable in ((403, ConnectorErrorCode.FORBIDDEN, False), (429, ConnectorErrorCode.RATE_LIMITED, True)):
        patcher, _f = _patch([
            _json(200, {"access_token": "AT", "expires_in": 3600}),
            _json(status_code, {"error": {"message": "no"}}),
        ])
        try:
            from app.providers.google_sheets import GoogleSheetsProviderClient

            async def go():
                await GoogleSheetsProviderClient().read_values(CREDS, "ssid", "Sheet1!A1")

            loop = asyncio.new_event_loop()
            try:
                loop.run_until_complete(go())
                raise AssertionError(f"{status_code} should raise")
            except ConnectorError as exc:
                assert exc.code == expected_code.value and exc.retryable is retryable
            finally:
                loop.close()
        finally:
            patcher.stop()

    from app.providers.google_sheets import GoogleSheetsProviderClient

    async def bad():
        await GoogleSheetsProviderClient().read_values(CREDS, "../x", "Sheet1!A1")

    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(bad())
        raise AssertionError("bad id should raise")
    except ConnectorError as exc:
        assert "Invalid spreadsheet id" in str(exc)
    finally:
        loop.close()


# ----------------------------------------------------------------------
# Full stack
# ----------------------------------------------------------------------

SHEETS_CRED = {"oauth": True, "refresh_token": "S_RT_SECRET_42", "user": "me@gmail.com"}


def test_full_stack_google_sheets_append(client):
    headers = auth_headers(register(client)["token"])
    cred = client.post(
        "/api/credentials",
        json={"name": "Sheets", "type": "google_sheets", "data": SHEETS_CRED},
        headers=headers,
    ).json()["data"]

    wf = {
        "id": "wf_gsheets",
        "name": "GS append",
        "nodes": [
            {"id": "trigger", "type": "manual_trigger", "parameters": {}},
            {
                "id": "sheet",
                "type": "google_sheets",
                "parameters": {
                    "operation": "append",
                    "spreadsheet_id": "ssidABC123",
                    "range": "Sheet1!A:C",
                    "values": ["{{ $json.name }}", "{{ $json.email }}", "{{ $now }}"],
                },
                "credentials": {"google_sheets": cred["id"]},
            },
        ],
        "connections": [{"source": "trigger", "target": "sheet"}],
        "settings": {},
    }
    assert client.post("/api/workflows", json=wf, headers=headers).status_code == 201

    patcher, fake = _patch([
        _json(200, {"access_token": "AT_FS", "expires_in": 3600}),
        _json(200, {"updates": {"updatedCells": 3, "updatedRange": "Sheet1!A9:C9"}}),
    ])
    try:
        resp = client.post("/api/workflows/wf_gsheets/run", json={"data": {"name": "Ada", "email": "ada@b.io"}}, headers=headers)
        eid = resp.json()["data"]["execution_id"]
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            data = client.get(f"/api/executions/{eid}", headers=headers).json()["data"]
            if data["status"] not in ("running", "queued"):
                break
            time.sleep(0.05)
    finally:
        patcher.stop()

    assert data["status"] == "success", data.get("error")
    data_calls = [(m, u, k) for (m, u, k) in fake.calls if not u.endswith("/token")]
    assert data_calls and ":append" in data_calls[0][1]
    row = data_calls[0][2]["json"]["values"][0]
    assert row[0] == "Ada" and row[1] == "ada@b.io"  # expression-resolved
    raw = json.dumps(data, default=str)
    assert "S_RT_SECRET_42" not in raw


def test_append_columns_maps_to_row_with_column_numbers():
    patcher, fake = _patch([
        _json(200, {"access_token": "AT", "expires_in": 3600}),
        _json(200, {"updates": {"updatedCells": 3, "updatedRange": "Sheet1!A9:C9"}}),
    ])
    try:
        from app.connectors.google_sheets_connector import GoogleSheetsConnector

        result = asyncio.new_event_loop().run_until_complete(
            GoogleSheetsConnector().op_execute(
                "append",
                {
                    "spreadsheet_id": "ssid123",
                    "range": "Sheet1!A2:S1000",
                    "columns": {"1": "Name", "3": "{{ $json.x }}", "2": 5},
                },
                {"credentials": {"google_sheets": CREDS}},
            )
        )
    finally:
        patcher.stop()

    assert result["appended"] is True
    append_call = fake.calls[1]
    assert ":append" in append_call[1]
    assert append_call[2]["json"]["values"] == [["Name", 5, "{{ $json.x }}"]]


def test_append_columns_respects_range_start_column_and_letter_keys():
    patcher, fake = _patch([
        _json(200, {"access_token": "AT", "expires_in": 3600}),
        _json(200, {"updates": {"updatedCells": 3, "updatedRange": "Sheet1!C9:E9"}}),
    ])
    try:
        from app.connectors.google_sheets_connector import GoogleSheetsConnector

        asyncio.new_event_loop().run_until_complete(
            GoogleSheetsConnector().op_execute(
                "append",
                {
                    "spreadsheet_id": "ssid123",
                    "range": "Sheet1!C2:F100",
                    "columns": {"C": "start", "5": 7},
                },
                {"credentials": {"google_sheets": CREDS}},
            )
        )
    finally:
        patcher.stop()

    assert fake.calls[1][2]["json"]["values"] == [["start", "", 7]]


def test_append_columns_rejects_duplicate_or_out_of_range_columns():
    from app.connectors.google_sheets_connector import GoogleSheetsConnector

    connector = GoogleSheetsConnector()

    async def call(columns, range_="Sheet1!C2:F100"):
        await connector.op_execute(
            "append",
            {"spreadsheet_id": "ssid123", "range": range_, "columns": columns},
            {"credentials": {"google_sheets": CREDS}},
        )

    loop = asyncio.new_event_loop()
    try:
        for columns in ({"C": "a", "3": "b"}, {"1": "a"}, {"nope": "a"}):
            try:
                loop.run_until_complete(call(columns))
                raise AssertionError(f"columns={columns} should raise")
            except ConnectorError as exc:
                assert exc.code == "CONNECTOR_BAD_REQUEST"
    finally:
        loop.close()


def test_google_sheets_definition_exposes_columns_for_append():
    definition = get_registry().get_definition("google_sheets")
    assert definition is not None
    op = definition.operations["append"]
    props = op.input_schema["properties"]
    assert "columns" in props
    assert "columns" in op.input_schema["required"]
    assert props["columns"]["type"] == "object"


def test_google_sheets_definition_exposes_delete_rows():
    definition = get_registry().get_definition("google_sheets")
    assert definition is not None
    assert "delete_rows" in definition.operations
    op = definition.operations["delete_rows"]
    assert op.display_name == "Delete Rows"
    assert {"spreadsheet_id", "sheet_id", "start_row", "end_row"} <= set(
        op.input_schema["properties"]
    )
    for name in ("start_row", "end_row"):
        prop = op.input_schema["properties"][name]
        assert prop["type"] == "string"
        assert "{{ $json.row_number }}" in prop["description"]


def test_full_stack_google_sheets_append_columns(client):
    headers = auth_headers(register(client)["token"])
    cred = client.post(
        "/api/credentials",
        json={"name": "Sheets", "type": "google_sheets", "data": SHEETS_CRED},
        headers=headers,
    ).json()["data"]

    wf = {
        "id": "wf_gsheets_columns",
        "name": "GS append columns",
        "nodes": [
            {"id": "trigger", "type": "manual_trigger", "parameters": {}},
            {
                "id": "sheet",
                "type": "google_sheets",
                "parameters": {
                    "operation": "append",
                    "spreadsheet_id": "ssidABC123",
                    "range": "Sheet1!A2:S1000",
                    "columns": {
                        "1": "{{ $json.name }}",
                        "3": "{{ $json.email }}",
                    },
                },
                "credentials": {"google_sheets": cred["id"]},
            },
        ],
        "connections": [{"source": "trigger", "target": "sheet"}],
        "settings": {},
    }
    assert client.post("/api/workflows", json=wf, headers=headers).status_code == 201

    patcher, fake = _patch([
        _json(200, {"access_token": "AT_FS", "expires_in": 3600}),
        _json(200, {"updates": {"updatedCells": 3, "updatedRange": "Sheet1!A9:S9"}}),
    ])
    try:
        resp = client.post(
            "/api/workflows/wf_gsheets_columns/run",
            json={"data": {"name": "Ada", "email": "ada@b.io"}},
            headers=headers,
        )
        eid = resp.json()["data"]["execution_id"]
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            data = client.get(f"/api/executions/{eid}", headers=headers).json()["data"]
            if data["status"] not in ("running", "queued"):
                break
            time.sleep(0.05)
    finally:
        patcher.stop()

    assert data["status"] == "success", data.get("error")
    append_calls = [(m, u, k) for (m, u, k) in fake.calls if ":append" in u]
    assert append_calls
    assert append_calls[0][2]["json"]["values"] == [["Ada", "", "ada@b.io"]]


def test_google_sheets_delete_row_fields_render_as_expression_inputs(client):
    headers = auth_headers(register(client)["token"])
    resp = client.get("/api/nodes/google_sheets/parameters", headers=headers)
    assert resp.status_code == 200
    fields = {f["name"]: f for f in resp.json()["data"]["fields"]}
    assert fields["start_row"]["type"] == "string"
    assert fields["end_row"]["type"] == "string"


def test_delete_rows_uses_delete_dimension_request():
    patcher, fake = _patch([
        _json(200, {"access_token": "AT", "expires_in": 3600}),
        _json(200, {"replies": [{}]}),
    ])
    try:
        from app.connectors.google_sheets_connector import GoogleSheetsConnector

        connector = GoogleSheetsConnector()
        result = asyncio.new_event_loop().run_until_complete(
            connector.op_execute(
                "delete_rows",
                {
                    "spreadsheet_id": "ssid123",
                    "sheet_id": 0,
                    "start_row": 2,
                    "end_row": 4,
                },
                {"credentials": {"google_sheets": CREDS}},
            )
        )
    finally:
        patcher.stop()

    assert result["deleted_rows"] == 3
    assert result["start_row"] == 2 and result["end_row"] == 4
    batch_call = fake.calls[1]
    assert ":batchUpdate" in batch_call[1]
    assert batch_call[2]["json"] == {
        "requests": [{
            "deleteDimension": {
                "range": {
                    "sheetId": 0,
                    "dimension": "ROWS",
                    "startIndex": 1,
                    "endIndex": 4,
                }
            }
        }]
    }


def test_delete_rows_rejects_inverted_row_range():
    from app.providers.google_sheets import GoogleSheetsProviderClient

    async def go():
        await GoogleSheetsProviderClient().delete_rows(
            CREDS, "ssid123", 0, 5, 2
        )

    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(go())
        raise AssertionError("end_row < start_row should raise")
    except ConnectorError as exc:
        assert exc.code == "CONNECTOR_BAD_REQUEST"
        assert "end_row" in str(exc)
    finally:
        loop.close()


def test_append_retries_after_write_quota_429(monkeypatch):
    patcher, fake = _patch([
        _json(200, {"access_token": "AT", "expires_in": 3600}),
        _json(429, {
            "error": {
                "code": 429,
                "status": "RESOURCE_EXHAUSTED",
                "message": "Quota exceeded for quota metric 'Write requests' and limit 'Write requests per minute per user'",
            }
        }),
        _json(200, {"updates": {"updatedCells": 3, "updatedRange": "Sheet1!A5:C5"}}),
    ])
    sleeps: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr("app.providers.google_sheets.asyncio.sleep", _fake_sleep)
    try:
        from app.providers.google_sheets import GoogleSheetsProviderClient

        result = asyncio.new_event_loop().run_until_complete(
            GoogleSheetsProviderClient().append_row(
                CREDS, "ssid123", "Sheet1!A:C", ["a", 1, True]
            )
        )
    finally:
        patcher.stop()

    assert result["appended"] is True
    assert sleeps == [60.0]
    assert len(fake.calls) == 3  # token refresh, 429, successful retry


def test_missing_google_sheets_scope_returns_actionable_error():
    patcher, _fake = _patch([
        _json(200, {"access_token": "AT", "expires_in": 3600}),
        _json(403, {
            "error": {
                "code": 403,
                "status": "PERMISSION_DENIED",
                "message": "Request had insufficient authentication scopes.",
                "details": [{"reason": "ACCESS_TOKEN_SCOPE_INSUFFICIENT"}],
            }
        }),
    ])
    try:
        from app.providers.google_sheets import GoogleSheetsProviderClient

        async def go():
            await GoogleSheetsProviderClient().read_values(
                CREDS, "ssid123", "Sheet1!A1:B2"
            )

        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(go())
            raise AssertionError("missing scope should raise")
        except ConnectorError as exc:
            assert exc.code == "CONNECTOR_FORBIDDEN"
            assert "reconnect" in str(exc).lower()
            assert "google sheets" in str(exc).lower()
        finally:
            loop.close()
    finally:
        patcher.stop()


def test_full_stack_delete_rows_accepts_dynamic_row_number(client):
    headers = auth_headers(register(client)["token"])
    cred = client.post(
        "/api/credentials",
        json={"name": "Sheets", "type": "google_sheets", "data": SHEETS_CRED},
        headers=headers,
    ).json()["data"]

    wf = {
        "id": "wf_gsheets_delete_dynamic",
        "name": "GS delete dynamic row",
        "nodes": [
            {"id": "trigger", "type": "manual_trigger", "parameters": {}},
            {
                "id": "sheet",
                "type": "google_sheets",
                "parameters": {
                    "operation": "delete_rows",
                    "spreadsheet_id": "ssidABC123",
                    "sheet_id": 0,
                    "start_row": "{{ $json.row_number }}",
                    "end_row": "{{ $json.row_number }}",
                },
                "credentials": {"google_sheets": cred["id"]},
            },
        ],
        "connections": [{"source": "trigger", "target": "sheet"}],
        "settings": {},
    }
    assert client.post("/api/workflows", json=wf, headers=headers).status_code == 201

    patcher, fake = _patch([
        _json(200, {"access_token": "AT_FS", "expires_in": 3600}),
        _json(200, {"replies": [{}]}),
    ])
    try:
        resp = client.post(
            "/api/workflows/wf_gsheets_delete_dynamic/run",
            json={"data": {"row_number": 7}},
            headers=headers,
        )
        eid = resp.json()["data"]["execution_id"]
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            data = client.get(f"/api/executions/{eid}", headers=headers).json()["data"]
            if data["status"] not in ("running", "queued"):
                break
            time.sleep(0.05)
    finally:
        patcher.stop()

    assert data["status"] == "success", data.get("error")
    batch_calls = [(m, u, k) for (m, u, k) in fake.calls if ":batchUpdate" in u]
    assert batch_calls
    req = batch_calls[0][2]["json"]["requests"][0]["deleteDimension"]["range"]
    assert req == {"sheetId": 0, "dimension": "ROWS", "startIndex": 6, "endIndex": 7}


def test_discovery_lists_google_sheets(client):
    headers = auth_headers(register(client)["token"])
    keys = [c.get("connector_key") or c.get("key") for c in client.get("/api/connectors", headers=headers).json()["data"]]
    assert "google_sheets" in keys
