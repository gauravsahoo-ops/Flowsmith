"""Native HTML/JWT/TOTP parity nodes (phase 32 workstream 11).

Each operation is exercised with representative data.  Error paths are pinned
to explicit ``NodeExecutionError`` codes so a bad selector, token, secret, or
code can never look like a successful empty result.
"""

from __future__ import annotations

import base64
import json
import re
import time

import pytest
from pydantic import ValidationError

from app.engine.errors import NodeExecutionError
from app.nodes import parity_web_crypto
from app.nodes.parity_web_crypto import (
    PARITY_WEB_CRYPTO_NODES,
    HtmlNode,
    JwtNode,
    TotpNode,
    register_parity_web_crypto_nodes,
)
from app.nodes.registry import NODE_REGISTRY

register_parity_web_crypto_nodes()


@pytest.fixture(scope="session", autouse=True)
def _pg_harness() -> None:
    """These local node tests never touch the database."""


@pytest.fixture(autouse=True)
def _clean_db() -> None:
    """Override the shared DB cleanup fixture; nothing here uses PostgreSQL."""


def _params(node_class, **kwargs):
    return node_class.parameters_schema.model_validate(kwargs)


async def _run(node_class, items=None, **kwargs):
    return await node_class().run(
        None, _params(node_class, **kwargs), items or []
    )


async def _error(node_class, items=None, **kwargs) -> NodeExecutionError:
    with pytest.raises(NodeExecutionError) as excinfo:
        await _run(node_class, items, **kwargs)
    return excinfo.value


