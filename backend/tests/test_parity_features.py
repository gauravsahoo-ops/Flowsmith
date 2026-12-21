"""Parity features regression tests (n8n parity wave).

Covers Google Sheets filters/upsert/delete columns+spreadsheet/service account
+ row trigger options, HubSpot filter-group search/recent/engagements/lists,
and Salesforce convenience operations/visual query builder/record poller.
"""

from __future__ import annotations

import asyncio
import base64
import json

import httpx
import pytest
import respx

from app.config import Settings
from app.connectors import ConnectorError
from app.connectors.hubspot_connector import HubSpotConnector
from app.connectors.salesforce_connector import SalesforceConnector
from app.connectors.salesforce_definition import (
    RESOURCE_OPERATION_MATRIX,
    build_salesforce_definition,
)
from app.connectors.google_sheets_definition import build_google_sheets_definition
from app.connectors.hubspot_definition import build_hubspot_definition
from app.providers.google_sheets import GoogleSheetsProviderClient
from app.providers.hubspot import HubSpotProviderClient


SHEETS_TOKEN_URL = "https://oauth2.googleapis.com/token"
SHEETS_CREDS = {"oauth": True, "refresh_token": "RT_PARITY", "user": "me@example.com"}
HS_CREDS = {"private_token": "pat-parity"}
HS_CTX = {"credentials": {"hubspot": HS_CREDS}}
SF_CREDS = {"access_token": "sf-token", "instance_url": "https://example.my.salesforce.com"}
SF_CTX = {"credentials": {"salesforce": SF_CREDS}}


def _sheet_token():
    return httpx.Response(200, json={"access_token": "AT", "expires_in": 3600})


@pytest.fixture(autouse=True)
def _google_oauth_env(monkeypatch):
    from app.connectors import get_registry, register_builtin_connectors

    registry = get_registry()
    registry.initialize()
    register_builtin_connectors()
    monkeypatch.setattr(
        "app.providers.google_sheets._get_settings",
        lambda: Settings(google_client_id="G_CID", google_client_secret="G_SECRET"),
    )


# ======================================================================
# Definitions / metadata
# ======================================================================


def test_definitions_expose_new_operations():
    gs = build_google_sheets_definition()
    for op in (
        "append_or_update", "update_row", "delete_columns", "delete_spreadsheet",
    ):
        assert op in gs.operations
    read_props = gs.operations["read"].input_schema["properties"]
    assert {"filters", "combine_filters", "first_match_only", "header_row"} <= set(read_props)
    assert gs.operations["append_or_update"].input_schema["required"] == [
        "spreadsheet_id", "match_column", "match_value", "columns",
    ]
    assert "service_account_json" in gs.credential_types["google_sheets"].secret_fields

    hs = build_hubspot_definition()
    for op in (
        "recent", "add_to_list", "remove_from_list", "list_contact_lists",
        "create_engagement", "get_engagement", "list_engagements", "delete_engagement",
    ):
        assert op in hs.operations
    search_props = hs.operations["search"].input_schema["properties"]
    assert {"filter_groups", "sort_by", "sort_direction", "result_properties", "operator"} <= set(search_props)
    assert "enum" not in search_props["object_type"]

    sf = build_salesforce_definition()
    for op in ("add_note", "add_comment", "add_to_campaign", "upload_document"):
        assert op in sf.operations
    qprops = sf.operations["query"].input_schema["properties"]
    assert {"query_mode", "fields", "conditions", "filter_logic", "order_by", "limit"} <= set(qprops)
    assert "record_events" in sf.triggers
    assert sf.triggers["record_events"].trigger_type == "polling"
    assert "add_note" in RESOURCE_OPERATION_MATRIX["Account"]
    assert "add_comment" in RESOURCE_OPERATION_MATRIX["Case"]
    assert "upload_document" in RESOURCE_OPERATION_MATRIX["Document"]


# ======================================================================
# Google Sheets
# ======================================================================


