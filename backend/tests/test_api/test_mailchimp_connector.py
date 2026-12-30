"""Mailchimp connector tests.

Proves: Basic-auth + datacenter shaping (parsed from key suffix),
audience/member shapes, success:false mapping, 429 retryable.
"""

from __future__ import annotations

import asyncio

import pytest

from app.connectors import ConnectorError, ConnectorErrorCode, get_registry, register_builtin_connectors
from tests.test_api._connector_fakes import json_response, patch_provider_http

MODULE = ["app.providers.mailchimp"]
CREDS = {"api_key": "abc123-us21"}


@pytest.fixture(autouse=True)
def _connectors():
    registry = get_registry()
    registry.initialize()
    register_builtin_connectors()


def test_add_member_posts_shape():
    patcher, fake = patch_provider_http(MODULE, [
        json_response(200, {"id": "MEM1", "email_address": "a@x.com", "status": "subscribed"}),
    ])
    try:
        from app.providers.mailchimp import MailchimpProviderClient

        out = asyncio.new_event_loop().run_until_complete(
            MailchimpProviderClient().add_member(CREDS, "AUD1", "a@x.com")
        )
    finally:
        patcher.stop()

    assert out["id"] == "MEM1"
    method, url, kwargs = fake.calls[0]
    assert method == "POST"
    assert url == "https://us21.api.mailchimp.com/3.0/lists/AUD1/members"
    assert kwargs["headers"]["Authorization"].startswith("Basic ")
    assert kwargs["json"] == {"email_address": "a@x.com", "status": "subscribed"}


def test_add_member_posts_merge_fields_and_cleans_blanks():
    patcher, fake = patch_provider_http(MODULE, [
        json_response(200, {"id": "MEM2", "email_address": "ada@x.com", "status": "subscribed"}),
    ])
    try:
        from app.providers.mailchimp import MailchimpProviderClient

        out = asyncio.new_event_loop().run_until_complete(
            MailchimpProviderClient().add_member(
                CREDS,
                "AUD1",
                "ada@x.com",
                merge_fields={
                    "FNAME": "Ada",
                    "LNAME": "   ",
                    "COMPANY": "Analytical Engines",
                    "ADDRESS": {"addr1": "1 Main St", "city": "London", "zip": " ", "country": "UK"},
                },
            )
        )
    finally:
        patcher.stop()

    assert out["id"] == "MEM2"
    method, _url, kwargs = fake.calls[0]
    assert method == "POST"
    assert kwargs["json"] == {
        "email_address": "ada@x.com",
        "status": "subscribed",
        "merge_fields": {
            "FNAME": "Ada",
            "COMPANY": "Analytical Engines",
            "ADDRESS": {"addr1": "1 Main St", "city": "London", "country": "UK"},
        },
    }


def test_list_merge_fields_gets_audience_merge_fields():
    patcher, fake = patch_provider_http(MODULE, [
        json_response(200, {
            "merge_fields": [
                {"merge_id": 1, "tag": "FNAME", "name": "First Name", "type": "text"},
            ],
        }),
    ])
    try:
        from app.providers.mailchimp import MailchimpProviderClient

        out = asyncio.new_event_loop().run_until_complete(
            MailchimpProviderClient().list_merge_fields(CREDS, "AUD1")
        )
    finally:
        patcher.stop()

    assert out["merge_fields"][0]["tag"] == "FNAME"
    method, url, kwargs = fake.calls[0]
    assert method == "GET"
    assert url == "https://us21.api.mailchimp.com/3.0/lists/AUD1/merge-fields"
    assert kwargs["headers"]["Authorization"].startswith("Basic ")
    assert kwargs["params"] == {"count": 1000}


