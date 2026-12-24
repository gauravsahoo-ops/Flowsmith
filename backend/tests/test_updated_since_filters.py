from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.connectors import ConnectorError
from app.connectors.dynamics_crm_connector import DynamicsCrmConnector
from app.connectors.hubspot_connector import HubSpotConnector
from app.connectors.salesforce_connector import SalesforceConnector
from app.connectors.time_filters import (
    EPOCH,
    epoch_ms,
    parse_updated_since,
    utc_iso,
)


def test_parse_updated_since_formats_and_epoch_fallback():
    assert parse_updated_since(None) == EPOCH
    assert parse_updated_since("") == EPOCH
    assert parse_updated_since("   ") == EPOCH
    assert utc_iso(parse_updated_since(None)) == "1970-01-01T00:00:00Z"

    fixed = datetime(2026, 12, 21, 10, 0, 0, tzinfo=UTC)
    assert utc_iso(parse_updated_since("10m", now=fixed)) == "2026-12-21T09:50:00Z"
    assert utc_iso(parse_updated_since("2h", now=fixed)) == "2026-12-21T08:00:00Z"
    assert utc_iso(parse_updated_since("1d", now=fixed)) == "2026-12-20T10:00:00Z"
    assert utc_iso(parse_updated_since("last 10 minutes", now=fixed)) == "2026-12-21T09:50:00Z"
    assert utc_iso(parse_updated_since("15 mins ago", now=fixed)) == "2026-12-21T09:45:00Z"
    assert utc_iso(parse_updated_since("1 week", now=fixed)) == "2026-12-14T10:00:00Z"
    assert utc_iso(parse_updated_since("2026-12-21T12:00:00+02:00")) == "2026-12-21T10:00:00Z"
    assert utc_iso(parse_updated_since("2026-12-21T10:00:00Z")) == "2026-12-21T10:00:00Z"
    assert epoch_ms(parse_updated_since(1_797_847_200_000)) == 1_797_847_200_000

    for invalid in ("not-a-date", float("nan"), float("inf"), "1e100000"):
        with pytest.raises(ValueError):
            parse_updated_since(invalid)


class _FakeSalesforceProvider:
    def __init__(self) -> None:
        self.queries: list[str] = []

    async def query(self, creds, soql, *, timeout=30.0, max_pages=10):
        self.queries.append(soql)
        return {"records": [], "totalSize": 0, "done": True, "nextRecordsUrl": None}


@pytest.mark.asyncio
async def test_salesforce_query_updated_since_filters_existing_where():
    connector = SalesforceConnector()
    fake = _FakeSalesforceProvider()
    connector._provider = fake
    ctx = {"credentials": {"salesforce": {"access_token": "tok"}}}

    out = await connector.op_execute(
        "query",
        {
            "resource": "Account",
            "operation": "query",
            "object_name": "Contact",
            "soql": "SELECT Id, Name FROM Contact WHERE Name = 'Acme' ORDER BY Name LIMIT 5",
            "updated_since": "2026-12-21T10:00:00Z",
        },
        ctx,
    )
    assert fake.queries[-1] == (
        "SELECT Id, Name FROM Contact WHERE (Name = 'Acme') "
        "AND LastModifiedDate >= 2026-12-21T10:00:00Z ORDER BY Name LIMIT 5"
    )
    assert out["output"]["updated_since"] == "2026-12-21T10:00:00Z"

    await connector.op_execute(
        "query",
        {
            "resource": "Account",
            "operation": "query",
            "object_name": "Contact",
            "soql": "SELECT Id FROM Contact",
            "updated_since": None,
        },
        ctx,
    )
    assert fake.queries[-1] == (
        "SELECT Id FROM Contact WHERE LastModifiedDate >= 1970-01-01T00:00:00Z"
    )

    await connector.op_execute(
        "query",
        {
            "resource": "Account",
            "operation": "query",
            "object_name": "Contact",
            "soql": "SELECT Id FROM Contact",
        },
        ctx,
    )
    assert fake.queries[-1] == "SELECT Id FROM Contact"

    await connector.op_execute(
        "query",
        {
            "resource": "Account",
            "operation": "query",
            "object_name": "Account",
            "soql": (
                "SELECT Id, COUNT(Id) FROM Account WITH USER_MODE "
                "WHERE Name = 'A GROUP BY B' GROUP BY Name HAVING COUNT(Id) > 1"
            ),
            "updated_since": "2026-12-21T10:00:00Z",
        },
        ctx,
    )
    assert fake.queries[-1] == (
        "SELECT Id, COUNT(Id) FROM Account WITH USER_MODE "
        "WHERE (Name = 'A GROUP BY B') AND LastModifiedDate >= 2026-12-21T10:00:00Z "
        "GROUP BY Name HAVING COUNT(Id) > 1"
    )


class _FakeHubSpotProvider:
    def __init__(self) -> None:
        self.search_calls: list[dict[str, Any]] = []
        self.list_calls: list[dict[str, Any]] = []

    async def search_records(self, creds, object_type, search_field="", search_value=None, timeout=30.0, **kwargs):
        self.search_calls.append({"object_type": object_type, **kwargs})
        return {
            "object_type": object_type,
            "records": [{"id": "1"}],
            "pages_fetched": 1,
            "has_more": False,
            "next_offset": None,
        }

    async def list_records(self, creds, object_type, **kwargs):
        self.list_calls.append({"object_type": object_type, **kwargs})
        return {
            "object_type": object_type,
            "records": [{"id": "all"}],
            "count": 1,
            "pages_fetched": 1,
            "has_more": False,
            "next_cursor": None,
        }