@pytest.mark.asyncio
async def test_google_sheets_read_filters_and_formatting():
    with respx.mock:
        respx.post(SHEETS_TOKEN_URL).mock(return_value=_sheet_token())
        route = respx.get(
            "https://sheets.googleapis.com/v4/spreadsheets/ssid123/values/Sheet1!A1:E10"
        ).mock(return_value=httpx.Response(200, json={
            "range": "Sheet1!A1:E4",
            "values": [
                ["Email", "Name", "Status", "Score", "Notes"],
                ["a@x.com", "Alice", "Active", 42, "first"],
                ["b@x.com", "Bob", "Pending", 17, "second"],
                ["c@x.com", "Carol", "Active", 99, "third"],
            ],
        }))
        provider = GoogleSheetsProviderClient()
        out = await provider.read_values(
            SHEETS_CREDS, "ssid123", "Sheet1!A1:E10",
            filters=[{"column": "Status", "value": "Active"}],
            combine_filters="AND",
            value_render_option="UNFORMATTED_VALUE",
        )
        assert route.called
        assert [row["row_number"] for row in out["rows"]] == [2, 4]
        assert out["count"] == 2 and out["total_rows"] == 3
        assert out["combine_filters"] == "AND"
        assert route.calls.last.request.url.params["valueRenderOption"] == "UNFORMATTED_VALUE"

        # OR + first match only + numeric column token
        out_or = await provider.read_values(
            SHEETS_CREDS, "ssid123", "Sheet1!A1:E10",
            filters=[
                {"column": "2", "value": "Bob"},
                {"column": "Notes", "value": "third"},
            ],
            combine_filters="OR",
            first_match_only=True,
        )
        assert out_or["count"] == 1 and out_or["rows"][0]["row_number"] == 3

        # Unknown header is a typed bad request before returning rows
        with pytest.raises(ConnectorError) as excinfo:
            await provider.read_values(
                SHEETS_CREDS, "ssid123", "Sheet1!A1:E10",
                filters=[{"column": "MissingHeader", "value": "x"}],
            )
        assert excinfo.value.code == "CONNECTOR_BAD_REQUEST"
        assert "not found in the header row" in str(excinfo.value)


@pytest.mark.asyncio
async def test_google_sheets_read_filter_external_header_row():
    with respx.mock:
        respx.post(SHEETS_TOKEN_URL).mock(return_value=_sheet_token())
        respx.get(
            "https://sheets.googleapis.com/v4/spreadsheets/ssid123/values/Sheet1!A2:E10"
        ).mock(return_value=httpx.Response(200, json={
            "range": "Sheet1!A2:E3",
            "values": [
                ["a@x.com", "Alice", "Active"],
                ["b@x.com", "Bob", "Pending"],
            ],
        }))
        respx.get(
            "https://sheets.googleapis.com/v4/spreadsheets/ssid123/values/Sheet1!A1:ZZ1"
        ).mock(return_value=httpx.Response(200, json={
            "range": "Sheet1!A1:C1",
            "values": [["Email", "Name", "Status"]],
        }))
        out = await GoogleSheetsProviderClient().read_values(
            SHEETS_CREDS, "ssid123", "Sheet1!A2:E10",
            header_row=1,
            filters=[{"column": "Email", "value": "b@x.com"}],
        )
        assert out["count"] == 1
        assert out["rows"][0]["row_number"] == 3
        assert out["rows"][0]["values"][1] == "Bob"


@pytest.mark.asyncio
async def test_google_sheets_append_or_update_existing_and_append():
    with respx.mock:
        respx.post(SHEETS_TOKEN_URL).mock(return_value=_sheet_token())
        respx.get(
            "https://sheets.googleapis.com/v4/spreadsheets/ssid123/values/Sheet1"
        ).mock(return_value=httpx.Response(200, json={
            "range": "Sheet1!A1:C2",
            "values": [
                ["Email", "Name", "Status"],
                ["a@x.com", "Alice", "Active"],
            ],
        }))
        update_route = respx.put(
            "https://sheets.googleapis.com/v4/spreadsheets/ssid123/values/Sheet1!A2:C2"
        ).mock(return_value=httpx.Response(200, json={"updatedCells": 3, "updatedRows": 1}))
        provider = GoogleSheetsProviderClient()
        result = await provider.upsert_row(
            SHEETS_CREDS, "ssid123", "Sheet1",
            "Email", "a@x.com",
            {"Name": "Alicia", "Status": "Inactive"},
        )
        assert result["updated"] is True and result["appended"] is False
        assert result["row_number"] == 2
        sent = json.loads(update_route.calls.last.request.content)
        assert sent["values"] == [["a@x.com", "Alicia", "Inactive"]]

    with respx.mock:
        respx.post(SHEETS_TOKEN_URL).mock(return_value=_sheet_token())
        respx.get(
            "https://sheets.googleapis.com/v4/spreadsheets/ssid123/values/Sheet1"
        ).mock(return_value=httpx.Response(200, json={
            "range": "Sheet1!A1:C2",
            "values": [
                ["Email", "Name", "Status"],
                ["a@x.com", "Alice", "Active"],
            ],
        }))
        append_route = respx.post(
            "https://sheets.googleapis.com/v4/spreadsheets/ssid123/values/Sheet1!A1:append"
        ).mock(return_value=httpx.Response(200, json={
            "updates": {"updatedCells": 2, "updatedRange": "Sheet1!A3:C3"},
        }))
        provider = GoogleSheetsProviderClient()
        result = await provider.upsert_row(
            SHEETS_CREDS, "ssid123", "Sheet1",
            "Email", "b@x.com",
            {"Name": "Bob"},
        )
        assert result["appended"] is True and result["updated"] is False
        sent = json.loads(append_route.calls.last.request.content)
        assert sent["values"] == [["b@x.com", "Bob", ""]]

        # update_row (append_if_missing=False) must not append
        result2 = await provider.upsert_row(
            SHEETS_CREDS, "ssid123", "Sheet1",
            "Email", "nobody@x.com",
            {"Name": "Nobody"},
            append_if_missing=False,
        )
        assert result2["found"] is False and result2["updated"] is False and result2["appended"] is False
        assert append_route.call_count == 1