def test_merge_fields_discovery_endpoint_normalizes_mailchimp_fields(client):
    from tests.test_api.conftest import auth_headers, register

    headers = auth_headers(register(client)["token"])
    cred_resp = client.post(
        "/api/credentials",
        json={"name": "Mailchimp", "type": "mailchimp", "data": CREDS},
        headers=headers,
    )
    assert cred_resp.status_code == 201, cred_resp.text
    credential_id = cred_resp.json()["data"]["id"]

    patcher, fake = patch_provider_http(MODULE, [
        json_response(200, {
            "merge_fields": [
                {
                    "merge_id": 1,
                    "tag": "FNAME",
                    "name": "First Name",
                    "type": "text",
                    "required": False,
                    "help_text": "Subscriber first name",
                },
                {
                    "merge_id": 3,
                    "tag": "ADDRESS",
                    "name": "Address",
                    "type": "address",
                    "required": True,
                    "options": {"default_country": 164},
                },
                {
                    "merge_id": 4,
                    "tag": "BIRTHDAY",
                    "name": "Birthday",
                    "type": "birthday",
                    "options": {"date_format": "MM/DD"},
                },
                {
                    "merge_id": 5,
                    "tag": "FAVORITE_COLOR",
                    "name": "Favorite color",
                    "type": "radio",
                    "options": [{"label": "Red", "value": "red"}],
                },
            ],
        }),
    ])
    try:
        resp = client.get(
            f"/api/connectors/mailchimp/objects/AUD1/fields?credential_id={credential_id}",
            headers=headers,
        )
    finally:
        patcher.stop()

    assert resp.status_code == 200, resp.text
    payload = resp.json()["data"]
    assert payload["connector"] == "mailchimp"
    assert payload["object"] == "AUD1"
    fields = {row["name"]: row for row in payload["fields"]}
    assert set(fields) == {"FNAME", "ADDRESS", "BIRTHDAY", "FAVORITE_COLOR"}
    assert fields["FNAME"]["label"] == "First Name"
    assert fields["FNAME"]["type"] == "text"
    assert fields["FNAME"]["description"] == "Subscriber first name"
    assert fields["FNAME"]["required"] is False
    assert fields["ADDRESS"]["type"] == "address"
    assert fields["ADDRESS"]["required"] is True
    assert fields["ADDRESS"]["description"] == ""
    assert fields["BIRTHDAY"]["description"] == "Date format: MM/DD"
    assert fields["FAVORITE_COLOR"]["options"] == [{"label": "Red", "value": "red"}]
    method, url, kwargs = fake.calls[0]
    assert method == "GET"
    assert url == "https://us21.api.mailchimp.com/3.0/lists/AUD1/merge-fields"
    assert kwargs["params"] == {"count": 1000}


def test_merge_fields_discovery_endpoint_rejects_unsupported_connector(client):
    from tests.test_api.conftest import auth_headers, register

    headers = auth_headers(register(client)["token"])
    resp = client.get(
        "/api/connectors/slack/objects/AUD1/fields",
        headers=headers,
    )
    assert resp.status_code == 400


def test_datacenter_override_wins():
    patcher, fake = patch_provider_http(MODULE, [
        json_response(200, {"lists": []}),
    ])
    try:
        from app.providers.mailchimp import MailchimpProviderClient

        asyncio.new_event_loop().run_until_complete(
            MailchimpProviderClient().list_lists({"api_key": "k", "datacenter": "us7"})
        )
    finally:
        patcher.stop()

    _, url, _ = fake.calls[0]
    assert url.startswith("https://us7.api.mailchimp.com/3.0/lists")


def test_success_false_maps_to_bad_request():
    patcher, _fake = patch_provider_http(MODULE, [
        json_response(404, {"title": "Resource Not Found", "detail": "The requested list was not found."}),
    ])
    try:
        from app.providers.mailchimp import MailchimpProviderClient

        async def go():
            await MailchimpProviderClient().get_list(CREDS, "NOPE")

        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(go())
            raise AssertionError("404 should have raised")
        except ConnectorError as exc:
            assert exc.code in (ConnectorErrorCode.NOT_FOUND, ConnectorErrorCode.NOT_FOUND.value)
        finally:
            loop.close()
    finally:
        patcher.stop()


def test_rate_limited_is_retryable():
    patcher, _fake = patch_provider_http(MODULE, [
        json_response(429, {"title": "Too Many Requests"}),
    ])
    try:
        from app.providers.mailchimp import MailchimpProviderClient

        async def go():
            await MailchimpProviderClient().list_lists(CREDS)

        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(go())
            raise AssertionError("429 should have raised")
        except ConnectorError as exc:
            assert exc.retryable is True
        finally:
            loop.close()
    finally:
        patcher.stop()


def test_test_connection_reports_account():
    patcher, _fake = patch_provider_http(MODULE, [
        json_response(200, {"account_id": "ACC1", "account_name": "Acme"}),
    ])
    try:
        from app.providers.mailchimp import MailchimpProviderClient

        out = asyncio.new_event_loop().run_until_complete(
            MailchimpProviderClient().test_connection(CREDS)
        )
    finally:
        patcher.stop()

    assert out == {"ok": True, "message": "Connected (account ACC1)."}


