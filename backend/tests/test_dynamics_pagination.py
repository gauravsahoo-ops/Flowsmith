"""Microsoft Dynamics 365 connector: @odata.nextLink paging and resume.

Dataverse pages with an opaque `@odata.nextLink` that points back at the
instance that produced it. These tests pin three things that are easy to get
wrong and silent when they break:

  * the link is followed only while the caller asked for every page,
  * the absolute link is reduced to a path before the HTTP layer re-prefixes
    the instance URL (otherwise the two concatenate into an invalid URL),
  * a run can resume from a link it handed back earlier.

Every assertion is backed by a request captured from the mock transport.
"""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from app.connectors import ConnectorError, ConnectorErrorCode
from app.connectors.dynamics_crm_connector import DynamicsCrmConnector

INSTANCE = "https://org.crm.dynamics.com"
API = f"{INSTANCE}/api/data/v9.2"

# access_token + a future expires_at short-circuits token minting, so the mock
# transport below only ever sees the Dataverse calls themselves.
CREDS = {
    "instance_url": INSTANCE,
    "access_token": "tok-0000",
    "expires_at": 4102444800.0,  # 2100-01-01
}
CTX = {"credentials": {"dynamics_crm": CREDS}}


def _page(records, *, next_after=None):
    body: dict = {"value": records}
    if next_after:
        body["@odata.nextLink"] = f"{API}/contacts?$skiptoken={next_after}"
    return httpx.Response(200, json=body)


@pytest.fixture()
def connector():
    return DynamicsCrmConnector()


@pytest.mark.asyncio
async def test_single_page_does_not_emit_a_cursor(connector):
    with respx.mock:
        route = respx.get(f"{API}/contacts").mock(return_value=_page([{"contactid": "a"}]))

        out = await connector.op_execute("query", {"entity": "contacts"}, context=CTX)

        assert route.call_count == 1
        # The absolute instance URL was NOT double-prefixed onto the path.
        assert str(route.calls.last.request.url).startswith(f"{API}/contacts")

        assert out["count"] == 1
        assert out["records"] == [{"contactid": "a"}]
        assert out["has_more"] is False
        assert out["next_link"] is None


@pytest.mark.asyncio
async def test_next_link_is_followed_across_pages(connector):
    with respx.mock:
        route = respx.get(url__regex=r".*/api/data/v9\.2/contacts.*").mock(
            side_effect=[
                _page([{"contactid": "a"}], next_after="PAGE2"),
                _page([{"contactid": "b"}], next_after="PAGE3"),
                _page([{"contactid": "c"}]),
            ]
        )

        out = await connector.op_execute("query", {"entity": "contacts"}, context=CTX)

        assert route.call_count == 3

        # Every requested URL is a well-formed path on the instance, never a
        # scheme-relative or doubled host.
        urls = [str(c.request.url) for c in route.calls]
        assert all(u.startswith(f"{INSTANCE}/api/data/v9.2/contacts") for u in urls), urls
        assert "$skiptoken=PAGE2" in urls[1]
        assert "$skiptoken=PAGE3" in urls[2]

        assert out["records"] == [{"contactid": "a"}, {"contactid": "b"}, {"contactid": "c"}]
        assert out["count"] == 3
        assert out["pages_fetched"] == 3
        assert out["has_more"] is False
        assert out["next_link"] is None


@pytest.mark.asyncio
async def test_single_page_stops_even_when_more_exist(connector):
    """return_all=False fetches one page and hands back the cursor."""
    with respx.mock:
        route = respx.get(f"{API}/contacts").mock(
            return_value=_page([{"contactid": "a"}], next_after="PAGE2")
        )

        out = await connector.op_execute(
            "query", {"entity": "contacts", "return_all": False}, context=CTX
        )

        assert route.call_count == 1
        assert out["has_more"] is True
        assert out["next_link"].endswith("$skiptoken=PAGE2")
        assert out["pages_fetched"] == 1
        assert out["records"] == [{"contactid": "a"}]