@pytest.mark.asyncio
async def test_google_sheets_upsert_new_header_column_and_letter_keys():
    with respx.mock:
        respx.post(SHEETS_TOKEN_URL).mock(return_value=_sheet_token())
        respx.get(
            "https://sheets.googleapis.com/v4/spreadsheets/ssid123/values/Sheet1"
        ).mock(return_value=httpx.Response(200, json={
            "values": [["Email", "Name"], ["a@x.com", "Alice"]],
        }))
        header_route = respx.put(
            "https://sheets.googleapis.com/v4/spreadsheets/ssid123/values/Sheet1!A1:C1"
        ).mock(return_value=httpx.Response(200, json={"updatedCells": 3, "updatedRows": 1}))
        append_route = respx.post(
            "https://sheets.googleapis.com/v4/spreadsheets/ssid123/values/Sheet1!A1:append"
        ).mock(return_value=httpx.Response(200, json={"updates": {"updatedCells": 3}}))
        result = await GoogleSheetsProviderClient().upsert_row(
            SHEETS_CREDS, "ssid123", "Sheet1",
            "A", "new@x.com",
            {"B": "New Name", "Notes": "hello"},
        )
        assert result["appended"] is True
        header_body = json.loads(header_route.calls.last.request.content)
        assert header_body["values"] == [["Email", "Name", "Notes"]]
        sent = json.loads(append_route.calls.last.request.content)
        assert sent["values"] == [["new@x.com", "New Name", "hello"]]


@pytest.mark.asyncio
async def test_google_sheets_short_header_names_match_before_column_tokens():
    with respx.mock:
        respx.post(SHEETS_TOKEN_URL).mock(return_value=_sheet_token())
        respx.get(
            "https://sheets.googleapis.com/v4/spreadsheets/ssid123/values/Sheet1"
        ).mock(return_value=httpx.Response(200, json={
            "values": [
                ["id", "name", "status"],
                ["1", "Ada", "open"],
                ["2", "Bob", "closed"],
            ],
        }))
        update_route = respx.put(
            "https://sheets.googleapis.com/v4/spreadsheets/ssid123/values/Sheet1!A3:C3"
        ).mock(return_value=httpx.Response(200, json={"updatedCells": 3, "updatedRows": 1}))
        result = await GoogleSheetsProviderClient().upsert_row(
            SHEETS_CREDS, "ssid123", "Sheet1",
            "id", "2",
            {"status": "updated"},
        )
        assert result["updated"] is True and result["found"] is True
        assert result["match_column_index"] == 1
        assert result["row_number"] == 3
        sent = json.loads(update_route.calls.last.request.content)
        assert sent["values"] == [["2", "Bob", "updated"]]


def test_google_sheets_oauth_preferred_when_both_auth_modes_present():
    provider = GoogleSheetsProviderClient()
    service_account = json.dumps({
        "client_email": "flowsmith-sheets@example.iam.gserviceaccount.com",
        "private_key": "test-key",
    })
    assert provider._use_service_account({"service_account_json": service_account}) is True
    assert provider._use_service_account({
        "refresh_token": "RT_PARITY",
        "service_account_json": service_account,
    }) is False


@pytest.mark.asyncio
async def test_google_sheets_delete_columns_and_spreadsheet():
    with respx.mock:
        respx.post(SHEETS_TOKEN_URL).mock(return_value=_sheet_token())
        batch = respx.post(
            "https://sheets.googleapis.com/v4/spreadsheets/ssid123:batchUpdate"
        ).mock(return_value=httpx.Response(200, json={"replies": [{}]}))
        drive = respx.delete(
            "https://www.googleapis.com/drive/v3/files/ssid123"
        ).mock(return_value=httpx.Response(204))
        provider = GoogleSheetsProviderClient()
        out = await provider.delete_columns(SHEETS_CREDS, "ssid123", 0, "B", "3")
        assert out["deleted_columns"] == 2
        body = json.loads(batch.calls.last.request.content)
        assert body == {
            "requests": [{
                "deleteDimension": {
                    "range": {
                        "sheetId": 0,
                        "dimension": "COLUMNS",
                        "startIndex": 1,
                        "endIndex": 3,
                    }
                }
            }]
        }
        res = await provider.delete_spreadsheet(SHEETS_CREDS, "ssid123")
        assert res["deleted"] is True and res["http_status"] == 204
        assert drive.called


def _generate_service_account_key() -> dict:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()
    return {
        "type": "service_account",
        "client_email": "flowsmith-sheets@example.iam.gserviceaccount.com",
        "private_key": pem,
        "token_uri": "https://oauth2.googleapis.com/token",
    }