@pytest.mark.asyncio
async def test_hubspot_list_updated_since_uses_search_filter_and_null_uses_epoch():
    connector = HubSpotConnector()
    fake = _FakeHubSpotProvider()
    connector._provider = fake
    ctx = {"credentials": {"hubspot": {"access_token": "tok"}}}

    out = await connector.op_execute(
        "list",
        {
            "object_type": "contacts",
            "updated_since": "2026-12-21T10:00:00Z",
            "limit": 50,
        },
        ctx,
    )
    expected_ms = str(epoch_ms(parse_updated_since("2026-12-21T10:00:00Z")))
    assert fake.search_calls[-1]["filter_groups"] == [{
        "filters": [{
            "propertyName": "lastmodifieddate",
            "operator": "GTE",
            "value": expected_ms,
        }]
    }]
    assert fake.search_calls[-1]["sorts"] == [
        {"propertyName": "lastmodifieddate", "direction": "DESCENDING"}
    ]
    assert out["records"] == [{"id": "1"}]
    assert out["updated_since"] == "2026-12-21T10:00:00Z"

    await connector.op_execute(
        "list",
        {"object_type": "contacts", "updated_since": None, "limit": 50},
        ctx,
    )
    assert fake.search_calls[-1]["filter_groups"][0]["filters"][0]["value"] == "0"

    out_all = await connector.op_execute(
        "list",
        {"object_type": "contacts", "limit": 50},
        ctx,
    )
    assert out_all["records"] == [{"id": "all"}]
    assert fake.list_calls

    # HubSpot's search API exposes hs_lastmodifieddate for companies/deals,
    # while contacts use lastmodifieddate. Using the contact clock on a company
    # search returns HTTP 400. Recent-updated search must match the object.
    out_company = await connector.op_execute(
        "list",
        {
            "object_type": "companies",
            "updated_since": "2026-12-21T10:00:00Z",
            "limit": 50,
        },
        ctx,
    )
    assert fake.search_calls[-1]["filter_groups"] == [{
        "filters": [{
            "propertyName": "hs_lastmodifieddate",
            "operator": "GTE",
            "value": expected_ms,
        }]
    }]
    assert fake.search_calls[-1]["sorts"] == [
        {"propertyName": "hs_lastmodifieddate", "direction": "DESCENDING"}
    ]
    assert out_company["records"] == [{"id": "1"}]

    await connector.op_execute(
        "recent",
        {
            "object_type": "deals",
            "change_type": "updated",
            "since": "2026-12-21T10:00:00Z",
            "limit": 10,
        },
        ctx,
    )
    assert fake.search_calls[-1]["filter_groups"][0]["filters"][0]["propertyName"] == "hs_lastmodifieddate"
    assert fake.search_calls[-1]["sorts"][0]["propertyName"] == "hs_lastmodifieddate"

    await connector.op_execute(
        "recent",
        {
            "object_type": "contacts",
            "change_type": "updated",
            "since": "2026-12-21T10:00:00Z",
            "limit": 10,
        },
        ctx,
    )
    assert fake.search_calls[-1]["filter_groups"][0]["filters"][0]["propertyName"] == "lastmodifieddate"
    assert fake.search_calls[-1]["sorts"][0]["propertyName"] == "lastmodifieddate"


class _FakeDynamicsProvider:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def query_paged(self, creds, entity_set, **kwargs):
        self.calls.append({"entity_set": entity_set, **kwargs})
        return {
            "records": [{"contactid": "1"}],
            "count": 1,
            "pages_fetched": 1,
            "next_link": None,
            "has_more": False,
        }


@pytest.mark.asyncio
async def test_dynamics_query_updated_since_adds_modifiedon_filter():
    connector = DynamicsCrmConnector()
    fake = _FakeDynamicsProvider()
    connector._provider = fake
    ctx = {"credentials": {"dynamics_crm": {"access_token": "tok"}}}

    out = await connector.op_execute(
        "query",
        {
            "entity": "contacts",
            "filter": "statecode eq 0",
            "updated_since": "2026-12-21T10:00:00Z",
        },
        ctx,
    )
    assert fake.calls[-1]["filter_expr"] == (
        "(statecode eq 0) and modifiedon ge 2026-12-21T10:00:00Z"
    )
    assert out["updated_since"] == "2026-12-21T10:00:00Z"

    await connector.op_execute(
        "query",
        {"entity": "contacts", "updated_since": None},
        ctx,
    )
    assert fake.calls[-1]["filter_expr"] == "modifiedon ge 1970-01-01T00:00:00Z"

    await connector.op_execute(
        "query",
        {"entity": "contacts"},
        ctx,
    )
    assert fake.calls[-1]["filter_expr"] == ""

    fetch_xml = "<fetch><entity name='contact'><attribute name='fullname'/></entity></fetch>"
    await connector.op_execute(
        "query",
        {
            "entity": "contacts",
            "fetch_xml": fetch_xml,
            "updated_since": "2026-12-21T10:00:00Z",
        },
        ctx,
    )
    modified_fetch = fake.calls[-1]["fetch_xml"]
    assert "modifiedon" in modified_fetch
    assert 'value="2026-12-21T10:00:00Z"' in modified_fetch


@pytest.mark.asyncio
async def test_invalid_updated_since_raises_bad_request():
    connector = SalesforceConnector()
    connector._provider = _FakeSalesforceProvider()
    with pytest.raises(ConnectorError) as exc:
        await connector.op_execute(
            "query",
            {
                "resource": "Account",
                "operation": "query",
                "object_name": "Contact",
                "soql": "SELECT Id FROM Contact",
                "updated_since": "garbage",
            },
            {"credentials": {"salesforce": {"access_token": "tok"}}},
        )
    assert exc.value.code == "CONNECTOR_BAD_REQUEST"