@pytest.mark.asyncio
async def test_resume_from_handed_back_cursor(connector):
    """An 'after' cursor skips straight to that page without replaying page 1."""
    with respx.mock:
        route = respx.get(url__regex=r".*").mock(return_value=_page([{"contactid": "z"}]))

        out = await connector.op_execute(
            "query",
            {"entity": "contacts", "return_all": False, "after": f"{API}/contacts?$skiptoken=RESUME"},
            context=CTX,
        )

        assert route.call_count == 1
        requested = str(route.calls.last.request.url)
        # Resume URL is not doubled onto the instance URL.
        assert requested.count(INSTANCE) == 1
        assert "$skiptoken=RESUME" in requested
        assert out["records"] == [{"contactid": "z"}]


@pytest.mark.asyncio
async def test_max_pages_is_a_hard_stop(connector):
    """A cursor that always points onward must not spin forever."""

    def endless(*_args, **_kwargs):
        return _page([{"contactid": "x"}], next_after="ALWAYS")

    with respx.mock:
        route = respx.get(url__regex=r".*/contacts.*").mock(side_effect=endless)

        out = await connector.op_execute(
            "query", {"entity": "contacts", "max_pages": 3}, context=CTX
        )

        assert route.call_count == 3
        assert out["pages_fetched"] == 3
        assert out["has_more"] is True
        assert out["next_link"].endswith("$skiptoken=ALWAYS")


@pytest.mark.asyncio
async def test_fetchxml_is_accepted_under_both_spellings(connector):
    """The published schema names it `fetchXml`; the model attribute is snake_case."""
    fetch = "<fetch top='5'><entity name='contact'/></fetch>"

    with respx.mock:
        # fetchXml queries are requested verbatim against the entity set.
        route = respx.get(url__regex=r".*contacts\?fetchXml=.*").mock(
            return_value=_page([{"contactid": "f"}])
        )

        camel = await connector.op_execute(
            "query", {"entity": "contacts", "fetchXml": fetch}, context=CTX
        )
        snake = await connector.op_execute(
            "query", {"entity": "contacts", "fetch_xml": fetch}, context=CTX
        )

        assert route.call_count == 2, "both spellings must reach the provider"
        assert camel["records"] == [{"contactid": "f"}]
        assert snake["records"] == [{"contactid": "f"}]
        # The raw FetchXML made it into the query string rather than being dropped.
        assert "fetchXml=" in str(route.calls.last.request.url)


@pytest.mark.asyncio
async def test_page_size_is_sent_as_maxpagesize_prefer_header(connector):
    with respx.mock:
        route = respx.get(f"{API}/accounts").mock(return_value=_page([]))

        await connector.op_execute(
            "query",
            {
                "entity": "accounts",
                "top": 400,
                "page_size": 250,
                "return_all": False,
            },
            context=CTX,
        )

    request = route.calls.last.request
    assert request.headers.get("prefer") == "odata.maxpagesize=250"
    assert "$top" not in request.url.params


@pytest.mark.asyncio
async def test_missing_credentials_raises_before_any_request(connector):
    with respx.mock:
        route = respx.get(url__regex=r".*").mock(return_value=_page([]))

        with pytest.raises(ConnectorError) as exc:
            await connector.op_execute("query", {"entity": "contacts"}, context={})

        assert exc.value.code == ConnectorErrorCode.NOT_CONFIGURED.value
        assert route.call_count == 0


@pytest.mark.asyncio
async def test_upsert_by_record_id_uses_guid_patch_without_if_match(connector):
    guid = "11111111-2222-3333-4444-555555555555"
    with respx.mock:
        route = respx.patch(f"{INSTANCE}/api/data/v9.2/accounts({guid})").mock(
            return_value=httpx.Response(204)
        )
        out = await connector.op_execute(
            "upsert",
            {"entity": "accounts", "record_id": guid, "data": {"name": "Upserted"}},
            context=CTX,
        )

    assert route.call_count == 1
    request = route.calls.last.request
    assert request.method == "PATCH"
    assert "if-match" not in {k.lower() for k in request.headers}
    assert out["id"] == guid
    assert out["upserted"] is True


@pytest.mark.asyncio
async def test_upsert_requires_guid_or_alternate_key(connector):
    with respx.mock:
        route = respx.patch(url__regex=r".*").mock(return_value=httpx.Response(204))
        with pytest.raises(ConnectorError) as exc:
            await connector.op_execute(
                "upsert", {"entity": "accounts", "data": {"name": "Missing key"}}, context=CTX
            )
        assert exc.value.code == ConnectorErrorCode.VALIDATION_ERROR.value
        assert route.call_count == 0