def test_google_sheets_service_account_credentials_and_token():
    sa = _generate_service_account_key()
    creds = {"service_account_json": json.dumps(sa)}

    async def run():
        with respx.mock:
            token_route = respx.post(SHEETS_TOKEN_URL).mock(
                return_value=httpx.Response(200, json={"access_token": "SA_TOKEN", "expires_in": 3600})
            )
            values_route = respx.get(
                "https://sheets.googleapis.com/v4/spreadsheets/ssid123/values/Sheet1!A1:B2"
            ).mock(return_value=httpx.Response(200, json={
                "range": "Sheet1!A1:B1", "values": [["ok", "yes"]],
            }))
            out = await GoogleSheetsProviderClient().read_values(
                creds, "ssid123", "Sheet1!A1:B2"
            )
            assert out["rows"][0]["values"] == ["ok", "yes"]
            assert token_route.called
            token_body = token_route.calls.last.request.content.decode()
            assert "grant_type=urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Ajwt-bearer" in token_body
            assert "assertion=" in token_body
            assert values_route.calls.last.request.headers["Authorization"] == "Bearer SA_TOKEN"

    asyncio.run(run())

    from app.credentials.registry import GoogleSheetsCredential

    parsed = GoogleSheetsCredential(service_account_json=json.dumps(sa))
    assert parsed.refresh_token == ""
    parsed_dict = GoogleSheetsCredential(service_account_json=sa)
    assert parsed_dict.service_account_json.strip().startswith("{")
    with pytest.raises(Exception):
        GoogleSheetsCredential()
    with pytest.raises(Exception):
        GoogleSheetsCredential(service_account_json="not-json")
    with pytest.raises(Exception):
        GoogleSheetsCredential(service_account_json=json.dumps({"client_email": "x@y.z"}))
    bad_uri = dict(sa, token_uri="https://evil.example/token")
    with pytest.raises(Exception):
        GoogleSheetsCredential(service_account_json=json.dumps(bad_uri))


def test_google_sheets_service_account_credential_api_and_live_test(client):
    from tests.test_api.conftest import auth_headers, register

    headers = auth_headers(register(client)["token"])
    bad = client.post(
        "/api/credentials",
        json={"name": "Bad SA", "type": "google_sheets", "data": {"service_account_json": "not-json"}},
        headers=headers,
    )
    assert bad.status_code >= 400

    sa = _generate_service_account_key()
    created = client.post(
        "/api/credentials",
        json={"name": "SA Sheets", "type": "google_sheets", "data": {"service_account_json": json.dumps(sa)}},
        headers=headers,
    )
    assert created.status_code in (200, 201), created.text
    assert "BEGIN PRIVATE KEY" not in created.text
    cred_id = created.json()["data"]["id"]

    with respx.mock:
        token_route = respx.post(SHEETS_TOKEN_URL).mock(
            return_value=httpx.Response(200, json={"access_token": "SA_API_TOKEN", "expires_in": 3600})
        )
        about_route = respx.get("https://www.googleapis.com/drive/v3/about").mock(
            return_value=httpx.Response(200, json={
                "user": {"emailAddress": "flowsmith-sheets@example.iam.gserviceaccount.com"},
            })
        )
        tested = client.post(f"/api/credentials/{cred_id}/test", headers=headers)
        assert tested.status_code == 200, tested.text
        data = tested.json()["data"]
        assert data["ok"] is True, data
        assert "Successfully connected to Google Sheets" in data["message"]
        assert token_route.called and about_route.called
        assert about_route.calls.last.request.headers["Authorization"] == "Bearer SA_API_TOKEN"
        assert "BEGIN PRIVATE KEY" not in tested.text


@pytest.mark.asyncio
async def test_google_sheets_trigger_event_and_column_watch_filters():
    from app.triggers.native_pollers_extra import GoogleSheetsPoller

    poller = GoogleSheetsPoller(options={
        "spreadsheet_id": "sheet-1",
        "range": "Sheet1!A1:C10",
        "key_column": 0,
        "event": "row_updated",
        "columns_to_watch": "C",
        "include_previous_values": True,
    })
    baseline = poller.parse_response(
        {"values": [
            ["id", "name", "status"],
            ["1", "Alpha", "open"],
            ["2", "Beta", "open"],
        ]},
        {"spreadsheet_id": "sheet-1"},
    )
    assert baseline.items == []
    values = baseline.next_cursor["snapshot"]
    assert all("values" in row for row in values)

    # Name-only edit is ignored because only column C is watched.
    ignored = poller.parse_response(
        {"values": [
            ["id", "name", "status"],
            ["1", "Alpha Renamed", "open"],
            ["2", "Beta", "open"],
        ]},
        baseline.next_cursor,
    )
    assert ignored.items == []
    assert ignored.metadata["updated"] == 0

    # Watched column change emits row_updated with previous_values.
    updated_norm = poller.parse_response(
        {"values": [
            ["id", "name", "status"],
            ["1", "Alpha Renamed", "closed"],
            ["2", "Beta", "open"],
            ["3", "Gamma", "open"],
        ]},
        baseline.next_cursor,
    )
    events = [(item["event"], item["key"]) for item in updated_norm.items]
    assert events == [("row_updated", "1")]
    assert updated_norm.items[0]["values"][2] == "closed"
    assert updated_norm.items[0]["previous_values"][2] == "open"
    assert updated_norm.metadata["added"] == 0
    assert updated_norm.metadata["deleted"] == 0

    any_poller = GoogleSheetsPoller(options={
        "spreadsheet_id": "sheet-1", "range": "Sheet1!A1:C10", "key_column": 0,
        "event": "row_added_or_updated",
    })
    added = any_poller.parse_response(
        {"values": [
            ["id", "name", "status"],
            ["1", "Alpha", "open"],
            ["2", "Beta", "open"],
            ["3", "Gamma", "open"],
        ]},
        baseline.next_cursor,
    )
    assert [item["event"] for item in added.items] == ["row_added"]