def _b64url(value: dict) -> str:
    raw = json.dumps(value, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


HTML_PAGE = """
<html><body>
  <div class="item">
    <p>Hello <b>world</b></p>
    <a href="/x">Link</a>
    <img src="i.png" alt="pic">
  </div>
  <div class="item"><p>Second</p></div>
  <table>
    <caption>People</caption>
    <tr><th>Name</th><th>Age</th></tr>
    <tr><td>Ada</td><td>36</td></tr>
    <tr><td>Bob</td><td>41</td></tr>
  </table>
</body></html>
"""


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


def test_nodes_register_once_and_expose_catalog_operations():
    assert {node.node_type for node in PARITY_WEB_CRYPTO_NODES} == {
        "html",
        "jwt",
        "totp",
    }
    assert NODE_REGISTRY["html"] is HtmlNode
    assert NODE_REGISTRY["jwt"] is JwtNode
    assert NODE_REGISTRY["totp"] is TotpNode

    assert set(HtmlNode.operations) == {
        "generateHtmlTemplate",
        "extractHtmlContent",
        "convertToHtmlTable",
    }
    assert set(JwtNode.operations) == {"decode", "sign", "verify"}
    assert set(TotpNode.operations) == {"generateSecret", "generate", "verify"}

    # The helper is intentionally idempotent.
    register_parity_web_crypto_nodes()
    for node_class in PARITY_WEB_CRYPTO_NODES:
        assert NODE_REGISTRY[node_class.node_type] is node_class


# ---------------------------------------------------------------------------
# HTML: generateHtmlTemplate
# ---------------------------------------------------------------------------


async def test_generate_html_template_escapes_every_value():
    result = await _run(
        HtmlNode,
        operation="generateHtmlTemplate",
        template=(
            "<p>{{ name }}</p><i>{{ user.city }}</i>"
            "<b>{{ active }}</b><em>{{ tags }}</em>"
        ),
        values={
            "name": "<script>alert(1)</script>",
            "user": {"city": "A&B"},
            "active": True,
            "tags": ["<x>", 1],
        },
    )
    html = result.output_items[0]["html"]
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<i>A&amp;B</i>" in html
    assert "<b>true</b>" in html
    # Structured values are JSON, then escaped as one string.
    assert "&quot;&lt;x&gt;&quot;" in html
    assert result.metadata["operation"] == "generateHtmlTemplate"


async def test_generate_html_template_reads_template_and_values_from_input():
    result = await _run(
        HtmlNode,
        [{"template": "Hi {{ name }}", "name": "Ada"}],
        operation="generateHtmlTemplate",
    )
    assert result.output_items == [{"html": "Hi Ada"}]


async def test_generate_html_template_supports_json_prefixed_placeholders():
    result = await _run(
        HtmlNode,
        [],
        operation="generateHtmlTemplate",
        template="{{ $json.user.name }}",
        values={"user": {"name": "Ada"}},
    )
    assert result.output_items == [{"html": "Ada"}]


async def test_generate_html_template_rejects_missing_value():
    error = await _error(
        HtmlNode,
        [],
        operation="generateHtmlTemplate",
        template="{{ missing }}",
        values={"present": 1},
    )
    assert error.code == "HTML_TEMPLATE_MISSING_VALUE"


async def test_generate_html_template_rejects_empty_template():
    error = await _error(
        HtmlNode, [], operation="generateHtmlTemplate", template="   "
    )
    assert error.code == "HTML_TEMPLATE_EMPTY"


# ---------------------------------------------------------------------------
# HTML: extractHtmlContent
# ---------------------------------------------------------------------------


async def test_extract_text_by_css_selector():
    result = await _run(
        HtmlNode,
        [],
        operation="extractHtmlContent",
        html=HTML_PAGE,
        selector=".item",
        extract="text",
    )
    assert [item["text"] for item in result.output_items] == [
        "Hello world Link",
        "Second",
    ]
    assert [item["tag"] for item in result.output_items] == ["div", "div"]
    assert result.metadata["matched"] == 2


async def test_extract_links_and_html_by_css_selector():
    links = await _run(
        HtmlNode,
        [],
        operation="extractHtmlContent",
        html=HTML_PAGE,
        selector="div.item a",
        extract="links",
    )
    assert links.output_items == [{"href": "/x", "text": "Link"}]

    inner = await _run(
        HtmlNode,
        [],
        operation="extractHtmlContent",
        html=HTML_PAGE,
        selector="div.item b",
        extract="html",
    )
    assert inner.output_items == [{"html": "<b>world</b>"}]


async def test_extract_images_and_tables_by_xpath():
    images = await _run(
        HtmlNode,
        [],
        operation="extractHtmlContent",
        html=HTML_PAGE,
        xpath="//img",
        extract="images",
    )
    assert images.output_items == [{"src": "i.png", "alt": "pic"}]

    tables = await _run(
        HtmlNode,
        [],
        operation="extractHtmlContent",
        html=HTML_PAGE,
        xpath="//table",
        extract="tables",
    )
    assert tables.output_items == [
        {
            "headers": ["Name", "Age"],
            "rows": [["Ada", "36"], ["Bob", "41"]],
            "caption": "People",
        }
    ]


async def test_extract_supports_child_and_nth_child_combinators():
    children = await _run(
        HtmlNode,
        [],
        operation="extractHtmlContent",
        html=HTML_PAGE,
        selector="div.item > p",
    )
    assert [item["text"] for item in children.output_items] == [
        "Hello world",
        "Second",
    ]

    first = await _run(
        HtmlNode,
        [],
        operation="extractHtmlContent",
        html=HTML_PAGE,
        selector="div.item:nth-child(1)",
    )
    assert len(first.output_items) == 1
    assert first.output_items[0]["text"].startswith("Hello world")


async def test_extract_honours_max_items():
    result = await _run(
        HtmlNode,
        [],
        operation="extractHtmlContent",
        html=HTML_PAGE,
        selector=".item",
        max_items=1,
    )
    assert len(result.output_items) == 1


async def test_extract_text_ignores_script_and_style_content():
    result = await _run(
        HtmlNode,
        [],
        operation="extractHtmlContent",
        html=(
            "<div class='item'>Hello"
            "<script>bad()</script><style>.x{color:red}</style>"
            "<p>World</p></div>"
        ),
        selector=".item",
    )
    assert result.output_items[0]["text"] == "Hello World"


async def test_extract_rejects_empty_source_and_bad_selectors():
    empty = await _error(HtmlNode, [], operation="extractHtmlContent", html="  ")
    assert empty.code == "HTML_SOURCE_EMPTY"

    bad_css = await _error(
        HtmlNode,
        [],
        operation="extractHtmlContent",
        html="<p>x</p>",
        selector="div[",
    )
    assert bad_css.code == "HTML_INVALID_SELECTOR"

    bad_xpath = await _error(
        HtmlNode,
        [],
        operation="extractHtmlContent",
        html="<p>x</p>",
        xpath="//*[",
    )
    assert bad_xpath.code == "HTML_INVALID_XPATH"


async def test_extract_rejects_conflicting_or_unsafe_selectors():
    conflict = await _error(
        HtmlNode,
        [],
        operation="extractHtmlContent",
        html="<p>x</p>",
        selector="p",
        xpath="//p",
    )
    assert conflict.code == "HTML_SELECTOR_CONFLICT"

    unsafe = await _error(
        HtmlNode,
        [],
        operation="extractHtmlContent",
        html="<p>x</p>",
        xpath="document('file:///c:/windows/win.ini')",
    )
    assert unsafe.code == "HTML_UNSAFE_XPATH"

    non_element = await _error(
        HtmlNode,
        [],
        operation="extractHtmlContent",
        html="<p>x</p>",
        xpath="string(//p)",
    )
    assert non_element.code == "HTML_XPATH_NOT_ELEMENTS"


# ---------------------------------------------------------------------------
# HTML: convertToHtmlTable
# ---------------------------------------------------------------------------


async def test_convert_rows_to_escaped_html_table():
    result = await _run(
        HtmlNode,
        [],
        operation="convertToHtmlTable",
        rows=[
            {"name": "<Ada>", "age": 36},
            {"name": "Bob", "age": None},
        ],
    )
    item = result.output_items[0]
    assert item["columns"] == ["name", "age"]
    assert item["row_count"] == 2
    assert "<td>&lt;Ada&gt;</td>" in item["html"]
    assert "<td></td>" in item["html"]
    assert "<th>name</th>" in item["html"]
    assert "<th>age</th>" in item["html"]


async def test_convert_table_derives_union_columns_in_first_seen_order():
    result = await _run(
        HtmlNode,
        [],
        operation="convertToHtmlTable",
        rows=[{"b": 1}, {"a": 2, "b": 3}],
    )
    assert result.output_items[0]["columns"] == ["b", "a"]
    assert "<td>3</td>" in result.output_items[0]["html"]


async def test_convert_table_options_and_input_fallback():
    options = await _run(
        HtmlNode,
        [],
        operation="convertToHtmlTable",
        rows=[{"value": "<b>"}],
        caption="A & B",
        table_class="wide table",
        include_header=False,
    )
    html = options.output_items[0]["html"]
    assert '<table class="wide table">' in html
    assert "<caption>A &amp; B</caption>" in html
    assert "<thead>" not in html
    assert "<td>&lt;b&gt;</td>" in html

    fallback = await _run(
        HtmlNode,
        [{"a": 1}, {"a": 2}],
        operation="convertToHtmlTable",
    )
    assert fallback.output_items[0]["columns"] == ["a"]
    assert fallback.output_items[0]["row_count"] == 2


async def test_convert_table_rejects_empty_and_non_object_rows():
    empty = await _error(HtmlNode, [], operation="convertToHtmlTable")
    assert empty.code == "HTML_TABLE_EMPTY"

    non_object = await _error(
        HtmlNode, [["not", "an", "object"]], operation="convertToHtmlTable"
    )
    assert non_object.code == "HTML_TABLE_ROW_INVALID"

    no_columns = await _error(
        HtmlNode, [], operation="convertToHtmlTable", rows=[{}]
    )
    assert no_columns.code == "HTML_TABLE_NO_COLUMNS"


async def test_convert_table_splits_comma_separated_columns():
    params = _params(
        HtmlNode, operation="convertToHtmlTable", columns="b, a"
    )
    assert params.columns == ["b", "a"]


# ---------------------------------------------------------------------------
# JWT
# ---------------------------------------------------------------------------


async def test_jwt_sign_decode_round_trip_is_non_verifying():
    secret = "s" * 32
    signed = await _run(
        JwtNode,
        [],
        operation="sign",
        secret=secret,
        claims={"sub": "abc", "n": 1},
    )
    token = signed.output_items[0]["token"]
    assert token.count(".") == 2
    assert signed.output_items[0]["algorithm"] == "HS256"

    decoded = await _run(JwtNode, [], operation="decode", token=token)
    item = decoded.output_items[0]
    assert item["header"]["alg"] == "HS256"
    assert item["claims"] == {"sub": "abc", "n": 1}
    assert item["verified"] is False

    header, payload, signature = token.split(".")
    tampered_signature = ("A" if signature[0] != "A" else "B") + signature[1:]
    tampered = ".".join([header, payload, tampered_signature])
    decoded_tampered = await _run(JwtNode, [], operation="decode", token=tampered)
    assert decoded_tampered.output_items[0]["claims"] == {"sub": "abc", "n": 1}
    assert decoded_tampered.output_items[0]["signature"] != signature


@pytest.mark.parametrize("algorithm", ["HS256", "HS384", "HS512"])
async def test_jwt_sign_and_verify_each_hmac_algorithm(algorithm):
    secret = "s" * 64
    signed = await _run(
        JwtNode,
        [],
        operation="sign",
        secret=secret,
        claims={"sub": "abc"},
        algorithm=algorithm,
    )
    token = signed.output_items[0]["token"]
    verified = await _run(
        JwtNode,
        [],
        operation="verify",
        token=token,
        secret=secret,
    )
    assert verified.output_items[0]["valid"] is True
    assert verified.output_items[0]["claims"] == {"sub": "abc"}
    assert verified.output_items[0]["header"]["alg"] == algorithm


async def test_jwt_sign_reads_claims_from_input_item():
    signed = await _run(
        JwtNode,
        [{"sub": "from-item"}],
        operation="sign",
        secret="s" * 32,
    )
    decoded = await _run(
        JwtNode, [], operation="decode", token=signed.output_items[0]["token"]
    )
    assert decoded.output_items[0]["claims"] == {"sub": "from-item"}


async def test_jwt_sign_requires_secret_and_claims():
    missing_secret = await _error(
        JwtNode, [], operation="sign", claims={"sub": "x"}
    )
    assert missing_secret.code == "JWT_SECRET_MISSING"

    missing_claims = await _error(
        JwtNode, [], operation="sign", secret="s" * 32
    )
    assert missing_claims.code == "JWT_CLAIMS_MISSING"


async def test_jwt_sign_extra_headers_and_algorithm_conflict():
    signed = await _run(
        JwtNode,
        [],
        operation="sign",
        secret="s" * 32,
        claims={"sub": "x"},
        extra_headers={"kid": "key-1"},
    )
    decoded = await _run(
        JwtNode, [], operation="decode", token=signed.output_items[0]["token"]
    )
    assert decoded.output_items[0]["header"]["kid"] == "key-1"

    conflict = await _error(
        JwtNode,
        [],
        operation="sign",
        secret="s" * 32,
        claims={"sub": "x"},
        extra_headers={"alg": "none"},
    )
    assert conflict.code == "JWT_HEADER_ALG_CONFLICT"


async def test_jwt_verify_reports_invalid_signature_as_failure_value():
    token = (
        await _run(
            JwtNode,
            [],
            operation="sign",
            secret="s" * 32,
            claims={"sub": "abc"},
        )
    ).output_items[0]["token"]
    result = await _run(
        JwtNode,
        [],
        operation="verify",
        token=token,
        secret="x" * 32,
    )
    assert result.output_items[0]["valid"] is False
    assert result.output_items[0]["reason"] == "invalid_signature"


async def test_jwt_verify_expiration_and_leeway():
    secret = "s" * 32
    expired = await _run(
        JwtNode,
        [],
        operation="sign",
        secret=secret,
        claims={"exp": int(time.time()) - 60},
    )
    result = await _run(
        JwtNode,
        [],
        operation="verify",
        token=expired.output_items[0]["token"],
        secret=secret,
    )
    assert result.output_items[0]["valid"] is False
    assert result.output_items[0]["reason"] == "expired"

    recent = await _run(
        JwtNode,
        [],
        operation="sign",
        secret=secret,
        claims={"exp": int(time.time()) - 5},
    )
    allowed = await _run(
        JwtNode,
        [],
        operation="verify",
        token=recent.output_items[0]["token"],
        secret=secret,
        leeway_seconds=30,
    )
    assert allowed.output_items[0]["valid"] is True


async def test_jwt_verify_issuer_and_audience():
    secret = "s" * 32
    token = (
        await _run(
            JwtNode,
            [],
            operation="sign",
            secret=secret,
            claims={"sub": "abc", "iss": "issuer-a", "aud": "aud-a"},
        )
    ).output_items[0]["token"]

    valid = await _run(
        JwtNode,
        [],
        operation="verify",
        token=token,
        secret=secret,
        issuer="issuer-a",
        audience="aud-a",
    )
    assert valid.output_items[0]["valid"] is True

    bad_issuer = await _run(
        JwtNode,
        [],
        operation="verify",
        token=token,
        secret=secret,
        issuer="issuer-b",
    )
    assert bad_issuer.output_items[0]["reason"] == "issuer_mismatch"

    bad_audience = await _run(
        JwtNode,
        [],
        operation="verify",
        token=token,
        secret=secret,
        audience="aud-b",
    )
    assert bad_audience.output_items[0]["reason"] == "audience_mismatch"


async def test_jwt_verify_audience_list():
    token = (
        await _run(
            JwtNode,
            [],
            operation="sign",
            secret="s" * 32,
            claims={"aud": ["a", "b"]},
        )
    ).output_items[0]["token"]
    result = await _run(
        JwtNode,
        [],
        operation="verify",
        token=token,
        secret="s" * 32,
        audience=["b"],
    )
    assert result.output_items[0]["valid"] is True


async def test_jwt_verify_reports_malformed_token_as_failure_value():
    result = await _run(
        JwtNode,
        [],
        operation="verify",
        token="not-a-token",
        secret="s" * 32,
    )
    assert result.output_items[0]["valid"] is False
    assert result.output_items[0]["reason"] == "malformed"


async def test_jwt_decode_accepts_unsigned_token_but_verify_rejects_it():
    token = f"{_b64url({'alg': 'none'})}.{_b64url({'sub': 'x'})}."
    decoded = await _run(JwtNode, [], operation="decode", token=token)
    assert decoded.output_items[0]["claims"] == {"sub": "x"}
    assert decoded.output_items[0]["verified"] is False

    verified = await _run(
        JwtNode,
        [],
        operation="verify",
        token=token,
        secret="s" * 32,
    )
    assert verified.output_items[0]["valid"] is False
    assert verified.output_items[0]["reason"] in {
        "algorithm_not_allowed",
        "invalid",
    }


async def test_jwt_decode_rejects_malformed_or_non_object_tokens():
    missing_token = await _error(JwtNode, [], operation="decode")
    assert missing_token.code == "JWT_TOKEN_MISSING"

    malformed = await _error(JwtNode, [], operation="decode", token="nope")
    assert malformed.code == "JWT_INVALID_TOKEN"

    bad_payload = (
        f"{_b64url({'alg': 'HS256'})}."
        f"{base64.urlsafe_b64encode(b'not-json').decode().rstrip('=')}."
    )
    non_json = await _error(
        JwtNode, [], operation="decode", token=bad_payload
    )
    assert non_json.code == "JWT_INVALID_TOKEN"

    non_object = f"{_b64url({'alg': 'HS256'})}.{_b64url(['a'])}."
    not_object = await _error(
        JwtNode, [], operation="decode", token=non_object
    )
    assert not_object.code == "JWT_INVALID_TOKEN"


def test_jwt_algorithm_aliases_normalize():
    assert _params(JwtNode, algorithm="sha256").algorithm == "HS256"
    assert _params(JwtNode, algorithm="sha-512").algorithm == "HS512"
    assert _params(JwtNode, operation="jwt_verify").operation == "verify"


# ---------------------------------------------------------------------------
# TOTP
# ---------------------------------------------------------------------------


async def test_totp_generate_secret_is_base32_and_random():
    first = await _run(
        TotpNode, [], operation="generateSecret", secret_bytes=32
    )
    second = await _run(
        TotpNode, [], operation="generateSecret", secret_bytes=32
    )
    secret = first.output_items[0]["secret"]
    assert re.fullmatch(r"[A-Z2-7]+", secret)
    padding = "=" * ((8 - len(secret) % 8) % 8)
    assert len(base64.b32decode(secret + padding)) == 32
    assert first.output_items[0]["encoding"] == "base32"
    assert secret != second.output_items[0]["secret"]


@pytest.mark.parametrize(
    ("algorithm", "raw_secret", "expected"),
    [
        (
            "SHA1",
            b"12345678901234567890",
            "94287082",
        ),
        (
            "SHA256",
            b"12345678901234567890123456789012",
            "46119246",
        ),
        (
            "SHA512",
            b"12345678901234567890123456789012"
            b"34567890123456789012345678901234",
            "90693936",
        ),
    ],
)
async def test_totp_rfc6238_vectors(algorithm, raw_secret, expected):
    secret = base64.b32encode(raw_secret).decode().rstrip("=")
    result = await _run(
        TotpNode,
        [],
        operation="generate",
        secret=secret,
        digits=8,
        algorithm=algorithm,
        timestamp=59,
    )
    assert result.output_items[0]["code"] == expected
    assert result.output_items[0]["counter"] == 1


@pytest.mark.parametrize(
    ("timestamp", "expected"),
    [
        (59, "94287082"),
        (1111111109, "07081804"),
        (1111111111, "14050471"),
        (1234567890, "89005924"),
        (2000000000, "69279037"),
        (20000000000, "65353130"),
    ],
)
async def test_totp_sha1_rfc6238_time_vectors(timestamp, expected):
    result = await _run(
        TotpNode,
        [],
        operation="generate",
        secret="GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ",
        digits=8,
        timestamp=timestamp,
    )
    assert result.output_items[0]["code"] == expected


async def test_totp_accepts_lowercase_spaced_and_padded_secret():
    result = await _run(
        TotpNode,
        [],
        operation="generate",
        secret="gezd gnbv gy3t qojq gezd gnbv gy3t qojq====",
        digits=8,
        timestamp=59,
    )
    assert result.output_items[0]["code"] == "94287082"


async def test_totp_generate_reports_window_metadata():
    result = await _run(
        TotpNode,
        [],
        operation="generate",
        secret="GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ",
        digits=8,
        timestamp=59,
    )
    assert result.output_items[0]["counter"] == 1
    assert result.output_items[0]["remaining_seconds"] == 1
    assert result.output_items[0]["expires_at"] == 60


async def test_totp_verify_current_and_neighbouring_windows():
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    generated = await _run(
        TotpNode,
        [],
        operation="generate",
        secret=secret,
        timestamp=1000,
    )
    code = generated.output_items[0]["code"]

    current = await _run(
        TotpNode,
        [],
        operation="verify",
        secret=secret,
        code=code,
        timestamp=1000,
    )
    assert current.output_items[0] == {
        "valid": True,
        "window_offset": 0,
        "counter": 33,
        "algorithm": "SHA1",
    }

    previous = await _run(
        TotpNode,
        [],
        operation="verify",
        secret=secret,
        code=code,
        timestamp=1030,
    )
    assert previous.output_items[0]["valid"] is True
    assert previous.output_items[0]["window_offset"] == -1

    following = await _run(
        TotpNode,
        [],
        operation="verify",
        secret=secret,
        code=code,
        timestamp=970,
    )
    assert following.output_items[0]["valid"] is True
    assert following.output_items[0]["window_offset"] == 1

    outside = await _run(
        TotpNode,
        [],
        operation="verify",
        secret=secret,
        code=code,
        timestamp=1060,
    )
    assert outside.output_items[0]["valid"] is False
    assert outside.output_items[0]["reason"] == "code_mismatch"

    widened = await _run(
        TotpNode,
        [],
        operation="verify",
        secret=secret,
        code=code,
        timestamp=1060,
        window=2,
    )
    assert widened.output_items[0]["valid"] is True
    assert widened.output_items[0]["window_offset"] == -2


async def test_totp_verify_reads_secret_and_code_from_input():
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    generated = await _run(
        TotpNode, [{"secret": secret}], operation="generate", timestamp=1000
    )
    code = generated.output_items[0]["code"]
    verified = await _run(
        TotpNode,
        [{"secret": secret, "code": code}],
        operation="verify",
        timestamp=1000,
    )
    assert verified.output_items[0]["valid"] is True


async def test_totp_uses_current_time_when_timestamp_is_zero(monkeypatch):
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    monkeypatch.setattr(parity_web_crypto.time, "time", lambda: 1000.0)
    generated = await _run(
        TotpNode, [], operation="generate", secret=secret
    )
    assert generated.output_items[0]["counter"] == 33
    verified = await _run(
        TotpNode,
        [],
        operation="verify",
        secret=secret,
        code=generated.output_items[0]["code"],
    )
    assert verified.output_items[0]["valid"] is True
    assert verified.output_items[0]["window_offset"] == 0


async def test_totp_rejects_missing_invalid_and_mismatched_input():
    missing_secret = await _error(TotpNode, [], operation="generate")
    assert missing_secret.code == "TOTP_SECRET_MISSING"

    invalid_secret = await _error(
        TotpNode, [], operation="generate", secret="bad!secret"
    )
    assert invalid_secret.code == "TOTP_SECRET_INVALID"

    missing_code = await _error(
        TotpNode,
        [],
        operation="verify",
        secret="GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ",
    )
    assert missing_code.code == "TOTP_CODE_MISSING"

    malformed_code = await _error(
        TotpNode,
        [],
        operation="verify",
        secret="GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ",
        code="12ab",
    )
    assert malformed_code.code == "TOTP_CODE_INVALID"

    wrong_length = await _error(
        TotpNode,
        [],
        operation="verify",
        secret="GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ",
        code="12345",
    )
    assert wrong_length.code == "TOTP_CODE_INVALID"


async def test_totp_wrong_numeric_code_is_a_failure_value_not_an_error():
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    generated = await _run(
        TotpNode, [], operation="generate", secret=secret, timestamp=1000
    )
    code = generated.output_items[0]["code"]
    wrong = "000000" if code != "000000" else "111111"
    result = await _run(
        TotpNode,
        [],
        operation="verify",
        secret=secret,
        code=wrong,
        timestamp=1000,
    )
    assert result.output_items[0]["valid"] is False
    assert result.output_items[0]["window_offset"] is None


def test_totp_validates_digits_window_and_normalizes_algorithm():
    assert _params(TotpNode, algorithm="sha-256").algorithm == "SHA256"
    assert _params(TotpNode, operation="generate_secret").operation == "generateSecret"
    with pytest.raises(ValidationError):
        _params(TotpNode, digits=5)
    with pytest.raises(ValidationError):
        _params(TotpNode, window=11)