@pytest.mark.asyncio
async def test_describe_entity_accepts_entity_set_and_uses_required_level(connector):
    with respx.mock:
        route = respx.get(
            url__regex=r".*/EntityDefinitions\(LogicalName='contact'\)/Attributes.*"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "LogicalName": "lastname",
                            "DisplayName": {"UserLocalizedLabel": {"Label": "Last Name"}},
                            "AttributeType": "String",
                            "RequiredLevel": {"Value": "ApplicationRequired"},
                            "IsValidForCreate": True,
                            "IsValidForUpdate": True,
                        },
                        {
                            "LogicalName": "description",
                            "DisplayName": {"UserLocalizedLabel": {"Label": "Description"}},
                            "AttributeType": "Memo",
                            "RequiredLevel": {"Value": "Recommended"},
                            "IsValidForCreate": True,
                            "IsValidForUpdate": True,
                        },
                    ]
                },
            )
        )
        out = await connector.op_execute(
            "describe_entity", {"entity": "contacts"}, context=CTX
        )

    assert route.call_count == 1
    assert out["entity"] == "contact"
    assert out["count"] == 2
    by_name = {f["name"]: f for f in out["fields"]}
    assert by_name["lastname"]["required"] is True
    assert by_name["description"]["required"] is False


@pytest.mark.asyncio
async def test_execute_action_forwards_payload_field(connector):
    with respx.mock:
        route = respx.post(f"{API}/SampleAction").mock(
            return_value=httpx.Response(200, json={"ok": True})
        )
        out = await connector.op_execute(
            "execute_action",
            {"action_name": "SampleAction", "payload": {"record": "abc"}},
            context=CTX,
        )

    assert out == {"ok": True}
    assert route.call_count == 1
    body = json.loads(route.calls.last.request.content.decode("utf-8"))
    assert body == {"record": "abc"}


@pytest.mark.asyncio
async def test_dynamics_crm_is_production_certified_with_fresh_evidence():
    from app.connectors import get_registry, register_builtin_connectors
    from app.integrations.catalog.certification_state_machine import (
        CertificationState,
        compute_schema_hash,
        get_certification_summary,
    )

    register_builtin_connectors()
    definition = get_registry().get_definition("dynamics_crm")
    summary = get_certification_summary()
    row = next(c for c in summary["connectors"] if c["connector"] == "dynamics_crm")
    assert row["certification"] == CertificationState.PRODUCTION_CERTIFIED.value
    assert row["availability"] == "PASSED"
    assert row["schema_hash"] == compute_schema_hash(definition)
    assert row["operations"] == {
        "implemented": 11,
        "contract_validated": 11,
        "live_validated": 11,
    }
    assert row["evidence_timestamp"]
    assert row["expires_at"]
    assert row["is_stale"] is False
    assert row["is_expired"] is False


@pytest.mark.asyncio
async def test_provider_error_is_translated_not_swallowed(connector):
    with respx.mock:
        respx.get(f"{API}/contacts").mock(
            return_value=httpx.Response(
                403,
                json={"error": {"message": "You do not have the required privilege."}},
            )
        )

        with pytest.raises(ConnectorError) as exc:
            await connector.op_execute("query", {"entity": "contacts"}, context=CTX)

        assert exc.value.code == ConnectorErrorCode.AUTH_FAILED.value
        assert "required privilege" in str(exc.value)


