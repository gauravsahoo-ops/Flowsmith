"""Contract tests for native AWS SigV4 batch 26."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs

import pytest

from app.connectors import ConnectorError, ConnectorErrorCode
from app.connectors.aws_rest import AwsRESTConnector, sign_aws_request
from app.connectors.vendor_rest_batch26 import (
    BATCH26_CATALOG_KEYS,
    UNSUPPORTED_BATCH26_KEYS,
    VENDOR_SPECS,
    build_batch26_connectors,
)


class FakeResponse:
    status_code = 200
    text = '{"ok": true}'
    headers = {"content-type": "application/json"}

    def json(self) -> dict[str, Any]:
        return {"ok": True}


_PARAM_VALUES: dict[str, str] = {
    "certificate_arn": "arn:aws:acm:us-east-1:123456789012:certificate/abc",
    "domain_name": "example.com",
    "user_pool_id": "us-east-1_abc123",
    "username": "alice",
    "text": "hello world",
    "table_name": "FlowsmithTable",
    "load_balancer_arn": "arn:aws:elasticloadbalancing:us-east-1:123:loadbalancer/app/x/1",
    "user_name": "alice",
    "function_name": "flowsmith_fn",
    "image_base64": "aGVsbG8=",
    "source": "sender@example.com",
    "to_address": "recipient@example.com",
    "subject": "Hello",
    "text_body": "Body",
    "topic_arn": "arn:aws:sns:us-east-1:123456789012:flowsmith",
    "message": "hello",
    "protocol": "email",
    "endpoint": "recipient@example.com",
    "queue_url": "https://sqs.us-east-1.amazonaws.com/123456789012/flowsmith",
    "message_body": "hello",
    "receipt_handle": "receipt",
    "queue_name": "flowsmith",
    "name": "flowsmith-topic",
    "document_base64": "aGVsbG8=",
    "job_name": "flowsmith-job",
    "media_uri": "s3://flowsmith-bucket/audio.mp3",
}

_OPERATION_CASES = sorted(
    (key, operation_key)
    for key, spec in VENDOR_SPECS.items()
    for operation_key in spec.operations
)

_FIXED_NOW = datetime(2015, 8, 30, 12, 36, 0, tzinfo=timezone.utc)


def _pairs():
    return build_batch26_connectors()


def _connector_for(key: str) -> AwsRESTConnector:
    for connector, _definition in _pairs():
        if connector.spec.key == key:
            return connector
    raise AssertionError(f"Missing connector for {key}")


def _params(spec) -> dict[str, str]:
    required = set()
    for operation in spec.operations.values():
        required.update(operation.requires)
    missing = required - set(_PARAM_VALUES)
    assert not missing, f"Test parameter values missing for: {sorted(missing)}"
    return {name: _PARAM_VALUES[name] for name in required}


def _creds() -> dict[str, str]:
    return {
        "access_key_id": "AKIDEXAMPLE",
        "secret_access_key": "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY",
        "region": "us-east-1",
    }


def test_sigv4_matches_aws_get_vanilla_vector():
    headers = sign_aws_request(
        "GET",
        "https://example.amazonaws.com/",
        {},
        b"",
        service="service",
        region="us-east-1",
        access_key="AKIDEXAMPLE",
        secret_key="wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY",
        now=_FIXED_NOW,
    )
    assert headers["Authorization"].endswith(
        "Signature=5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31"
    )
    assert "SignedHeaders=host;x-amz-date" in headers["Authorization"]


def test_sigv4_matches_aws_query_order_vector():
    headers = sign_aws_request(
        "GET",
        "https://example.amazonaws.com/?Param1=value1&Param2=value2",
        {},
        b"",
        service="service",
        region="us-east-1",
        access_key="AKIDEXAMPLE",
        secret_key="wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY",
        now=_FIXED_NOW,
    )
    assert headers["Authorization"].endswith(
        "Signature=b97d918cfa904a5beff61c982a1b6f458b799221646efd99d3219ec94cdf2500"
    )


@pytest.mark.parametrize(("key", "operation_key"), _OPERATION_CASES)
@pytest.mark.asyncio
async def test_every_batch26_operation_makes_a_signed_fixed_host_request(
    key, operation_key
):
    spec = VENDOR_SPECS[key]
    connector = _connector_for(key)
    operation = spec.operations[operation_key]
    params = _params(spec)
    credentials = _creds()
    client = AsyncMock()
    client.request.return_value = FakeResponse()

    body = None if operation.method == "GET" else {"Extra": "value"}
    with (
        patch("app.connectors.aws_rest._utcnow", return_value=_FIXED_NOW),
        patch(
            "app.security.safe_http_client.get_safe_http_client",
            return_value=client,
        ),
    ):
        result = await connector.op_execute(
            operation_key,
            {"params": params, "body": body},
            {"credentials": {spec.key: credentials}},
        )

    assert result["success"] is True
    assert result["connector"] == key
    assert result["operation"] == operation_key

    method, url = client.request.await_args.args
    assert method == operation.method
    values = {**credentials, **params}
    expected_base = spec.base_url.format(**values).rstrip("/")
    expected_url = expected_base + operation.path.format(**values)
    assert url == expected_url
    assert "endpoint_url" not in url

    request_kwargs = client.request.await_args.kwargs
    headers = request_kwargs["headers"]
    auth = headers["Authorization"]
    assert auth.startswith("AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/")
    signing_region = spec.signing_region or credentials["region"]
    assert f"/{signing_region}/{spec.service}/aws4_request" in auth
    assert "SignedHeaders=" in auth
    assert "host" in auth.split("SignedHeaders=", 1)[1].split(",", 1)[0]
    assert "x-amz-date" in auth
    assert "x-amz-content-sha256" in auth

    if operation.target:
        assert headers["X-Amz-Target"] == operation.target
        assert headers["Content-Type"] == (
            spec.content_type or "application/x-amz-json-1.1"
        )
    if spec.protocol == "query":
        assert headers["Content-Type"] == "application/x-www-form-urlencoded"

    for header_name, header_value in operation.static_headers:
        assert headers[header_name] == header_value

    payload = request_kwargs["data"]
    if operation.method == "GET":
        assert payload is None
    elif spec.protocol == "query":
        form = parse_qs(payload.decode("utf-8"))
        assert form["Action"] == [operation.action]
        assert form["Version"] == [spec.api_version]
    else:
        assert payload is not None
        decoded = json.loads(payload.decode("utf-8"))
        assert isinstance(decoded, dict)


@pytest.mark.parametrize("key", sorted(VENDOR_SPECS))
@pytest.mark.asyncio
async def test_batch26_connectors_require_aws_credentials(key):
    spec = VENDOR_SPECS[key]
    connector = _connector_for(key)
    operation = next(iter(spec.operations.values()))
    assert await connector.connect({}) is False
    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            operation.key,
            {"params": _params(spec)},
            {
                "credentials": {
                    spec.key: {"access_key_id": "", "secret_access_key": ""}
                }
            },
        )
    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value


@pytest.mark.asyncio
async def test_session_token_is_signed_and_sent():
    connector = _connector_for("aws_iam")
    client = AsyncMock()
    client.request.return_value = FakeResponse()
    credentials = {
        **_creds(),
        "session_token": "temporary-session-token",
    }
    with (
        patch("app.connectors.aws_rest._utcnow", return_value=_FIXED_NOW),
        patch(
            "app.security.safe_http_client.get_safe_http_client",
            return_value=client,
        ),
    ):
        await connector.op_execute(
            "list_users",
            {"params": {}},
            {"credentials": {"aws_iam": credentials}},
        )

    headers = client.request.await_args.kwargs["headers"]
    assert headers["X-Amz-Security-Token"] == "temporary-session-token"
    assert "x-amz-security-token" in headers["Authorization"]


def test_batch26_keys_are_not_catalog_only_after_registration():
    assert BATCH26_CATALOG_KEYS == frozenset(VENDOR_SPECS)
    assert len(BATCH26_CATALOG_KEYS) == 13
    assert "aws_s3" in UNSUPPORTED_BATCH26_KEYS
    assert "aws_s3" not in VENDOR_SPECS
    assert "bitwarden" in UNSUPPORTED_BATCH26_KEYS

    definitions = {definition.connector_key: definition for _connector, definition in _pairs()}
    assert set(definitions) == BATCH26_CATALOG_KEYS
    for definition in definitions.values():
        credential = definition.credential_types[definition.connector_key]
        assert "access_key_id" in credential.validation_schema["properties"]
        assert "secret_access_key" in credential.validation_schema["properties"]
        assert "region" in credential.validation_schema["properties"]
        assert definition.metadata["implementation"] == "native"
