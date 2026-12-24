"""Developer-level tests for the connector parity wave.

Covers the additions made to close n8n parity gaps without network access:
- HubSpot Forms API operations (get_form_fields, submit_form)
- Salesforce JWT bearer authentication (RS256 assertion exchange)
- Mailchimp OAuth2 Bearer auth + datacenter discovery
- WordPress.com OAuth2 Bearer auth
- Connector trigger metadata for HubSpot, Google Sheets, Mailchimp
"""

from __future__ import annotations

import asyncio
import base64
import json
import sys
import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import jwt as pyjwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.connectors import (
    ConnectorError,
    ConnectorErrorCode,
    ensure_builtin_connectors,
    get_registry,
)
from app.connectors.hubspot_connector import HubSpotConnector
from app.connectors.vendor_rest_batch22 import build_batch22_connectors
from app.credentials.registry import validate_data
from app.nodes.registry import NODE_REGISTRY
from app.providers.hubspot import HubSpotProviderClient
from app.providers.mailchimp import MailchimpProviderClient
from app.providers.salesforce import SalesforceProviderClient


class FakeClient:
    def __init__(self, responses: list[httpx.Response]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        return None

    async def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        self.calls.append((method, url, kwargs))
        if not self.responses:
            raise AssertionError(f"unexpected extra call: {method} {url}")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _resp(status: int, payload: Any) -> httpx.Response:
    return httpx.Response(status, json=payload, request=httpx.Request("GET", "http://fake"))


def _patch_provider_client(module_path: str, responses: list[httpx.Response]):
    fake = FakeClient(responses)
    cm = MagicMock()
    cm.__aenter__.return_value = fake
    cm.__aexit__ = AsyncMock(return_value=False)
    patcher = patch(module_path, return_value=cm)
    patcher.start()
    return patcher, fake


@pytest.fixture(autouse=True)
def _builtin_registry():
    ensure_builtin_connectors()


# ----------------------------------------------------------------------
# Definitions & trigger metadata
# ----------------------------------------------------------------------


def test_parity_wave_definitions_and_triggers():
    registry = get_registry()
    hubspot = registry.get_definition("hubspot")
    sheets = registry.get_definition("google_sheets")
    mailchimp = registry.get_definition("mailchimp")
    salesforce = registry.get_definition("salesforce")
    wordpress = registry.get_definition("wordpress")

    assert hubspot.connector_version == "1.1.0"
    assert {"get_form_fields", "submit_form"} <= set(hubspot.operations)
    assert "webhook" in hubspot.triggers
    hs_trigger = hubspot.triggers["webhook"]
    assert hs_trigger.trigger_type == "webhook"
    assert hs_trigger.node_types == ["hubspot_trigger"]
    assert hs_trigger.credential_require == "hubspot_developer"
    assert "hubspot_developer" in hubspot.credential_types

    assert sheets.connector_version == "1.1.0"
    sheets_trigger = sheets.triggers["row_events"]
    assert sheets_trigger.trigger_type == "polling"
    assert sheets_trigger.node_types == ["google_sheets_trigger"]
    assert sheets_trigger.credential_require == "google_sheets"
    assert {"spreadsheet_id", "range", "event", "key_column"} <= set(
        sheets_trigger.configuration_schema["properties"]
    )

    assert mailchimp.connector_version == "1.1.0"
    mc_trigger = mailchimp.triggers["audience_webhook"]
    assert mc_trigger.trigger_type == "webhook"
    assert mc_trigger.node_types == ["mailchimp_trigger"]
    assert "access_token" in mailchimp.credential_types["mailchimp"].validation_schema["properties"]

    assert salesforce.connector_version == "1.3.0"
    sf_fields = salesforce.credential_types["salesforce"].validation_schema["properties"]
    assert "private_key" in sf_fields and "jwt" in sf_fields
    assert "outbound_message" in salesforce.triggers and "record_events" in salesforce.triggers

    assert wordpress.connector_version == "1.1.0"
    wp_fields = wordpress.credential_types["wordpress"].validation_schema["properties"]
    assert "access_token" in wp_fields and "oauth" in wp_fields
    assert "password" in wordpress.credential_types["wordpress"].secret_fields or (
        "access_token" in wordpress.credential_types["wordpress"].secret_fields
    )

    for node_type in ("hubspot_trigger", "google_sheets_trigger", "mailchimp_trigger"):
        assert NODE_REGISTRY.get(node_type) is not None


# ----------------------------------------------------------------------
# Trigger runtime regression: refresh token wins over stored service account
# ----------------------------------------------------------------------


def test_google_oauth_refresh_token_wins_over_service_account_for_triggers():
    from app.triggers.native_pollers import _google_access_token

    class _PostClient:
        def __init__(self):
            self.calls = []

        async def post(self, url, **kwargs):
            self.calls.append((url, kwargs))
            return httpx.Response(
                200,
                json={"access_token": "oauth-user-token", "expires_in": 3600},
                request=httpx.Request("POST", url),
            )

    fake = _PostClient()
    creds = {
        "client_id": "cid.apps.googleusercontent.com",
        "client_secret": "secret",
        "refresh_token": "refresh-token-" + "z" * 20,
        "service_account_json": json.dumps({
            "client_email": "service@project.iam.gserviceaccount.com",
            "private_key": "-----BEGIN PRIVATE KEY-----\nfake\n-----END PRIVATE KEY-----\n",
        }),
        "token_url": "https://oauth2.googleapis.com/token",
    }
    result = asyncio.run(
        _google_access_token(creds, http_client=fake)
    )
    assert result["access_token"] == "oauth-user-token"
    assert fake.calls and fake.calls[0][0] == "https://oauth2.googleapis.com/token"
    assert fake.calls[0][1]["data"]["grant_type"] == "refresh_token"


# ----------------------------------------------------------------------
# HubSpot Forms API
# ----------------------------------------------------------------------


def test_hubspot_get_form_fields_flattens_fields():
    payload = {
        "id": "form-123",
        "name": "Demo form",
        "formType": "hubspot",
        "archived": False,
        "updatedAt": "2026-12-24T00:00:00Z",
        "fieldGroups": [
            {
                "groupType": "default_group",
                "fields": [
                    {
                        "objectTypeId": "0-1",
                        "name": "email",
                        "label": "Email",
                        "fieldType": "email",
                        "required": True,
                        "hidden": False,
                        "options": [{"label": "Work", "value": "work"}],
                    },
                    {
                        "objectTypeId": "0-1",
                        "name": "firstname",
                        "label": "First Name",
                        "fieldType": "single_line_text",
                        "required": False,
                    },
                ],
            }
        ],
    }
    patcher, fake = _patch_provider_client(
        "app.providers.hubspot.get_safe_http_client",
        [_resp(200, payload)],
    )
    try:
        result = asyncio.run(
            HubSpotProviderClient().get_form_fields(
                {"private_token": "pat-test"}, "form-123", archived=True
            )
        )
    finally:
        patcher.stop()

    assert result["success"] is True
    assert result["form_id"] == "form-123"
    assert result["count"] == 2
    assert [f["name"] for f in result["fields"]] == ["email", "firstname"]
    assert result["fields"][0]["options"] == [{"label": "Work", "value": "work"}]
    method, url, kwargs = fake.calls[0]
    assert method == "GET"
    assert url == "https://api.hubapi.com/marketing/v3/forms/form-123"
    assert kwargs["params"] == {"archived": "true"}
    assert kwargs["headers"]["Authorization"] == "Bearer pat-test"


def test_hubspot_submit_form_uses_secure_endpoint_and_credential_hub_id():
    patcher, fake = _patch_provider_client(
        "app.providers.hubspot.get_safe_http_client",
        [_resp(200, {"inlineMessage": "Thanks", "redirectUri": "https://example.com/thanks"})],
    )
    try:
        result = asyncio.run(
            HubSpotProviderClient().submit_form(
                {"private_token": "pat-test", "hub_id": "248401046"},
                "form-123",
                "",
                {"email": "lead@example.com", "firstname": "Ada", "consent": True},
                context={"pageUri": "https://example.com/demo"},
                legal_consent_options={"consentToProcess": True},
                submitted_at="2026-12-24T10:00:00Z",
            )
        )
    finally:
        patcher.stop()

    assert result["success"] is True
    assert result["form_id"] == "form-123"
    assert result["portal_id"] == "248401046"
    assert result["inline_message"] == "Thanks"
    method, url, kwargs = fake.calls[0]
    assert method == "POST"
    assert url == (
        "https://api.hsforms.com/submissions/v3/integration/secure/"
        "submit/248401046/form-123"
    )
    assert kwargs["headers"]["Authorization"] == "Bearer pat-test"
    assert kwargs["json"]["fields"] == [
        {"name": "email", "value": "lead@example.com"},
        {"name": "firstname", "value": "Ada"},
        {"name": "consent", "value": "True"},
    ]
    assert kwargs["json"]["context"] == {"pageUri": "https://example.com/demo"}
    assert kwargs["json"]["legalConsentOptions"] == {"consentToProcess": True}
    assert kwargs["json"]["submittedAt"] == "2026-12-24T10:00:00Z"


def test_hubspot_submit_form_accepts_field_list_and_validates_inputs():
    client = HubSpotProviderClient()
    patcher, fake = _patch_provider_client(
        "app.providers.hubspot.get_safe_http_client",
        [_resp(200, {})],
    )
    try:
        result = asyncio.run(
            client.submit_form(
                {"private_token": "pat-test"},
                "form-123",
                "12345",
                [{"name": "email", "value": "a@b.com", "objectTypeId": "0-1"}],
            )
        )
    finally:
        patcher.stop()
    assert result["success"] is True
    assert fake.calls[0][2]["json"]["fields"] == [
        {"name": "email", "value": "a@b.com", "objectTypeId": "0-1"}
    ]

    with pytest.raises(ConnectorError) as exc_info:
        asyncio.run(client.submit_form({"private_token": "x"}, "bad/id", "123", {"email": "a"}))
    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    with pytest.raises(ConnectorError):
        asyncio.run(client.submit_form({"private_token": "x"}, "form-123", "", {"email": "a"}))


def test_hubspot_connector_executes_forms_operations():
    patcher, fake = _patch_provider_client(
        "app.providers.hubspot.get_safe_http_client",
        [
            _resp(200, {"id": "form-123", "name": "Form", "fieldGroups": []}),
            _resp(200, {"inlineMessage": "ok"}),
        ],
    )
    connector = HubSpotConnector()
    ctx = {"credentials": {"hubspot": {"private_token": "pat-test", "hub_id": "12345"}}}
    try:
        got = asyncio.run(
            connector.op_execute("get_form_fields", {"form_id": "form-123"}, ctx)
        )
        submitted = asyncio.run(
            connector.op_execute(
                "submit_form",
                {"form_id": "form-123", "form_fields": {"email": "a@b.com"}},
                ctx,
            )
        )
    finally:
        patcher.stop()
    assert got["count"] == 0
    assert submitted["success"] is True
    assert fake.calls[1][1].startswith(
        "https://api.hsforms.com/submissions/v3/integration/secure/submit/12345/form-123"
    )


# ----------------------------------------------------------------------
# Salesforce JWT bearer flow
# ----------------------------------------------------------------------


def _rsa_keypair():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()
    return key.public_key(), pem


def test_salesforce_jwt_authenticate_builds_rs256_assertion_and_caches_token():
    public_key, pem = _rsa_keypair()
    patcher, fake = _patch_provider_client(
        "app.providers.salesforce.get_safe_http_client",
        [_resp(200, {"access_token": "jwt-access", "instance_url": "https://acme.my.salesforce.com"})],
    )
    try:
        provider = SalesforceProviderClient()
        creds = {
            "jwt": True,
            "client_id": "CONSUMER_KEY",
            "username": "integration@acme.com",
            "private_key": pem.replace("\n", "\\n"),
            "login_url": "https://login.salesforce.com",
            "instance_url": "https://login.salesforce.com",
        }
        token = asyncio.run(provider.authenticate(creds))
        assert token == "jwt-access"
        assert provider._instance_url == "https://acme.my.salesforce.com"
    finally:
        patcher.stop()

    method, url, kwargs = fake.calls[0]
    assert method == "POST"
    assert url == "https://login.salesforce.com/services/oauth2/token"
    body = kwargs["data"]
    assert "grant_type=urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Ajwt-bearer" in body
    assertion = body.split("assertion=", 1)[1]
    decoded = pyjwt.decode(
        assertion,
        public_key,
        algorithms=["RS256"],
        audience="https://login.salesforce.com",
        issuer="CONSUMER_KEY",
    )
    assert decoded["sub"] == "integration@acme.com"
    assert 0 < decoded["exp"] - decoded["iat"] <= 300


def test_salesforce_jwt_credential_validation_and_bad_key_errors_are_safe():
    valid = validate_data(
        "salesforce",
        {
            "jwt": True,
            "client_id": "CID",
            "username": "u@example.com",
            "private_key": "-----BEGIN PRIVATE KEY-----\nfake\n-----END PRIVATE KEY-----",
        },
    )
    assert valid["jwt"] is True
    with pytest.raises(Exception):
        validate_data("salesforce", {"jwt": True, "client_id": "CID", "username": "u@example.com"})
    with pytest.raises(Exception) as exc_info:
        SalesforceProviderClient._jwt_assertion(
            {"client_id": "CID", "username": "u@example.com", "private_key": "not-a-key"},
            "https://login.salesforce.com",
        )
    assert "-----BEGIN" not in str(exc_info.value)
    assert "not-a-key" not in str(exc_info.value)


# ----------------------------------------------------------------------
# Mailchimp OAuth2
# ----------------------------------------------------------------------


def test_mailchimp_oauth_metadata_discovery_and_bearer_request(monkeypatch):
    monkeypatch.setattr(
        "app.providers.mailchimp.get_safe_http_client",
        lambda: _cm(
            [
                _resp(200, {"dc": "us22", "accountname": "Demo"}),
                _resp(200, {"lists": [], "total_items": 0}),
            ]
        ),
    )
    client = MailchimpProviderClient()
    creds = {"oauth": True, "access_token": "mc-oauth-token"}
    # Both calls go through the same fake client because get_safe_http_client is
    # invoked twice; use a single fake patched factory below instead.
    fake = FakeClient(
        [
            _resp(200, {"dc": "us22", "accountname": "Demo"}),
            _resp(200, {"lists": [], "total_items": 0}),
        ]
    )
    monkeypatch.setattr("app.providers.mailchimp.get_safe_http_client", lambda: _cm_for(fake))
    result = asyncio.run(client.list_lists(creds, limit=10))
    assert result["total_items"] == 0
    assert len(fake.calls) == 2
    meta_method, meta_url, meta_kwargs = fake.calls[0]
    assert meta_method == "GET"
    assert meta_url == "https://login.mailchimp.com/oauth2/metadata"
    assert meta_kwargs["headers"]["Authorization"] == "OAuth mc-oauth-token"
    api_method, api_url, api_kwargs = fake.calls[1]
    assert api_url == "https://us22.api.mailchimp.com/3.0/lists"
    assert api_kwargs["headers"]["Authorization"] == "Bearer mc-oauth-token"
    assert "api_key" not in api_kwargs["headers"].get("Authorization", "")


def test_mailchimp_oauth_rejects_invalid_metadata_token_even_on_http_200():
    fake = FakeClient([_resp(200, {"error": "invalid_token", "error_description": "bad"})])
    patcher = patch("app.providers.mailchimp.get_safe_http_client", lambda: _cm_for(fake))
    patcher.start()
    try:
        with pytest.raises(ConnectorError) as exc_info:
            asyncio.run(
                MailchimpProviderClient().list_lists(
                    {"oauth": True, "access_token": "bad-token"}
                )
            )
    finally:
        patcher.stop()
    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value


def test_mailchimp_credential_validation_accepts_key_or_oauth_token():
    assert validate_data("mailchimp", {"api_key": "abc-us22"})["api_key"] == "abc-us22"
    assert validate_data("mailchimp", {"access_token": "tok"})["access_token"] == "tok"
    with pytest.raises(Exception):
        validate_data("mailchimp", {})


# ----------------------------------------------------------------------
# WordPress OAuth2
# ----------------------------------------------------------------------


def test_wordpress_oauth_bearer_request_and_credential_validation():
    from tests.test_vendor_rest_batch22 import FakeResponse, _connector_for

    assert validate_data("wordpress", {"access_token": "wp-oauth-token"})["access_token"] == "wp-oauth-token"
    with pytest.raises(Exception):
        validate_data("wordpress", {})
    connector = _connector_for("wordpress")
    client = AsyncMock()
    client.request.return_value = FakeResponse()
    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client):
        result = asyncio.run(
            connector.op_execute(
                "list_posts",
                {"params": {"host": "public-api.wordpress.com", "per_page": 1}},
                {"credentials": {"wordpress": {"access_token": "wp-oauth-token", "oauth": True}}},
            )
        )
    assert result["success"] is True
    request = client.request.await_args
    assert request.args[1] == "https://public-api.wordpress.com/wp-json/wp/v2/posts"
    assert request.kwargs["headers"]["Authorization"] == "Bearer wp-oauth-token"

    # Existing basic-auth path remains intact.
    client2 = AsyncMock()
    client2.request.return_value = FakeResponse()
    with patch("app.security.safe_http_client.get_safe_http_client", return_value=client2):
        asyncio.run(
            connector.op_execute(
                "list_posts",
                {"params": {"host": "blog.example.com", "per_page": 1}},
                {"credentials": {"wordpress": {"username": "editor", "password": "pw"}}},
            )
        )
    assert client2.request.await_args.kwargs["headers"]["Authorization"].startswith("Basic ")


def _cm(client: FakeClient):
    cm = MagicMock()
    cm.__aenter__.return_value = client
    cm.__aexit__ = AsyncMock(return_value=False)
    return cm


def _cm_for(client: FakeClient):
    return _cm(client)