@pytest.mark.asyncio
async def test_custom_logical_entity_resolves_to_real_entity_set(connector):
    """Custom table logical names can pluralize irregularly in Dataverse.

    Example: logicalName ``new_leads`` lives at entity set ``new_leadses``.
    The connector must resolve it via metadata after the guess 404s.
    """
    with respx.mock:
        guessed = respx.get(f"{API}/new_leads").mock(
            return_value=httpx.Response(
                404,
                json={"error": {"code": "0x80060888", "message": "Resource not found for the segment 'new_leads'."}},
            )
        )
        lookup = respx.get(url__regex=r".*/EntityDefinitions\?.*").mock(
            return_value=httpx.Response(
                200,
                json={"value": [{"LogicalName": "new_leads", "EntitySetName": "new_leadses"}]},
            )
        )
        resolved = respx.get(f"{API}/new_leadses").mock(
            return_value=_page([{"new_leadsid": "lead-1", "new_address": "Pune"}])
        )

        out = await connector.op_execute(
            "query",
            {"entity": "new_leads", "top": 1, "return_all": False},
            context=CTX,
        )

    assert guessed.call_count == 1
    assert lookup.call_count == 1
    assert resolved.call_count == 1
    assert out["entity"] == "new_leadses"
    assert out["records"] == [{"new_leadsid": "lead-1", "new_address": "Pune"}]


@pytest.mark.asyncio
async def test_describe_entity_resolves_custom_entity_set_name(connector):
    """The field-mapping metadata call accepts an entity set name too."""
    with respx.mock:
        missing = respx.get(
            url__regex=r".*/EntityDefinitions\(LogicalName='new_leadses'\)/Attributes.*"
        ).mock(
            return_value=httpx.Response(
                404,
                json={"error": {"message": "Entity With Id = LogicalName='new_leadses' does not exist."}},
            )
        )
        lookup = respx.get(url__regex=r".*/EntityDefinitions\?.*").mock(
            return_value=httpx.Response(
                200,
                json={"value": [{"LogicalName": "new_leads", "EntitySetName": "new_leadses"}]},
            )
        )
        attrs = respx.get(
            url__regex=r".*/EntityDefinitions\(LogicalName='new_leads'\)/Attributes.*"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "LogicalName": "new_address",
                            "DisplayName": {"UserLocalizedLabel": {"Label": "Address"}},
                            "AttributeType": "String",
                            "RequiredLevel": {"Value": "None"},
                            "IsValidForCreate": True,
                            "IsValidForUpdate": True,
                        }
                    ]
                },
            )
        )

        out = await connector.op_execute(
            "describe_entity", {"entity": "new_leadses"}, context=CTX
        )

    assert missing.call_count == 1
    assert lookup.call_count == 1
    assert attrs.call_count == 1
    assert out["entity"] == "new_leads"
    assert out["fields"][0]["name"] == "new_address"


@pytest.mark.asyncio
async def test_search_uses_entity_specific_fields_and_escapes_quotes(connector):
    from urllib.parse import unquote_plus

    with respx.mock:
        task_route = respx.get(url__regex=r".*/api/data/v9\.2/tasks.*").mock(
            return_value=_page([])
        )
        user_route = respx.get(url__regex=r".*/api/data/v9\.2/systemusers.*").mock(
            return_value=_page([])
        )

        await connector.op_execute(
            "search", {"entity": "tasks", "query": "O'Brien follow-up"}, context=CTX
        )
        await connector.op_execute(
            "search", {"entity": "systemusers", "query": "admin"}, context=CTX
        )

    task_url = unquote_plus(str(task_route.calls.last.request.url))
    assert "contains(subject" in task_url
    assert "contains(description" in task_url
    assert "O''Brien follow-up" in task_url
    assert "contains(name" not in task_url
    user_url = unquote_plus(str(user_route.calls.last.request.url))
    assert "internalemailaddress" in user_url
    assert "emailaddress1" not in user_url


@pytest.mark.asyncio
async def test_search_requires_term_and_ignores_stale_fetchxml(connector):
    from urllib.parse import unquote

    with respx.mock:
        route = respx.get(url__regex=r".*/api/data/v9\.2/accounts.*").mock(
            return_value=_page([])
        )
        out = await connector.op_execute(
            "search",
            {
                "entity": "accounts",
                "query": "Contoso",
                "fetch_xml": "<fetch><entity name='account'/></fetch>",
            },
            context=CTX,
        )
        assert out["count"] == 0
        decoded = unquote(str(route.calls.last.request.url))
        assert "fetchXml=" not in decoded
        assert "contains(name" in decoded

    with pytest.raises(ConnectorError) as exc:
        await connector.op_execute("search", {"entity": "accounts"}, context=CTX)
    assert exc.value.code == ConnectorErrorCode.BAD_REQUEST.value


