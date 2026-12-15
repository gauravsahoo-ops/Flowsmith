"""MVP1 golden-workflow mock tests.

These are offline end-to-end checks for the three MVP1 lead-to-revenue
recipes. They exercise the real connector classes with provider/HTTP calls
mocked, and prove the data mapping and idempotency pattern before live
credentials are introduced.

Recipes:
1. Meta Lead Ads -> HubSpot contact
2. Google Sheets -> Salesforce Lead upsert
3. Salesforce -> Mailchimp audience member

No live credentials, no vendor network calls.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

from app.connectors.google_sheets_connector import GoogleSheetsConnector
from app.connectors.hubspot_connector import HubSpotConnector
from app.connectors.mailchimp_connector import MailchimpConnector
from app.connectors.salesforce_connector import SalesforceConnector
from app.connectors.vendor_rest_batch34 import build_batch34_connectors


class FakeResponse:
    def __init__(self, status_code: int = 200, payload: dict | list | None = None) -> None:
        self.status_code = status_code
        self._payload = payload if payload is not None else {"ok": True}
        self.text = json.dumps(self._payload)
        self.headers = {"content-type": "application/json"}

    def json(self):
        return self._payload


def _meta_connector():
    for connector, _definition in build_batch34_connectors():
        if connector.spec.key == "meta_ads":
            return connector
    raise AssertionError("meta_ads connector missing")


def _meta_lead_payload() -> dict:
    return {
        "object": "page",
        "entry": [
            {
                "id": "page-1",
                "time": 1790000000,
                "changes": [
                    {
                        "field": "leadgen",
                        "value": {
                            "ad_id": "ad-1",
                            "form_id": "form-1",
                            "leadgen_id": "lead-1",
                            "created_time": 1790000000,
                            "page_id": "page-1",
                            "adgroup_id": "adgroup-1",
                        },
                    }
                ],
            }
        ],
    }


def _extract_meta_leads(payload: dict) -> list[dict]:
    """Mirror of the documented Code-node extraction."""
    found: list[dict] = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            if change.get("field") != "leadgen":
                continue
            value = change.get("value") or {}
            found.append(
                {
                    "leadgen_id": str(value.get("leadgen_id") or ""),
                    "form_id": str(value.get("form_id") or ""),
                    "page_id": str(value.get("page_id") or entry.get("id") or ""),
                    "ad_id": str(value.get("ad_id") or ""),
                    "created_time": value.get("created_time"),
                }
            )
    return found


def _flatten_field_data(field_data: list[dict]) -> dict:
    fields: dict[str, str] = {}
    for item in field_data:
        values = item.get("values") or []
        fields[str(item.get("name") or "")] = str(values[0]) if values else ""
    return fields


@pytest.mark.asyncio
async def test_meta_lead_to_hubspot_once() -> None:
    """Meta lead -> HubSpot contact, with leadgen replay suppressed."""
    lead = {
        "id": "lead-1",
        "form_id": "form-1",
        "created_time": "2026-12-14T10:00:00+0000",
        "field_data": [
            {"name": "email", "values": ["alice@example.com"]},
            {"name": "first_name", "values": ["Alice"]},
            {"name": "last_name", "values": ["Example"]},
            {"name": "company_name", "values": ["Example Co"]},
            {"name": "phone_number", "values": ["+441234567890"]},
        ],
    }
    meta = _meta_connector()
    client = AsyncMock()
    client.request.return_value = FakeResponse(200, lead)

    with patch("app.connectors.oauth2_rest.get_safe_http_client", return_value=client):
        fetched = await meta.op_execute(
            "get_lead",
            {"params": {"lead_id": "lead-1"}},
            {
                "credentials": {
                    "meta_ads": {
                        "app_id": "app",
                        "app_secret": "secret",
                        "access_token": "page-token",
                        "expires_at": "9999999999",
                        "static_token": "true",
                    }
                }
            },
        )

    assert fetched["success"] is True
    assert fetched["data"]["id"] == "lead-1"

    events = _extract_meta_leads(_meta_lead_payload())
    assert events == [
        {
            "leadgen_id": "lead-1",
            "form_id": "form-1",
            "page_id": "page-1",
            "ad_id": "ad-1",
            "created_time": 1790000000,
        }
    ]

    fields = _flatten_field_data(fetched["data"]["field_data"])
    properties = {
        "email": fields["email"],
        "firstname": fields["first_name"],
        "lastname": fields["last_name"],
        "company": fields["company_name"],
        "phone": fields["phone_number"],
    }

    hubspot = HubSpotConnector()
    hubspot._provider.create_record = AsyncMock(
        return_value={"id": "hs-1", "record": {"id": "hs-1"}, "success": True}
    )

    seen: set[str] = set()
    for _ in range(2):
        if events[0]["leadgen_id"] in seen:
            continue
        result = await hubspot.op_execute(
            "create",
            {"object_type": "contacts", "properties": properties},
            {"credentials": {"hubspot": {"private_token": "test-token"}}},
        )
        assert result["id"] == "hs-1"
        seen.add(events[0]["leadgen_id"])

    assert hubspot._provider.create_record.await_count == 1
    _creds, object_type, sent_properties = hubspot._provider.create_record.await_args.args
    assert object_type == "contacts"
    assert sent_properties["email"] == "alice@example.com"
    assert sent_properties["firstname"] == "Alice"


@pytest.mark.asyncio
async def test_sheets_row_to_salesforce_upsert_once() -> None:
    """Google Sheets row -> Salesforce Lead upsert, replay-safe by email."""
    sheets = GoogleSheetsConnector()
    sheets._provider.read_values = AsyncMock(
        return_value={
            "rows": [
                ["email", "first_name", "last_name", "company"],
                ["bob@example.com", "Bob", "Builder", "Build Co"],
            ],
            "count": 2,
            "range": "Leads!A1:D2",
        }
    )
    read = await sheets.op_execute(
        "read",
        {"spreadsheet_id": "sheet-1", "range": "Leads!A1:D2"},
        {"credentials": {"google_sheets": {"refresh_token": "test-refresh"}}},
    )
    assert read["count"] == 2

    header = read["rows"][0]
    row = read["rows"][1]
    record = dict(zip(header, row))

    salesforce = SalesforceConnector()
    salesforce._provider.upsert_record = AsyncMock(
        return_value={"id": "00Q-1", "created": True}
    )
    payload = {
        "object_name": "Lead",
        "external_id_field": "Email",
        "external_id": record["email"],
        "record": {
            "FirstName": record["first_name"],
            "LastName": record["last_name"],
            "Email": record["email"],
            "Company": record["company"],
            "LeadSource": "Google Sheets",
        },
    }

    seen: set[str] = set()
    for _ in range(2):
        if record["email"] in seen:
            continue
        result = await salesforce.op_execute(
            "upsert",
            payload,
            {
                "credentials": {
                    "salesforce": {
                        "instance_url": "https://example.my.salesforce.com",
                        "access_token": "test-token",
                    }
                }
            },
        )
        assert result["success"] is True
        assert result["output"]["id"] == "00Q-1"
        seen.add(record["email"])

    assert salesforce._provider.upsert_record.await_count == 1
    _creds, object_name, external_field, external_id, sent = (
        salesforce._provider.upsert_record.await_args.args
    )
    assert object_name == "Lead"
    assert external_field == "Email"
    assert external_id == "bob@example.com"
    assert sent["Company"] == "Build Co"


@pytest.mark.asyncio
async def test_salesforce_contact_to_mailchimp_once() -> None:
    """Salesforce contact query -> Mailchimp member, replay-safe by email."""
    salesforce = SalesforceConnector()
    salesforce._provider.query = AsyncMock(
        return_value={
            "records": [
                {
                    "Id": "003-1",
                    "Email": "carol@example.com",
                    "FirstName": "Carol",
                    "LastName": "Customer",
                }
            ],
            "done": True,
        }
    )
    queried = await salesforce.op_execute(
        "query",
        {"query": "SELECT Id, Email, FirstName, LastName FROM Contact LIMIT 1"},
        {
            "credentials": {
                "salesforce": {
                    "instance_url": "https://example.my.salesforce.com",
                    "access_token": "test-token",
                }
            }
        },
    )
    assert queried["success"] is True
    contact = queried["output"]["records"][0]

    mailchimp = MailchimpConnector()
    mailchimp._provider.add_member = AsyncMock(
        return_value={"id": "member-1", "email_address": contact["Email"], "status": "subscribed"}
    )

    seen: set[str] = set()
    for _ in range(2):
        if contact["Email"] in seen:
            continue
        result = await mailchimp.op_execute(
            "add_member",
            {
                "list_id": "list-1",
                "email": contact["Email"],
                "status": "subscribed",
            },
            {"credentials": {"mailchimp": {"api_key": "test-us1"}}},
        )
        assert result["id"] == "member-1"
        seen.add(contact["Email"])

    assert mailchimp._provider.add_member.await_count == 1
    _creds, list_id, email, status = mailchimp._provider.add_member.await_args.args
    assert list_id == "list-1"
    assert email == "carol@example.com"
    assert status == "subscribed"