# ======================================================================
# HubSpot
# ======================================================================


@pytest.mark.asyncio
async def test_hubspot_search_filter_groups_sort_properties():
    with respx.mock:
        route = respx.post(
            "https://api.hubapi.com/crm/v3/objects/contacts/search"
        ).mock(return_value=httpx.Response(200, json={
            "results": [{"id": "1", "properties": {"email": "a@b.c"}}],
            "paging": {"next": {"after": "CURSOR"}},
        }))
        out = await HubSpotConnector().op_execute(
            "search",
            {
                "object_type": "contacts",
                "filter_groups": [{
                    "filters": [
                        {"property_name": "email", "operator": "EQ", "value": "a@b.c"},
                        {"property_name": "lastmodifieddate", "operator": "GTE", "value": "100"},
                    ]
                }],
                "sort_by": "lastmodifieddate",
                "sort_direction": "DESCENDING",
                "result_properties": ["email", "firstname"],
                "limit": 5,
            },
            context=HS_CTX,
        )
        body = json.loads(route.calls.last.request.content)
        assert body["filterGroups"] == [{
            "filters": [
                {"propertyName": "email", "operator": "EQ", "value": "a@b.c"},
                {"propertyName": "lastmodifieddate", "operator": "GTE", "value": "100"},
            ]
        }]
        assert body["sorts"] == [{"propertyName": "lastmodifieddate", "direction": "DESCENDING"}]
        assert body["properties"] == ["email", "firstname"]
        assert body["limit"] == 5
        assert out["filter_groups_count"] == 1
        assert out["records"][0]["id"] == "1"
        assert out["next_offset"] == "CURSOR"

        # HAS_PROPERTY does not send a value
        out2 = await HubSpotConnector().op_execute(
            "search",
            {
                "object_type": "contacts",
                "filter_groups": [{"filters": [
                    {"property_name": "email", "operator": "HAS_PROPERTY"},
                ]}],
            },
            context=HS_CTX,
        )
        body2 = json.loads(route.calls.last.request.content)
        assert body2["filterGroups"][0]["filters"] == [
            {"propertyName": "email", "operator": "HAS_PROPERTY"}
        ]
        assert out2["records"]