@pytest.mark.asyncio
async def test_mailchimp_offset_pagination_and_merge_field_update(monkeypatch):
    from app.connectors.mailchimp_connector import MailchimpConnector
    from app.providers.mailchimp import MailchimpProviderClient

    calls = []

    async def fake_request(creds, method, path, what, **kwargs):
        calls.append((method, path, kwargs))
        return {}

    client = MailchimpProviderClient()
    monkeypatch.setattr(client, "_request", fake_request)
    creds = {"api_key": "k-us1"}

    await client.list_members(creds, "L1", limit=2, status="subscribed", offset=3)
    assert calls[-1][0] == "GET"
    assert calls[-1][1] == "/lists/L1/members"
    assert calls[-1][2]["params"] == {"count": 2, "offset": 3, "status": "subscribed"}

    connector = MailchimpConnector()
    connector._provider = client
    ctx = {"credentials": {"mailchimp": creds}}
    await connector.op_execute("list_members", {"list_id": "L1", "limit": 2, "offset": 4}, ctx)
    assert calls[-1][2]["params"] == {"count": 2, "offset": 4}

    await connector.op_execute(
        "add_member",
        {
            "list_id": "L1",
            "email": "ada@example.com",
            "merge_fields": {"FNAME": "Ada", "LNAME": "Lovelace"},
        },
        ctx,
    )
    assert calls[-1][0] == "POST"
    assert calls[-1][1] == "/lists/L1/members"
    assert calls[-1][2]["body"] == {
        "email_address": "ada@example.com",
        "status": "subscribed",
        "merge_fields": {"FNAME": "Ada", "LNAME": "Lovelace"},
    }

    await connector.op_execute(
        "add_member",
        {"list_id": "L1", "email": "blank@example.com", "merge_fields": ""},
        ctx,
    )
    assert calls[-1][0] == "POST"
    assert calls[-1][2]["body"] == {
        "email_address": "blank@example.com",
        "status": "subscribed",
    }

    await connector.op_execute(
        "update_member",
        {"list_id": "L1", "email": "ada@example.com", "merge_fields": {"FNAME": "Ada", "LNAME": "Lovelace"}},
        ctx,
    )
    assert calls[-1][0] == "PATCH"
    assert calls[-1][2]["body"] == {"merge_fields": {"FNAME": "Ada", "LNAME": "Lovelace"}}

    await connector.op_execute(
        "update_member",
        {"list_id": "L1", "email": "ada@example.com", "status": "unsubscribed"},
        ctx,
    )
    assert calls[-1][2]["body"] == {"status": "unsubscribed"}

    out = await connector.list_merge_fields("L1", ctx)
    assert isinstance(out, dict)
    assert calls[-1][0] == "GET"
    assert calls[-1][1] == "/lists/L1/merge-fields"
    assert calls[-1][2]["params"] == {"count": 1000}

    try:
        await connector.list_merge_fields("", ctx)
        raise AssertionError("missing list_id should have raised")
    except ConnectorError as exc:
        assert exc.code in (ConnectorErrorCode.BAD_REQUEST, ConnectorErrorCode.BAD_REQUEST.value)


def test_mailchimp_is_production_certified_with_fresh_live_evidence():
    from app.integrations.catalog.certification_state_machine import (
        compute_schema_hash,
        get_certification_summary,
    )

    summary = get_certification_summary()
    row = next(c for c in summary["connectors"] if c["connector"] == "mailchimp")
    assert row["certification"] == "PRODUCTION_CERTIFIED"
    assert row["availability"] == "PASSED"
    assert row["schema_hash"] == compute_schema_hash(get_registry().get_definition("mailchimp"))
    assert row["operations"] == {
        "implemented": 18,
        "contract_validated": 18,
        "live_validated": 18,
    }
    assert row["evidence_timestamp"]
    assert row["expires_at"]
    assert row["is_stale"] is False
    assert row["is_expired"] is False


def test_connector_dispatch_and_discovery():
    import pytest as _pytest

    from app.connectors.mailchimp_connector import MailchimpConnector

    assert get_registry().get("mailchimp") is not None
    conn = MailchimpConnector()
    with _pytest.raises(ConnectorError):
        asyncio.new_event_loop().run_until_complete(
            conn.op_execute("get_list", {"list_id": "L1"},
                            {"credentials": {"mailchimp": {}}})
        )
    assert asyncio.new_event_loop().run_until_complete(
        conn.op_list())["output"]["operations"] == [
        "list_campaigns", "create_campaign", "get_campaign", "delete_campaign",
        "replicate_campaign", "resend_campaign", "send_campaign",
        "list_lists", "get_list", "list_interest_categories", "list_groups",
        "list_members", "delete_member", "add_member", "get_member",
        "update_member", "add_member_tag", "remove_member_tag"]


