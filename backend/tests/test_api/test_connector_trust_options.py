"""Connector trust card and provider-backed option metadata tests."""

from __future__ import annotations

import pytest

from tests.test_api.conftest import auth_headers, register


def _headers(client):
    return auth_headers(register(client)["token"])


def test_node_catalog_marks_provider_backed_fields(client):
    headers = _headers(client)
    resp = client.get("/api/nodes", headers=headers)
    assert resp.status_code == 200, resp.text
    nodes = resp.json()["data"]
    sheets = next((n for n in nodes if n.get("type") == "google_sheets"), None)
    assert sheets is not None
    field = next(f for f in sheets["fields"] if f["name"] == "spreadsheet_id")
    assert field["title"] == "Spreadsheet"
    assert field["options_source"]["searchable"] is True
    assert field["options_source"]["allow_custom"] is True
    assert (
        field["options_source"]["empty_message"]
        == "No spreadsheets found. Paste a spreadsheet ID to use a shared sheet."
    )
    range_field = next(f for f in sheets["fields"] if f["name"] == "range")
    assert range_field["options_source"]["depends_on"] == ["spreadsheet_id"]
    assert range_field["options_source"]["searchable"] is True
    mailchimp = next((n for n in nodes if n.get("type") == "mailchimp"), None)
    assert mailchimp is not None
    list_field = next(f for f in mailchimp["fields"] if f["name"] == "list_id")
    assert list_field["options_source"]["placeholder"] == "Search audiences"
    campaign_field = next(f for f in mailchimp["fields"] if f["name"] == "campaign_id")
    assert campaign_field["options_source"]["searchable"] is True
    category_field = next(f for f in mailchimp["fields"] if f["name"] == "category_id")
    assert category_field["options_source"]["depends_on"] == ["list_id"]
    meta = next((n for n in nodes if n.get("type") == "meta_ads"), None)
    assert meta is not None
    page_field = next(f for f in meta["fields"] if f["name"] == "page_id")
    assert page_field["options_source"]["searchable"] is True
    hubspot = next((n for n in nodes if n.get("type") == "hubspot"), None)
    assert hubspot is not None
    for name in ("object_type", "search_field", "property_names", "unique_field"):
        field = next(f for f in hubspot["fields"] if f["name"] == name)
        assert field["options_source"]["searchable"] is True
    search_field = next(f for f in hubspot["fields"] if f["name"] == "search_field")
    assert search_field["options_source"]["depends_on"] == ["object_type"]
    analytics = next((n for n in nodes if n.get("type") == "google_analytics"), None)
    assert analytics is not None
    property_field = next(
        f for f in analytics["fields"] if f["name"] == "property_id"
    )
    assert property_field["options_source"]["searchable"] is True
    assert property_field["options_source"]["allow_custom"] is True
    for name in ("metrics", "dimensions"):
        field = next(f for f in analytics["fields"] if f["name"] == name)
        assert field["options_source"]["depends_on"] == ["property_id"]
        assert field["options_source"]["searchable"] is True


@pytest.mark.asyncio
async def test_mailchimp_option_sources_list_campaigns_and_categories():
    from app.connectors.option_sources import load_options

    class FakeConnector:
        async def op_execute(self, operation, payload, context):
            if operation == "list_campaigns":
                return {
                    "campaigns": [
                        {
                            "id": "CAMP1",
                            "settings": {
                                "title": "December newsletter",
                                "subject_line": "News",
                            },
                        }
                    ]
                }
            if operation == "list_interest_categories":
                assert payload == {"list_id": "L1", "limit": 100}
                return {"categories": [{"id": "CAT1", "title": "Topics"}]}
            raise AssertionError(operation)

    options = await load_options(
        connector_key="mailchimp",
        field="campaign_id",
        connector=FakeConnector(),
        credentials={"api_key": "k-us1"},
        depends={},
    )
    assert options == [{"label": "December newsletter", "value": "CAMP1"}]

    categories = await load_options(
        connector_key="mailchimp",
        field="category_id",
        connector=FakeConnector(),
        credentials={"api_key": "k-us1"},
        depends={"list_id": "L1"},
    )
    assert categories == [{"label": "Topics", "value": "CAT1"}]

    assert await load_options(
        connector_key="mailchimp",
        field="category_id",
        connector=FakeConnector(),
        credentials={"api_key": "k-us1"},
        depends={},
    ) == []