@pytest.mark.asyncio
async def test_hubspot_recent_and_engagement_and_list_ops():
    with respx.mock:
        search = respx.post(
            "https://api.hubapi.com/crm/v3/objects/contacts/search"
        ).mock(return_value=httpx.Response(200, json={
            "results": [{"id": "9", "properties": {"email": "recent@x.com"}}],
        }))
        out = await HubSpotConnector().op_execute(
            "recent",
            {"object_type": "contacts", "change_type": "updated", "since": 1700000000000, "limit": 3},
            context=HS_CTX,
        )
        body = json.loads(search.calls.last.request.content)
        assert body["filterGroups"][0]["filters"] == [{
            "propertyName": "lastmodifieddate", "operator": "GTE", "value": "1700000000000",
        }]
        assert body["sorts"] == [{"propertyName": "lastmodifieddate", "direction": "DESCENDING"}]
        assert out["success"] is True and out["records"][0]["id"] == "9"
        assert out["objects"][0]["id"] == "9" and out["count"] == 1

        out_created = await HubSpotConnector().op_execute(
            "recent",
            {"object_type": "contacts", "change_type": "created", "since": "2020-01-01T00:00:00Z"},
            context=HS_CTX,
        )
        created_body = json.loads(search.calls.last.request.content)
        assert created_body["filterGroups"][0]["filters"][0]["propertyName"] == "createdate"
        assert out_created["timestamp_field"] == "createdate"

        note_post = respx.post("https://api.hubapi.com/crm/v3/objects/notes").mock(
            return_value=httpx.Response(201, json={"id": "note-1", "properties": {}})
        )
        assoc = respx.put(
            "https://api.hubapi.com/crm/v4/objects/notes/note-1/associations/default/contacts/c-1"
        ).mock(return_value=httpx.Response(200, json={"status": "COMPLETE"}))
        out_eng = await HubSpotConnector().op_execute(
            "create_engagement",
            {
                "engagement_type": "note",
                "title": "Call follow-up",
                "body": "Left a voicemail",
                "timestamp": "2026-01-02T03:04:05Z",
                "to_object_type": "contacts",
                "to_record_id": "c-1",
            },
            context=HS_CTX,
        )
        note_body = json.loads(note_post.calls.last.request.content)
        assert note_body["properties"] == {
            "hs_timestamp": "2026-01-02T03:04:05Z",
            "hs_note_body": "Left a voicemail",
        }
        assert assoc.called
        assert out_eng["id"] == "note-1" and out_eng["associations"][0]["to_record_id"] == "c-1"

        task_post = respx.post("https://api.hubapi.com/crm/v3/objects/tasks").mock(
            return_value=httpx.Response(201, json={"id": "task-1", "properties": {}})
        )
        task_out = await HubSpotConnector().op_execute(
            "create_engagement",
            {"engagement_type": "task", "title": "TODO", "body": "Details", "engagement_status": "COMPLETED"},
            context=HS_CTX,
        )
        task_body = json.loads(task_post.calls.last.request.content)
        assert task_body["properties"]["hs_task_subject"] == "TODO"
        assert task_body["properties"]["hs_task_status"] == "COMPLETED"
        assert task_out["id"] == "task-1"

        add_route = respx.put(
            "https://api.hubapi.com/crm/v3/lists/42/memberships/add"
        ).mock(return_value=httpx.Response(200, json={
            "recordsIdsAdded": ["9"], "recordIdsRemoved": [], "recordsMissing": [],
        }))
        add_out = await HubSpotConnector().op_execute(
            "add_to_list", {"list_id": "42", "email": "a@b.c"}, context=HS_CTX
        )
        add_body = json.loads(add_route.calls.last.request.content)
        assert add_body == ["9"]
        assert add_out["success"] is True and add_out["list_id"] == "42"
        assert add_out["record_id"] == "9" and add_out["added"] == ["9"]

        remove_route = respx.put(
            "https://api.hubapi.com/crm/v3/lists/42/memberships/remove"
        ).mock(return_value=httpx.Response(200, json={
            "recordIdsAdded": [], "recordIdsRemoved": ["99"], "recordsMissing": [],
        }))
        remove_out = await HubSpotConnector().op_execute(
            "remove_from_list", {"list_id": "42", "record_id": "99"}, context=HS_CTX
        )
        remove_body = json.loads(remove_route.calls.last.request.content)
        assert remove_body == ["99"]
        assert remove_out["success"] is True and remove_out["removed"] == ["99"]

        with pytest.raises(ConnectorError):
            await HubSpotConnector().op_execute(
                "add_to_list", {"list_id": "not-numeric", "email": "a@b.c"}, context=HS_CTX
            )


@pytest.mark.asyncio
async def test_hubspot_contact_lists_and_scope_fix():
    from app.config import Settings
    from app.oauth_providers import HUBSPOT
    from app.connectors.option_sources import load_options

    settings = Settings()
    assert "crm.lists.read" in settings.hubspot_scopes.split()
    assert "crm.lists.write" in settings.hubspot_scopes.split()
    assert "crm.lists.read" in HUBSPOT.scopes(settings).split()
    assert "crm.lists.write" in HUBSPOT.scopes(settings).split()

    with respx.mock:
        route = respx.post("https://api.hubapi.com/crm/v3/lists/search").mock(
            return_value=httpx.Response(200, json={
                "lists": [
                    {"listId": "42", "name": "VIP Customers", "additionalProperties": {"hs_list_size": "5"}},
                    {"listId": "43", "name": "Newsletter", "additionalProperties": {"hs_list_size": "10"}},
                ]
            })
        )
        out = await HubSpotConnector().op_execute(
            "list_contact_lists", {}, context=HS_CTX
        )
        assert route.called
        assert route.calls.last.request.method == "POST"
        assert json.loads(route.calls.last.request.content) == {
            "objectTypeId": "0-1",
            "processingTypes": ["MANUAL", "SNAPSHOT", "DYNAMIC"],
        }
        assert out == {
            "lists": [
                {"id": "42", "name": "VIP Customers", "size": 5},
                {"id": "43", "name": "Newsletter", "size": 10},
            ],
            "count": 2,
            "success": True,
        }

    class _FakeConnector:
        async def op_execute(self, operation, payload, context):
            assert operation == "list_contact_lists"
            return {"lists": [{"id": "42", "name": "VIP Customers"}]}

    options = await load_options(
        connector_key="hubspot",
        field="list_id",
        connector=_FakeConnector(),
        credentials=HS_CREDS,
        depends={},
    )
    assert options == [{"label": "VIP Customers", "value": "42"}]


@pytest.mark.asyncio
async def test_hubspot_search_rejects_bad_operator():
    with pytest.raises(ConnectorError) as excinfo:
        await HubSpotProviderClient().search_records(
            HS_CREDS, "contacts",
            filter_groups=[{"filters": [{"property_name": "email", "operator": "BAD_OP", "value": "x"}]}],
        )
    assert "unsupported operator" in str(excinfo.value)