@pytest.mark.asyncio
async def test_mailchimp_campaign_group_and_tag_operations(monkeypatch):
    from app.connectors.mailchimp_connector import MailchimpConnector
    from app.providers.mailchimp import MailchimpProviderClient

    calls = []

    async def fake_request(creds, method, path, what, **kwargs):
        calls.append((method, path, kwargs))
        if path == "/campaigns" and method == "POST":
            return {"id": "CAMP1", "status": "save"}
        if path == "/campaigns/CAMP1" and method == "GET":
            return {"id": "CAMP1", "status": "save"}
        if path == "/campaigns/CAMP1/actions/replicate":
            return {"id": "CAMP2", "status": "save"}
        if path == "/campaigns/CAMP1/actions/create-resend":
            return {"id": "CAMP3", "status": "save"}
        if path.endswith("/interests"):
            return {"interests": [{"id": "INT1", "name": "Updates"}]}
        if path.endswith("/interest-categories"):
            return {"categories": [{"id": "CAT1", "title": "Topics"}]}
        return {}

    client = MailchimpProviderClient()
    monkeypatch.setattr(client, "_request", fake_request)
    connector = MailchimpConnector()
    connector._provider = client
    creds = {"api_key": "k-us1"}
    ctx = {"credentials": {"mailchimp": creds}}

    out = await connector.op_execute(
        "create_campaign",
        {
            "list_id": "L1",
            "subject_line": "FlowSmith update",
            "from_name": "FlowSmith",
            "reply_to": "ops@example.com",
            "preview_text": "Preview",
        },
        ctx,
    )
    assert out["id"] == "CAMP1"
    assert calls[-1][0] == "POST"
    assert calls[-1][1] == "/campaigns"
    assert calls[-1][2]["body"] == {
        "type": "regular",
        "recipients": {"list_id": "L1"},
        "settings": {
            "subject_line": "FlowSmith update",
            "title": "FlowSmith update",
            "from_name": "FlowSmith",
            "reply_to": "ops@example.com",
            "preview_text": "Preview",
        },
    }

    assert (await connector.op_execute("get_campaign", {"campaign_id": "CAMP1"}, ctx))["id"] == "CAMP1"
    assert calls[-1][:2] == ("GET", "/campaigns/CAMP1")
    assert (await connector.op_execute("replicate_campaign", {"campaign_id": "CAMP1"}, ctx))["id"] == "CAMP2"
    assert calls[-1][:2] == ("POST", "/campaigns/CAMP1/actions/replicate")
    assert (await connector.op_execute("resend_campaign", {"campaign_id": "CAMP1"}, ctx))["id"] == "CAMP3"
    assert calls[-1][:2] == ("POST", "/campaigns/CAMP1/actions/create-resend")

    sent = await connector.op_execute("send_campaign", {"campaign_id": "CAMP1"}, ctx)
    assert sent == {"campaign_id": "CAMP1", "sent": True, "success": True}
    assert calls[-1][:2] == ("POST", "/campaigns/CAMP1/actions/send")

    deleted = await connector.op_execute("delete_campaign", {"campaign_id": "CAMP1"}, ctx)
    assert deleted == {"campaign_id": "CAMP1", "deleted": True, "success": True}
    assert calls[-1][:2] == ("DELETE", "/campaigns/CAMP1")

    categories = await connector.op_execute(
        "list_interest_categories", {"list_id": "L1", "limit": 5, "offset": 1}, ctx
    )
    assert categories["categories"][0]["title"] == "Topics"
    assert calls[-1][:2] == ("GET", "/lists/L1/interest-categories")
    assert calls[-1][2]["params"] == {"count": 5, "offset": 1}

    groups = await connector.op_execute(
        "list_groups",
        {"list_id": "L1", "category_id": "CAT1", "limit": 10, "offset": 2},
        ctx,
    )
    assert groups["interests"][0]["name"] == "Updates"
    assert calls[-1][:2] == ("GET", "/lists/L1/interest-categories/CAT1/interests")
    assert calls[-1][2]["params"] == {"count": 10, "offset": 2}

    added = await connector.op_execute(
        "add_member_tag",
        {"list_id": "L1", "email": "ada@example.com", "tags": "vip, beta"},
        ctx,
    )
    assert added == {
        "list_id": "L1",
        "tags": ["vip", "beta"],
        "tag_status": "active",
        "success": True,
    }
    assert calls[-1][0] == "POST"
    assert calls[-1][1].startswith("/lists/L1/members/")
    assert calls[-1][1].endswith("/tags")
    assert calls[-1][2]["body"] == {
        "tags": [
            {"name": "vip", "status": "active"},
            {"name": "beta", "status": "active"},
        ]
    }

    removed = await connector.op_execute(
        "remove_member_tag",
        {"list_id": "L1", "email": "ada@example.com", "tags": ["vip"], "is_syncing": True},
        ctx,
    )
    assert removed["tag_status"] == "inactive"
    assert calls[-1][2]["body"] == {
        "tags": [{"name": "vip", "status": "inactive"}],
        "is_syncing": True,
    }

    campaigns = await connector.op_execute(
        "list_campaigns", {"limit": 10, "offset": 5, "campaign_status": "save"}, ctx
    )
    assert isinstance(campaigns, dict)
    assert calls[-1][:2] == ("GET", "/campaigns")
    assert calls[-1][2]["params"] == {"count": 10, "offset": 5, "status": "save"}