@pytest.mark.asyncio
async def test_google_analytics_option_sources_list_properties_and_metadata():
    from app.connectors.option_sources import load_options

    class FakeConnector:
        async def list_properties(self, credentials):
            assert credentials == {"refresh_token": "rt"}
            return [
                {
                    "property_id": "123456789",
                    "display_name": "FlowSmith Website",
                    "account_display_name": "IDS Logic",
                },
                {
                    "property_id": "987654321",
                    "display_name": "Docs Demo",
                    "account_display_name": "IDS Logic",
                },
            ]

        async def op_execute(self, operation, payload, context):
            assert operation == "get_metadata"
            assert payload == {"params": {"property_id": "123456789"}}
            return {
                "success": True,
                "data": {
                    "dimensions": [
                        {
                            "apiName": "date",
                            "uiName": "Date",
                            "description": "The date of the event.",
                        },
                        {
                            "apiName": "country",
                            "uiName": "Country",
                            "description": "The country of the user.",
                        },
                    ],
                    "metrics": [
                        {
                            "apiName": "activeUsers",
                            "uiName": "Active users",
                            "description": "Users who visited.",
                        },
                        {
                            "apiName": "sessions",
                            "uiName": "Sessions",
                            "description": "Sessions started.",
                        },
                    ],
                },
            }

    connector = FakeConnector()
    credentials = {"refresh_token": "rt"}
    properties = await load_options(
        connector_key="google_analytics",
        field="property_id",
        connector=connector,
        credentials=credentials,
        depends={},
    )
    assert properties == [
        {
            "label": "FlowSmith Website (123456789)",
            "value": "123456789",
            "description": "GA4 account: IDS Logic",
        },
        {
            "label": "Docs Demo (987654321)",
            "value": "987654321",
            "description": "GA4 account: IDS Logic",
        },
    ]

    metrics = await load_options(
        connector_key="google_analytics",
        field="metrics",
        connector=connector,
        credentials=credentials,
        depends={"property_id": "123456789"},
    )
    assert metrics == [
        {
            "label": "Active users",
            "value": "activeUsers",
            "description": "Users who visited.",
        },
        {
            "label": "Sessions",
            "value": "sessions",
            "description": "Sessions started.",
        },
    ]

    dimensions = await load_options(
        connector_key="google_analytics",
        field="dimensions",
        connector=connector,
        credentials=credentials,
        depends={"property_id": "123456789"},
    )
    assert dimensions == [
        {
            "label": "Country",
            "value": "country",
            "description": "The country of the user.",
        },
        {
            "label": "Date",
            "value": "date",
            "description": "The date of the event.",
        },
    ]

    assert await load_options(
        connector_key="google_analytics",
        field="metrics",
        connector=connector,
        credentials=credentials,
        depends={},
    ) == []


@pytest.mark.asyncio
async def test_hubspot_option_sources_discover_properties():
    from app.connectors.option_sources import load_options

    class FakeConnector:
        async def op_execute(self, operation, payload, context):
            assert operation == "get_properties"
            assert payload == {"object_type": "contacts"}
            return {
                "properties": [
                    {"name": "email", "label": "Email"},
                    {"name": "lifecyclestage", "label": "Lifecycle Stage"},
                ]
            }

    expected = [
        {"label": "Email", "value": "email"},
        {"label": "Lifecycle Stage", "value": "lifecyclestage"},
    ]
    for field in ("search_field", "property_names", "unique_field"):
        options = await load_options(
            connector_key="hubspot",
            field=field,
            connector=FakeConnector(),
            credentials={"private_token": "pat-test"},
            depends={"object_type": "contacts"},
        )
        assert options == expected


@pytest.mark.asyncio
async def test_google_sheets_spreadsheet_options_use_provider():
    from app.connectors.option_sources import load_options

    class _Response:
        def json(self):
            return {"files": [{"id": "sheet123", "name": "Emma's sheet"}]}

    class _Provider:
        async def authorized_request(self, **kwargs):
            assert kwargs["method"] == "GET"
            assert kwargs["url"].endswith("/drive/v3/files")
            assert kwargs["creds"] == {"refresh_token": "rt"}
            return _Response()

    class _Connector:
        _provider = _Provider()

    options = await load_options(
        connector_key="google_sheets",
        field="spreadsheet_id",
        connector=_Connector(),
        credentials={"refresh_token": "rt"},
        depends={},
    )
    assert options == [{"label": "Emma's sheet", "value": "sheet123"}]