# ======================================================================
# Salesforce
# ======================================================================


class _FakeSalesforceProvider:
    def __init__(self):
        self.created = []
        self.queries = []

    async def create_record(self, creds, object_name, record, *, timeout=30.0):
        self.created.append((object_name, record))
        return {"id": "REC-1", "success": True}

    async def query(self, creds, soql, *, timeout=30.0, max_pages=10):
        self.queries.append(soql)
        return {"records": [{"Id": "001AAA"}], "totalSize": 1, "done": True, "nextRecordsUrl": None}


@pytest.mark.asyncio
async def test_salesforce_query_conditions_builder():
    conn = SalesforceConnector()
    fake = _FakeSalesforceProvider()
    conn._provider = fake
    out = await conn.op_execute(
        "query",
        {
            "resource": "Account",
            "operation": "query",
            "object_name": "Account",
            "query_mode": "conditions",
            "fields": "Id, Name",
            "conditions": [
                {"field": "Name", "operator": "CONTAINS", "value": "Acme"},
                {"field": "AnnualRevenue", "operator": ">=", "value": 100},
            ],
            "filter_logic": "AND",
            "order_by": "Name ASC",
            "limit": 5,
            "soql": "",
        },
        context=SF_CTX,
    )
    assert fake.queries == [
        "SELECT Id, Name FROM Account WHERE Name LIKE '%Acme%' AND AnnualRevenue >= 100 ORDER BY Name ASC LIMIT 5"
    ]
    assert out["output"]["records"] == [{"Id": "001AAA"}]

    # IN/NOT IN + OR logic
    await conn.op_execute(
        "query",
        {
            "resource": "Account", "operation": "query", "object_name": "Account",
            "query_mode": "conditions", "fields": "Id",
            "conditions": [
                {"field": "Industry", "operator": "IN", "value": "Tech, Finance"},
                {"field": "Name", "operator": "!=", "value": "O'Brien"},
            ],
            "filter_logic": "OR",
            "soql": "",
        },
        context=SF_CTX,
    )
    assert fake.queries[-1] == (
        "SELECT Id FROM Account WHERE Industry IN ('Tech', 'Finance') OR Name != 'O\\'Brien'"
    )

    with pytest.raises(ConnectorError):
        await conn.op_execute(
            "query",
            {
                "resource": "Account", "operation": "query", "object_name": "Account; DROP",
                "query_mode": "conditions", "conditions": [], "soql": "",
            },
            context=SF_CTX,
        )


@pytest.mark.asyncio
async def test_salesforce_convenience_operations():
    conn = SalesforceConnector()
    fake = _FakeSalesforceProvider()
    conn._provider = fake

    out = await conn.op_execute(
        "add_note",
        {"resource": "Account", "operation": "add_note", "parent_id": "001000000000001AAA", "title": "T", "body": "B"},
        context=SF_CTX,
    )
    assert out["output"]["id"] == "REC-1" and out["output"]["object_type"] == "Note"
    assert fake.created[-1] == ("Note", {"ParentId": "001000000000001AAA", "Title": "T", "Body": "B"})

    # Legacy record-fields shape still works
    await conn.op_execute(
        "add_note",
        {"resource": "Account", "operation": "add_note", "record": {"ParentId": "001000000000002AAA", "Title": "Old", "Body": "Legacy"}},
        context=SF_CTX,
    )
    assert fake.created[-1] == ("Note", {"ParentId": "001000000000002AAA", "Title": "Old", "Body": "Legacy"})

    out_comment = await conn.op_execute(
        "add_comment",
        {"resource": "Case", "operation": "add_comment", "parent_id": "500000000000001AAA", "comment_body": "Hello", "is_published": False},
        context=SF_CTX,
    )
    assert out_comment["output"]["object_type"] == "CaseComment"
    assert fake.created[-1] == ("CaseComment", {"ParentId": "500000000000001AAA", "CommentBody": "Hello", "IsPublished": False})

    out_campaign = await conn.op_execute(
        "add_to_campaign",
        {"resource": "Contact", "operation": "add_to_campaign", "campaign_id": "701000000000001AAA", "record_id": "003000000000001AAA", "status": "Sent"},
        context=SF_CTX,
    )
    assert out_campaign["output"]["member_field"] == "ContactId"
    assert fake.created[-1] == ("CampaignMember", {
        "CampaignId": "701000000000001AAA", "ContactId": "003000000000001AAA", "Status": "Sent",
    })

    out_lead_campaign = await conn.op_execute(
        "add_to_campaign",
        {"resource": "Lead", "operation": "add_to_campaign", "campaign_id": "701000000000001AAA", "record_id": "00Q000000000001AAA"},
        context=SF_CTX,
    )
    assert out_lead_campaign["output"]["member_field"] == "LeadId"
    assert fake.created[-1][1]["LeadId"] == "00Q000000000001AAA" and "ContactId" not in fake.created[-1][1]

    content = base64.b64encode(b"hello").decode()
    out_doc = await conn.op_execute(
        "upload_document",
        {
            "resource": "Document", "operation": "upload_document",
            "title": "Contract", "filename": "contract.txt",
            "content_base64": content, "parent_id": "001000000000001AAA",
            "description": "desc",
        },
        context=SF_CTX,
    )
    assert out_doc["output"]["id"] == "REC-1" and out_doc["output"]["object_type"] == "ContentVersion"
    assert fake.created[-1] == ("ContentVersion", {
        "Title": "Contract",
        "PathOnClient": "contract.txt",
        "VersionData": content,
        "FirstPublishLocationId": "001000000000001AAA",
        "Description": "desc",
    })

    with pytest.raises(ConnectorError) as excinfo:
        await conn.op_execute(
            "upload_document",
            {"resource": "Document", "operation": "upload_document", "title": "Bad", "filename": "bad.txt", "content_base64": "!!!not-base64"},
            context=SF_CTX,
        )
    assert "base64" in str(excinfo.value).lower()