@pytest.mark.asyncio
async def test_fetchxml_resume_uses_after_cursor(connector):
    after = f"{API}/accounts?fetchXml=OLD&$skiptoken=RESUME"
    with respx.mock:
        route = respx.get(url__regex=r".*/api/data/v9\.2/accounts.*").mock(
            return_value=_page([{"accountid": "a"}])
        )
        out = await connector._provider.query_paged(
            CREDS,
            "accounts",
            fetch_xml="<fetch><entity name='account'/></fetch>",
            after=after,
            return_all=False,
        )
    requested = str(route.calls.last.request.url)
    assert "$skiptoken=RESUME" in requested
    assert "fetchXml=OLD" in requested
    assert out["records"] == [{"accountid": "a"}]


@pytest.mark.asyncio
async def test_timeout_is_forwarded_and_legacy_timeout_alias_works(connector):
    captured = {}

    class FakeProvider:
        async def query_paged(self, creds, entity_set, **kwargs):
            captured.update(kwargs)
            return {"records": [], "count": 0, "pages_fetched": 1, "next_link": None, "has_more": False}

        async def get_record(self, creds, entity_set, record_id, **kwargs):
            captured.update(kwargs)
            return {"contactid": record_id}

    connector._provider = FakeProvider()
    await connector.op_execute(
        "query", {"entity": "contacts", "timeout": 12}, context=CTX
    )
    assert captured["timeout"] == 12.0
    await connector.op_execute(
        "query",
        {"entity": "contacts", "timeout_seconds": 17, "timeout": 12},
        context=CTX,
    )
    assert captured["timeout"] == 17.0
    await connector.op_execute(
        "get",
        {"entity": "contacts", "record_id": "11111111-2222-3333-4444-555555555555", "timeout": 9},
        context=CTX,
    )
    assert captured["timeout"] == 9.0


@pytest.mark.asyncio
async def test_create_data_accepts_json_string_and_excludes_framework_fields(connector):
    captured = []

    class FakeProvider:
        async def create_record(self, creds, entity_set, data, **kwargs):
            captured.append(data)
            return {"id": "1"}

    connector._provider = FakeProvider()
    await connector.op_execute(
        "create",
        {
            "entity": "accounts",
            "data": '{"name": "JSON string"}',
            "resource": "Contact",
            "timeout": 20,
        },
        context=CTX,
    )
    assert captured[-1] == {"name": "JSON string"}

    await connector.op_execute(
        "create",
        {"entity": "accounts", "name": "Flat column", "resource": "Contact", "timeout": 20},
        context=CTX,
    )
    assert captured[-1] == {"name": "Flat column"}

    await connector.op_execute(
        "create",
        {"entity": "accounts", "data": "", "resource": "Contact", "timeout": 20},
        context=CTX,
    )
    assert captured[-1] == {}


@pytest.mark.asyncio
async def test_provider_5xx_is_marked_retryable_unavailable(connector):
    with respx.mock:
        respx.get(f"{API}/contacts").mock(
            return_value=httpx.Response(
                503,
                json={"error": {"message": "Dataverse temporarily unavailable"}},
            )
        )
        with pytest.raises(ConnectorError) as exc:
            await connector.op_execute("query", {"entity": "contacts"}, context=CTX)
    assert exc.value.code == ConnectorErrorCode.UNAVAILABLE.value
    assert exc.value.retryable is True


def test_entity_normalization_handles_irregular_standard_names():
    from app.providers.dynamics_crm import (
        normalize_entity_logical_name,
        normalize_entity_set,
    )

    assert normalize_entity_set("fax") == "faxes"
    assert normalize_entity_set("address") == "addresses"
    assert normalize_entity_set("faxes") == "faxes"
    assert normalize_entity_logical_name("faxes") == "fax"
    assert normalize_entity_logical_name("addresses") == "address"


@pytest.mark.asyncio
async def test_insecure_instance_url_is_rejected(connector):
    with pytest.raises(ConnectorError) as exc:
        await connector.op_execute(
            "query",
            {"entity": "contacts"},
            context={"credentials": {"dynamics_crm": {"instance_url": "http://org.crm.dynamics.com", "access_token": "tok"}}},
        )
    assert exc.value.code == ConnectorErrorCode.NOT_CONFIGURED.value