@pytest.mark.asyncio
async def test_google_sheets_spreadsheet_options_follow_all_drive_pages():
    from app.connectors.option_sources import load_options

    calls = []

    class _Response:
        def __init__(self, payload):
            self.payload = payload

        def json(self):
            return self.payload

    class _Provider:
        async def authorized_request(self, **kwargs):
            calls.append(kwargs)
            if kwargs["params"].get("pageToken") == "PAGE2":
                return _Response({"files": [{"id": "sheet2", "name": "Second sheet"}]})
            return _Response({
                "files": [{"id": "sheet1", "name": "First sheet"}],
                "nextPageToken": "PAGE2",
            })

    class _Connector:
        _provider = _Provider()

    options = await load_options(
        connector_key="google_sheets",
        field="spreadsheet_id",
        connector=_Connector(),
        credentials={"refresh_token": "rt"},
        depends={},
    )
    assert options == [
        {"label": "First sheet", "value": "sheet1"},
        {"label": "Second sheet", "value": "sheet2"},
    ]
    assert len(calls) == 2
    assert "pageToken" not in calls[0]["params"]
    assert calls[0]["params"]["fields"].startswith("nextPageToken")
    assert calls[0]["params"]["includeItemsFromAllDrives"] == "true"
    assert calls[0]["params"]["supportsAllDrives"] == "true"
    assert calls[1]["params"]["pageToken"] == "PAGE2"


@pytest.mark.asyncio
async def test_google_sheets_range_options_use_normalized_get_info():
    from app.connectors.option_sources import load_options

    class _Connector:
        async def op_execute(self, operation, payload, context):
            assert operation == "get_info"
            assert payload == {"spreadsheet_id": "sheet123"}
            return {
                "spreadsheet_id": "sheet123",
                "sheets": [
                    {"sheet_id": 0, "title": "Sheet1", "index": 0},
                    {"sheet_id": 42, "title": "CertData", "index": 1},
                ],
                "sheet_count": 2,
            }

    options = await load_options(
        connector_key="google_sheets",
        field="range",
        connector=_Connector(),
        credentials={"refresh_token": "rt"},
        depends={"spreadsheet_id": "sheet123"},
    )
    assert options == [
        {"label": "Sheet1", "value": "Sheet1"},
        {"label": "CertData", "value": "CertData"},
    ]


def test_google_sheets_scopes_include_drive_picker_and_app_file_access():
    from app.config import Settings

    scopes = Settings.model_fields["google_sheets_scopes"].default.split()
    assert "https://www.googleapis.com/auth/spreadsheets" in scopes
    assert "https://www.googleapis.com/auth/drive.metadata.readonly" in scopes
    assert "https://www.googleapis.com/auth/drive.file" in scopes


def test_connector_trust_is_factual_and_available(client):
    headers = _headers(client)
    resp = client.get("/api/connectors/google_sheets/trust", headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["connector"] == "google_sheets"
    assert data["operations"] >= 6
    assert data["certification"]["state"] in {
        "STATIC_VALIDATED",
        "MOCK_VALIDATED",
        "CONTRACT_VALIDATED",
        "LIVE_API_VALIDATED",
        "PRODUCTION_CERTIFIED",
    }
    assert "No production certification" in data["claim"]
    assert data["credential_types"]
    assert data["credential_types"][0]["required"]


def test_options_endpoint_requires_an_accessible_credential(client):
    headers = _headers(client)
    resp = client.get(
        "/api/connectors/google_sheets/options/spreadsheet_id",
        headers=headers,
    )
    assert resp.status_code == 404
    assert "credential" in resp.text.lower()


def test_object_field_schema_rejects_non_crm_connectors(client):
    headers = _headers(client)
    resp = client.get(
        "/api/connectors/google_sheets/objects/anything/fields",
        headers=headers,
    )
    assert resp.status_code == 400


def test_connector_versions_surface_artifacts_and_executability(client):
    from app.db import get_session
    from app.models import ConnectorVersionArtifact

    headers = _headers(client)
    db = get_session()
    try:
        db.add(
            ConnectorVersionArtifact(
                id="cva_test_history",
                connector_key="hubspot",
                version="0.9.0",
                implementation="builtin",
                definition_json={"connector_key": "hubspot", "connector_version": "0.9.0"},
                source_json=None,
            )
        )
        db.commit()
    finally:
        db.close()
    resp = client.get("/api/connectors/hubspot/versions", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()["data"]
    assert body["active"]
    version = next(v for v in body["versions"] if v["version"] == "0.9.0")
    assert version["executable"] is False
    assert version["has_source"] is False