@pytest.mark.asyncio
async def test_salesforce_poll_trigger_baseline_and_delta(monkeypatch):
    from app.providers.salesforce import SalesforceProviderClient
    from app.triggers.native_pollers_extra import SalesforcePollPoller

    calls = []

    async def fake_auth(self, creds, force=False):
        creds["access_token"] = "tok"
        self._instance_url = "https://example.my.salesforce.com"
        return "tok"

    async def fake_query(self, creds, soql, *, timeout=30.0, max_pages=10, headers=None):
        calls.append(soql)
        return {"records": [{
            "Id": "001ABC",
            "Name": "Acme",
            "LastModifiedDate": "2026-01-02T03:04:05.000+0000",
        }]}

    monkeypatch.setattr(SalesforceProviderClient, "authenticate", fake_auth)
    monkeypatch.setattr(SalesforceProviderClient, "query", fake_query)

    creds = {"refresh_token": "rt", "instance_url": "https://login.salesforce.com"}
    poller = SalesforcePollPoller(options={"object_name": "Account", "event_type": "updated"})
    baseline = await poller.fetch(creds, {})
    assert baseline.items == []
    assert baseline.next_cursor["last_checked"]
    assert calls == []

    delta = await poller.fetch(creds, baseline.next_cursor)
    assert len(calls) == 1
    assert "SELECT Id, Name, LastModifiedDate FROM Account" in calls[0]
    assert "LastModifiedDate >=" in calls[0] and "ORDER BY LastModifiedDate ASC" in calls[0]
    assert len(delta.items) == 1
    item = delta.items[0]
    assert item["id"] == "001ABC" and item["event"] == "updated"
    assert item["record"]["Name"] == "Acme"
    assert delta.metadata["event_type"] == "updated"
    assert delta.next_cursor["last_checked"] >= baseline.next_cursor["last_checked"]
    assert poller.dedupe_key(item) == "salesforce:Account:updated:001ABC:2026-01-02T03:04:05.000+0000"

    created_poller = SalesforcePollPoller(options={"object_name": "Task", "event_type": "created", "fields": "Id, Subject"})
    created_base = await created_poller.fetch(creds, {})
    created_delta = await created_poller.fetch(creds, created_base.next_cursor)
    assert "SELECT Id, Subject FROM Task" in calls[-1]
    assert "CreatedDate >=" in calls[-1]
    assert created_delta.items[0]["event"] == "created"

    with pytest.raises(Exception):
        SalesforcePollPoller(options={"object_name": "Account; DROP"}).parse_response({})


def test_trigger_nodes_expose_provider_option_sources(client):
    from tests.test_api.conftest import auth_headers, register

    headers = auth_headers(register(client)["token"])
    resp = client.get("/api/nodes/google_sheets_trigger/parameters", headers=headers)
    assert resp.status_code == 200, resp.text
    fields = {f["name"]: f for f in resp.json()["data"]["fields"]}
    assert fields["spreadsheet_id"]["options_source"]["searchable"] is True
    assert fields["spreadsheet_id"]["options_source"]["allow_custom"] is True
    assert fields["range"]["options_source"]["depends_on"] == ["spreadsheet_id"]

    resp = client.get("/api/nodes/salesforce_poll_trigger/parameters", headers=headers)
    assert resp.status_code == 200, resp.text
    fields = {f["name"]: f for f in resp.json()["data"]["fields"]}
    assert fields["object_name"]["options_source"]["searchable"] is True
    assert fields["event_type"]["type"] == "select"

    resp = client.get("/api/nodes/hubspot/parameters", headers=headers)
    assert resp.status_code == 200, resp.text
    fields = {f["name"]: f for f in resp.json()["data"]["fields"]}
    assert fields["list_id"]["options_source"]["searchable"] is True
    assert fields["list_id"]["options_source"]["placeholder"] == "Search HubSpot lists"
