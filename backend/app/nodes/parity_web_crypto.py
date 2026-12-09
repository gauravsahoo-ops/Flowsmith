"""Native HTML, JWT, and TOTP parity nodes.

Phase 32 workstream 11 fills in the remaining catalog-only local candidates:

    html   generateHtmlTemplate, extractHtmlContent, convertToHtmlTable
    jwt    decode, sign, verify
    totp   generateSecret, generate, verify

Everything here is local and synchronous: HTML is parsed with lxml, JWTs use
PyJWT (HS256/384/512 only), and TOTP is implemented on the stdlib exactly as
RFC 6238 defines it.  No node fetches a URL, reads a file named by a selector,
or resolves an external entity.

Registration is opt-in so importing this module never mutates the global
registry by accident::

    from app.nodes.parity_web_crypto import register_parity_web_crypto_nodes
    register_parity_web_crypto_nodes()
"""

from __future__ import annotations

import base64
import hmac
import json
import re
import secrets
import struct
import time
from html import escape as html_escape
from typing import Any, Literal, NoReturn

from pydantic import BaseModel, Field, field_validator

from app.engine.errors import NodeExecutionError
from app.engine.node_base import BaseNode, NodeContext, NodeResult

_MAX_HTML_CHARS = 2_000_000
_MAX_TABLE_ROWS = 10_000
_JWT_ALLOWED = ("HS256", "HS384", "HS512")


def _fail(node_id: str, code: str, message: str) -> NoReturn:
    raise NodeExecutionError(message, code=code, node_id=node_id, retryable=False)


def _first_item(items: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    if not items:
        return None
    first = items[0]
    if isinstance(first, dict):
        return first
    return None


def _stringify(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (str, int, float)):
        return str(value)
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


def _normalize_text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _element_text(element: Any) -> str:
    """Visible text, excluding script/style content (like html_extract)."""
    try:
        parts = element.xpath(
            ".//text()[not(ancestor-or-self::script) and not(ancestor-or-self::style)]"
        )
    except Exception:
        return _normalize_text(element.text_content())
    return _normalize_text(" ".join(str(part) for part in parts))


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------


_HTML_OPERATION_ALIASES = {
    "generatehtmltemplate": "generateHtmlTemplate",
    "generate_html_template": "generateHtmlTemplate",
    "extracthtmlcontent": "extractHtmlContent",
    "extract_html_content": "extractHtmlContent",
    "converttohtmltable": "convertToHtmlTable",
    "convert_to_html_table": "convertToHtmlTable",
}

_PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z_$][A-Za-z0-9_$.-]*)\s*\}\}")
_CSS_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
_CSS_TAG_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]*|\*")
_CSS_ATTR_RE = re.compile(
    r"^([A-Za-z_:][A-Za-z0-9_:.-]*)\s*(?:(~=|\|=|\^=|\$=|\*=|=)\s*(.*))?$",
    re.S,
)
_UNSAFE_XPATH_RE = re.compile(
    r"\b(?:document|unparsed-entity-uri|resolve-entity)\s*\(", re.IGNORECASE
)


class HtmlParams(BaseModel):
    operation: Literal[
        "generateHtmlTemplate", "extractHtmlContent", "convertToHtmlTable"
    ] = "extractHtmlContent"
    template: str = Field(
        default="",
        description=(
            "HTML template with {{ placeholders }} (empty = first input item "
            "template)."
        ),
    )
    values: dict[str, Any] = Field(
        default_factory=dict,
        description="Template values; empty = the first input item.",
    )
    html: str = Field(default="", description="HTML source (empty = first input item).")
    selector: str = Field(default="", description="CSS selector (supports a safe subset).")
    xpath: str = Field(default="", description="XPath expression (elements only).")
    extract: Literal["text", "html", "links", "images", "tables"] = Field(
        default="text", description="What to return for extractHtmlContent."
    )
    max_items: int = Field(default=100, ge=1, le=2000)
    rows: list[dict[str, Any]] = Field(
        default_factory=list, description="Row objects (empty = input items)."
    )
    columns: list[str] = Field(
        default_factory=list, description="Column order; empty = all keys in first-seen order."
    )
    include_header: bool = Field(default=True, description="Render a <thead> row.")
    caption: str = Field(default="", description="Optional table caption.")
    table_class: str = Field(default="", description="Optional class attribute on <table>.")

    @field_validator("operation", mode="before")
    @classmethod
    def _normalize_operation(cls, value: Any) -> Any:
        if isinstance(value, str):
            raw = value.strip()
            return _HTML_OPERATION_ALIASES.get(raw.lower(), raw)
        return value

    @field_validator("columns", mode="before")
    @classmethod
    def _split_columns(cls, value: Any) -> Any:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value


def _lookup_template_value(values: dict[str, Any], key: str) -> Any:
    if key in values:
        return values[key]
    parts = key.split(".")
    if parts and parts[0] == "$json":
        parts = parts[1:]
    current: Any = values
    for part in parts:
        if not isinstance(current, dict) or part not in current:
            _fail(
                "html",
                "HTML_TEMPLATE_MISSING_VALUE",
                f"Template placeholder {key!r} has no value.",
            )
        current = current[part]
    return current


def _resolve_template(params: HtmlParams, items: list[dict[str, Any]]) -> str:
    template = params.template
    if not template.strip():
        first = _first_item(items)
        if first and isinstance(first.get("template"), str):
            template = first["template"]
    if not template.strip():
        _fail("html", "HTML_TEMPLATE_EMPTY", "generateHtmlTemplate needs a template.")
    return template


def _resolve_template_values(params: HtmlParams, items: list[dict[str, Any]]) -> dict[str, Any]:
    if params.values:
        return dict(params.values)
    first = _first_item(items)
    if first is None:
        return {}
    nested = first.get("values")
    if isinstance(nested, dict):
        return dict(nested)
    return dict(first)


def _generate_html_template(params: HtmlParams, items: list[dict[str, Any]]) -> NodeResult:
    template = _resolve_template(params, items)
    values = _resolve_template_values(params, items)

    def replace(match: re.Match[str]) -> str:
        value = _lookup_template_value(values, match.group(1))
        return html_escape(_stringify(value), quote=True)

    rendered = _PLACEHOLDER_RE.sub(replace, template)
    return NodeResult(
        output_items=[{"html": rendered}],
        metadata={"operation": "generateHtmlTemplate", "placeholders": len(_PLACEHOLDER_RE.findall(template))},
    )


def _lxml_html():
    try:
        from lxml import html as lxml_html
    except ImportError as exc:  # pragma: no cover - depends on deployment
        _fail(
            "html",
            "HTML_PARSER_UNAVAILABLE",
            "HTML operations require the lxml package (pip install lxml).",
        )
        raise AssertionError("unreachable") from exc
    return lxml_html


def _resolve_html_source(params: HtmlParams, items: list[dict[str, Any]]) -> str:
    if params.html.strip():
        return params.html
    if items:
        first = items[0]
        if isinstance(first, str):
            return first
        if isinstance(first, dict):
            for key in ("html", "body", "content", "text", "data"):
                value = first.get(key)
                if isinstance(value, str) and value:
                    return value
    _fail("html", "HTML_SOURCE_EMPTY", "extractHtmlContent needs HTML source.")
    raise AssertionError("unreachable")


def _parse_html(source: str):
    if not source.strip():
        _fail("html", "HTML_SOURCE_EMPTY", "extractHtmlContent needs HTML source.")
    if len(source) > _MAX_HTML_CHARS:
        _fail(
            "html",
            "HTML_SOURCE_TOO_LARGE",
            f"HTML source exceeds the {_MAX_HTML_CHARS}-character limit.",
        )
    lxml_html = _lxml_html()
    parser = lxml_html.HTMLParser(no_network=True, recover=True)
    try:
        return lxml_html.document_fromstring(source, parser=parser), lxml_html
    except Exception as exc:
        _fail("html", "HTML_PARSE_ERROR", "Could not parse the HTML source.")
        raise AssertionError("unreachable") from exc


def _xpath_literal(value: str) -> str:
    if "'" not in value:
        return f"'{value}'"
    if '"' not in value:
        return f'"{value}"'
    _fail(
        "html",
        "HTML_INVALID_SELECTOR",
        "CSS attribute values containing both quote types are not supported.",
    )
    raise AssertionError("unreachable")


def _css_fail(message: str) -> NoReturn:
    _fail("html", "HTML_INVALID_SELECTOR", message)


def _find_matching(text: str, start: int, opener: str, closer: str) -> int:
    depth = 0
    quote: str | None = None
    index = start
    while index < len(text):
        char = text[index]
        if quote is not None:
            if char == "\\":
                index += 2
                continue
            if char == quote:
                quote = None
        elif char in ("'", '"'):
            quote = char
        elif char == opener:
            depth += 1
        elif char == closer:
            depth -= 1
            if depth == 0:
                return index
        index += 1
    _css_fail(f"Unclosed {opener!r} in CSS selector.")
    raise AssertionError("unreachable")


def _split_css_list(selector: str) -> list[str]:
    parts: list[str] = []
    buffer: list[str] = []
    bracket = 0
    paren = 0
    quote: str | None = None
    for char in selector:
        if quote is not None:
            buffer.append(char)
            if char == quote:
                quote = None
            continue
        if char in ("'", '"'):
            quote = char
            buffer.append(char)
        elif char == "[":
            bracket += 1
            buffer.append(char)
        elif char == "]":
            bracket -= 1
            if bracket < 0:
                _css_fail("Unbalanced ']' in CSS selector.")
            buffer.append(char)
        elif char == "(":
            paren += 1
            buffer.append(char)
        elif char == ")":
            paren -= 1
            if paren < 0:
                _css_fail("Unbalanced ')' in CSS selector.")
            buffer.append(char)
        elif char == "," and bracket == 0 and paren == 0:
            part = "".join(buffer).strip()
            if not part:
                _css_fail("Empty selector in CSS selector list.")
            parts.append(part)
            buffer = []
        else:
            buffer.append(char)
    if quote is not None or bracket != 0 or paren != 0:
        _css_fail("Unbalanced brackets, parentheses, or quotes in CSS selector.")
    final = "".join(buffer).strip()
    if not final:
        _css_fail("CSS selector list ends with an empty entry.")
    parts.append(final)
    return parts


def _tokenize_css(selector: str) -> tuple[list[str], list[str]]:
    compounds: list[str] = []
    combinators: list[str] = []
    buffer: list[str] = []
    pending: str | None = None
    last_was_compound = False

    def flush() -> None:
        nonlocal pending, last_was_compound
        token = "".join(buffer).strip()
        buffer.clear()
        if not token:
            return
        if compounds:
            combinators.append(pending or "descendant")
        compounds.append(token)
        pending = None
        last_was_compound = True

    index = 0
    while index < len(selector):
        char = selector[index]
        if char in ("[", "("):
            closer = "]" if char == "[" else ")"
            end = _find_matching(selector, index, char, closer)
            buffer.append(selector[index : end + 1])
            index = end + 1
            continue
        if char in ("'", '"'):
            end = index + 1
            while end < len(selector):
                if selector[end] == "\\":
                    end += 2
                    continue
                if selector[end] == char:
                    break
                end += 1
            if end >= len(selector):
                _css_fail("Unclosed quote in CSS selector.")
            buffer.append(selector[index : end + 1])
            index = end + 1
            continue
        if char.isspace():
            flush()
            look = index
            while look < len(selector) and selector[look].isspace():
                look += 1
            if look < len(selector) and selector[look] != ">":
                if last_was_compound and pending is None:
                    pending = "descendant"
            index = look
            continue
        if char == ">":
            flush()
            if not compounds:
                _css_fail("CSS selector cannot start with '>'.")
            if pending == "child":
                _css_fail("CSS selector has two consecutive '>' combinators.")
            pending = "child"
            index += 1
            continue
        buffer.append(char)
        index += 1

    flush()
    if pending is not None:
        _css_fail("CSS selector cannot end with a combinator.")
    if not compounds:
        _css_fail("CSS selector is empty.")
    return compounds, combinators


def _css_attr_predicate(content: str) -> str:
    match = _CSS_ATTR_RE.match(content.strip())
    if match is None:
        _css_fail(f"Unsupported CSS attribute selector [{content.strip()}].")
    name = match.group(1).lower()
    operator = match.group(2)
    raw_value = match.group(3)
    if operator is None:
        if raw_value and raw_value.strip():
            _css_fail(f"Unsupported CSS attribute selector [{content.strip()}].")
        return f"@{name}"

    value = (raw_value or "").strip()
    if len(value) >= 2 and value[0] in ("'", '"') and value[-1] == value[0]:
        value = value[1:-1]
    elif value and (value[0] in ("'", '"') or value[-1] in ("'", '"')):
        _css_fail(f"Unbalanced quotes in CSS attribute selector [{content.strip()}].")
    if operator in ("^=", "$=", "*=", "|=", "~=") and not value:
        _css_fail("CSS prefix/suffix/substring attribute selectors need a value.")

    literal = _xpath_literal(value)
    if operator == "=":
        return f"@{name}={literal}"
    if operator == "~=":
        return (
            "contains(concat(' ', normalize-space(@"
            f"{name}), ' '), {_xpath_literal(f' {value} ')})"
        )
    if operator == "|=":
        return f"(@{name}={literal} or starts-with(@{name}, {_xpath_literal(value + '-')}))"
    if operator == "^=":
        return f"starts-with(@{name}, {literal})"
    if operator == "$=":
        return (
            f"substring(@{name}, string-length(@{name}) - "
            f"string-length({literal}) + 1) = {literal}"
        )
    return f"contains(@{name}, {literal})"


def _css_pseudo_predicate(name: str, arguments: str | None) -> str:
    name = name.lower()
    if name == "first-child":
        return "not(preceding-sibling::*)"
    if name == "last-child":
        return "not(following-sibling::*)"
    if name == "only-child":
        return "not(preceding-sibling::*) and not(following-sibling::*)"
    if name == "nth-child":
        argument = (arguments or "").strip().lower()
        if argument == "odd":
            return "count(preceding-sibling::*) mod 2 = 0"
        if argument == "even":
            return "count(preceding-sibling::*) mod 2 = 1"
        if argument.isdigit() and int(argument) >= 1:
            return f"count(preceding-sibling::*) = {int(argument) - 1}"
        _css_fail(":nth-child supports integer, odd, or even only.")
    if name == "not":
        inner = (arguments or "").strip()
        if not inner or any(char.isspace() for char in inner):
            _css_fail(":not() supports a single simple selector only.")
        return f"not(self::{_css_compound_to_xpath(inner)})"
    _css_fail(f"Unsupported CSS pseudo-class ':{name}'.")
    raise AssertionError("unreachable")


def _css_compound_to_xpath(compound: str) -> str:
    if not compound:
        _css_fail("CSS selector has an empty compound.")
    index = 0
    tag_match = _CSS_TAG_RE.match(compound)
    if tag_match is not None:
        tag = tag_match.group(0).lower()
        index = tag_match.end()
    else:
        tag = "*"

    predicates: list[str] = []
    while index < len(compound):
        char = compound[index]
        if char in ("#", "."):
            ident = _CSS_IDENT_RE.match(compound, index + 1)
            if ident is None:
                _css_fail(f"Expected an identifier after {char!r} in CSS selector.")
            value = ident.group(0)
            if char == "#":
                predicates.append(f"@id={_xpath_literal(value)}")
            else:
                predicates.append(
                    "contains(concat(' ', normalize-space(@class), ' '), "
                    f"{_xpath_literal(f' {value} ')})"
                )
            index = ident.end()
        elif char == "[":
            end = _find_matching(compound, index, "[", "]")
            predicates.append(_css_attr_predicate(compound[index + 1 : end]))
            index = end + 1
        elif char == ":":
            ident = _CSS_IDENT_RE.match(compound, index + 1)
            if ident is None:
                _css_fail("Expected a pseudo-class name after ':'.")
            name = ident.group(0)
            index = ident.end()
            arguments: str | None = None
            if index < len(compound) and compound[index] == "(":
                end = _find_matching(compound, index, "(", ")")
                arguments = compound[index + 1 : end]
                index = end + 1
            predicates.append(_css_pseudo_predicate(name, arguments))
        else:
            _css_fail(f"Unsupported character {char!r} in CSS selector.")

    if not predicates:
        return tag
    return f"{tag}[{' and '.join(predicates)}]"


def _css_to_xpath(selector: str) -> str:
    parts = _split_css_list(selector)
    expressions: list[str] = []
    for part in parts:
        compounds, combinators = _tokenize_css(part)
        expression = "//" + _css_compound_to_xpath(compounds[0])
        for combinator, compound in zip(combinators, compounds[1:]):
            joiner = "/" if combinator == "child" else "//"
            expression += joiner + _css_compound_to_xpath(compound)
        expressions.append(expression)
    return " | ".join(expressions)


def _select_elements(root: Any, params: HtmlParams) -> list[Any]:
    selector = params.selector.strip()
    xpath = params.xpath.strip()
    if selector and xpath:
        _fail(
            "html",
            "HTML_SELECTOR_CONFLICT",
            "Use either selector or xpath for extractHtmlContent, not both.",
        )

    if selector:
        expression = _css_to_xpath(selector)
        try:
            results = root.xpath(expression)
        except Exception as exc:
            _fail("html", "HTML_INVALID_SELECTOR", "Could not evaluate the CSS selector.")
            raise AssertionError("unreachable") from exc
    elif xpath:
        if _UNSAFE_XPATH_RE.search(xpath):
            _fail(
                "html",
                "HTML_UNSAFE_XPATH",
                "XPath functions that load external documents are not allowed.",
            )
        try:
            results = root.xpath(xpath)
        except Exception as exc:
            _fail("html", "HTML_INVALID_XPATH", "Could not evaluate the XPath expression.")
            raise AssertionError("unreachable") from exc
    else:
        results = [root]

    if not isinstance(results, list):
        results = [results]
    elements: list[Any] = []
    for result in results:
        if hasattr(result, "tag") and isinstance(getattr(result, "tag"), str):
            elements.append(result)
        elif isinstance(result, (str, int, float, bool)) or result is None:
            _fail(
                "html",
                "HTML_XPATH_NOT_ELEMENTS",
                "The CSS selector/XPath must select HTML elements, not text or values.",
            )
    if results and not elements:
        _fail(
            "html",
            "HTML_XPATH_NOT_ELEMENTS",
            "The CSS selector/XPath must select HTML elements, not text or values.",
        )
    return elements


def _table_payload(table: Any) -> dict[str, Any]:
    headers: list[str] = []
    rows: list[list[str]] = []
    for row in table.xpath(".//tr"):
        cells = row.xpath("./th | ./td")
        if not cells:
            continue
        values = [_element_text(cell) for cell in cells]
        header_cells = row.xpath("./th")
        if not headers and header_cells and len(header_cells) == len(cells):
            headers = values
            continue
        rows.append(values)
    captions = table.xpath("./caption")
    payload: dict[str, Any] = {"headers": headers, "rows": rows}
    if captions:
        payload["caption"] = _element_text(captions[0])
    return payload


def _extract_html_content(params: HtmlParams, items: list[dict[str, Any]]) -> NodeResult:
    source = _resolve_html_source(params, items)
    root, lxml_html = _parse_html(source)
    elements = _select_elements(root, params)
    output: list[dict[str, Any]] = []

    if params.extract == "links":
        for element in elements:
            for anchor in element.xpath(".//a[@href] | self::a[@href]"):
                if len(output) >= params.max_items:
                    break
                output.append(
                    {
                        "href": anchor.get("href", ""),
                        "text": _element_text(anchor),
                    }
                )
            if len(output) >= params.max_items:
                break
    elif params.extract == "images":
        for element in elements:
            for image in element.xpath(".//img[@src] | self::img[@src]"):
                if len(output) >= params.max_items:
                    break
                output.append(
                    {
                        "src": image.get("src", ""),
                        "alt": image.get("alt", ""),
                    }
                )
            if len(output) >= params.max_items:
                break
    elif params.extract == "tables":
        for element in elements:
            for table in element.xpath(".//table | self::table"):
                if len(output) >= params.max_items:
                    break
                output.append(_table_payload(table))
            if len(output) >= params.max_items:
                break
    elif params.extract == "html":
        for element in elements[: params.max_items]:
            output.append(
                {
                    "html": lxml_html.tostring(
                        element, encoding="unicode", method="html", with_tail=False
                    )
                }
            )
    else:
        for element in elements[: params.max_items]:
            output.append(
                {
                    "text": _element_text(element),
                    "tag": element.tag,
                }
            )

    return NodeResult(
        output_items=output,
        metadata={
            "operation": "extractHtmlContent",
            "extract": params.extract,
            "matched": len(elements),
            "returned": len(output),
        },
    )


def _resolve_rows(params: HtmlParams, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[Any] = list(params.rows)
    if not rows:
        first = _first_item(items)
        if first and isinstance(first.get("rows"), list):
            rows = list(first["rows"])
        elif items:
            rows = list(items)
    if not rows:
        _fail("html", "HTML_TABLE_EMPTY", "convertToHtmlTable needs at least one row object.")
    if len(rows) > _MAX_TABLE_ROWS:
        _fail(
            "html",
            "HTML_TABLE_TOO_LARGE",
            f"convertToHtmlTable accepts at most {_MAX_TABLE_ROWS} rows.",
        )
    checked: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            _fail(
                "html",
                "HTML_TABLE_ROW_INVALID",
                f"Row {index} is not an object.",
            )
        checked.append(row)
    return checked


def _table_columns(
    params: HtmlParams, rows: list[dict[str, Any]]
) -> list[tuple[str, Any]]:
    columns: list[tuple[str, Any]] = []
    seen: set[str] = set()
    if params.columns:
        for column in params.columns:
            label = str(column)
            if label and label not in seen:
                seen.add(label)
                columns.append((label, label))
    else:
        for row in rows:
            for key in row:
                label = str(key)
                if label not in seen:
                    seen.add(label)
                    columns.append((label, key))
    if not columns:
        _fail("html", "HTML_TABLE_NO_COLUMNS", "Table rows have no columns to render.")
    return columns


def _convert_to_html_table(params: HtmlParams, items: list[dict[str, Any]]) -> NodeResult:
    rows = _resolve_rows(params, items)
    columns = _table_columns(params, rows)

    classes = f' class="{html_escape(params.table_class, quote=True)}"' if params.table_class else ""
    lines = [f"<table{classes}>"]
    if params.caption:
        lines.append(f"<caption>{html_escape(params.caption, quote=True)}</caption>")
    if params.include_header:
        cells = "".join(f"<th>{html_escape(label, quote=True)}</th>" for label, _ in columns)
        lines.append(f"<thead><tr>{cells}</tr></thead>")
    lines.append("<tbody>")
    for row in rows:
        cells = "".join(
            f"<td>{html_escape(_stringify(row.get(key)), quote=True)}</td>"
            for _, key in columns
        )
        lines.append(f"<tr>{cells}</tr>")
    lines.append("</tbody>")
    lines.append("</table>")
    html_output = "\n".join(lines)
    labels = [label for label, _ in columns]
    return NodeResult(
        output_items=[
            {
                "html": html_output,
                "columns": labels,
                "row_count": len(rows),
            }
        ],
        metadata={"operation": "convertToHtmlTable", "row_count": len(rows)},
    )


class HtmlNode(BaseNode[HtmlParams]):
    node_type = "html"
    display_name = "HTML"
    version = 1
    description = "Render HTML templates, extract content, or build an HTML table."
    category = "Transform"
    icon = "html"
    parameters_schema = HtmlParams
    idempotency = "idempotent"
    operations: dict[str, dict[str, Any]] = {
        "generateHtmlTemplate": {
            "display_name": "Generate HTML Template",
            "description": "Render {{ placeholders }} with HTML-escaped values.",
            "properties": ["template", "values"],
            "required": [],
            "idempotency": "idempotent",
            "retryable": True,
        },
        "extractHtmlContent": {
            "display_name": "Extract HTML Content",
            "description": "Extract text, HTML, links, images, or tables by CSS/XPath.",
            "properties": ["html", "selector", "xpath", "extract", "max_items"],
            "required": [],
            "idempotency": "idempotent",
            "retryable": True,
        },
        "convertToHtmlTable": {
            "display_name": "Convert to HTML Table",
            "description": "Render row objects as an escaped HTML table.",
            "properties": ["rows", "columns", "include_header", "caption", "table_class"],
            "required": [],
            "idempotency": "idempotent",
            "retryable": True,
        },
    }

    async def run(
        self,
        ctx: NodeContext,
        params: HtmlParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        items = input_items or []
        if params.operation == "generateHtmlTemplate":
            return _generate_html_template(params, items)
        if params.operation == "convertToHtmlTable":
            return _convert_to_html_table(params, items)
        return _extract_html_content(params, items)


# ---------------------------------------------------------------------------
# JWT
# ---------------------------------------------------------------------------


class JwtParams(BaseModel):
    operation: Literal["decode", "sign", "verify"] = "decode"
    token: str = Field(default="", description="Compact JWT (empty = first input item).")
    secret: str = Field(default="", description="HMAC secret for HS256/384/512.")
    algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    claims: dict[str, Any] | None = Field(
        default=None,
        description="Claims to sign; omitted/null = the first input item.",
    )
    issuer: str = Field(default="", description="Expected iss claim when verifying.")
    audience: str | list[str] | None = Field(
        default=None, description="Expected aud claim when verifying."
    )
    leeway_seconds: int = Field(default=0, ge=0, le=300)
    extra_headers: dict[str, str] = Field(
        default_factory=dict, description="Extra JOSE header values (for example kid)."
    )

    @field_validator("operation", mode="before")
    @classmethod
    def _normalize_operation(cls, value: Any) -> Any:
        if isinstance(value, str):
            raw = value.strip().lower()
            aliases = {
                "jwt_decode": "decode",
                "jwt_sign": "sign",
                "jwt_verify": "verify",
            }
            return aliases.get(raw, raw)
        return value

    @field_validator("algorithm", mode="before")
    @classmethod
    def _normalize_algorithm(cls, value: Any) -> Any:
        if isinstance(value, str):
            raw = value.strip().upper().replace("-", "").replace("_", "")
            if raw.startswith("SHA") and raw[3:].isdigit():
                raw = "HS" + raw[3:]
            return raw
        return value

    @field_validator("audience", mode="before")
    @classmethod
    def _blank_audience(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value


def _pyjwt():
    try:
        import jwt as _jwt
    except ImportError as exc:  # pragma: no cover - depends on deployment
        _fail(
            "jwt",
            "JWT_LIBRARY_UNAVAILABLE",
            "JWT operations require the PyJWT package (pip install PyJWT).",
        )
        raise AssertionError("unreachable") from exc
    return _jwt


def _require_secret(secret: str) -> str:
    value = str(secret or "")
    if not value.strip():
        _fail(
            "jwt",
            "JWT_SECRET_MISSING",
            "JWT operations need an HMAC secret. Reference one from the credential vault.",
        )
    return value


def _resolve_token(params: JwtParams, items: list[dict[str, Any]]) -> str:
    if params.token.strip():
        return params.token.strip()
    first = _first_item(items)
    if first is not None:
        for key in ("token", "jwt", "access_token", "assertion"):
            value = first.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        nested = first.get("json")
        if isinstance(nested, dict):
            for key in ("token", "jwt", "access_token", "assertion"):
                value = nested.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
    _fail("jwt", "JWT_TOKEN_MISSING", "The operation needs a JWT token.")
    raise AssertionError("unreachable")


def _resolve_claims(params: JwtParams, items: list[dict[str, Any]]) -> dict[str, Any]:
    if params.claims is not None:
        return dict(params.claims)
    first = _first_item(items)
    if first is not None:
        for key in ("claims", "payload"):
            value = first.get(key)
            if isinstance(value, dict):
                return dict(value)
        nested = first.get("json")
        if isinstance(nested, dict) and len(first) == 1:
            return dict(nested)
        return dict(first)
    _fail(
        "jwt",
        "JWT_CLAIMS_MISSING",
        "Signing needs claims. Provide a claims object or an input item.",
    )
    raise AssertionError("unreachable")


def _strip_bearer(token: str) -> str:
    value = token.strip()
    if value.lower().startswith("bearer "):
        return value[7:].strip()
    return value


def _b64url_decode(segment: str, part: str) -> Any:
    cleaned = segment.rstrip("=")
    padding = "=" * ((4 - len(cleaned) % 4) % 4)
    try:
        raw = base64.b64decode(
            (cleaned + padding).encode("ascii"), altchars=b"-_", validate=True
        )
    except Exception as exc:
        _fail("jwt", "JWT_INVALID_TOKEN", f"JWT {part} is not valid base64url.")
        raise AssertionError("unreachable") from exc
    try:
        value = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        _fail("jwt", "JWT_INVALID_TOKEN", f"JWT {part} is not valid JSON.")
        raise AssertionError("unreachable") from exc
    if not isinstance(value, dict):
        _fail("jwt", "JWT_INVALID_TOKEN", f"JWT {part} must be a JSON object.")
    return value


def _decode_compact_token(token: str) -> tuple[dict[str, Any], dict[str, Any], str]:
    value = _strip_bearer(token)
    if not value:
        _fail("jwt", "JWT_TOKEN_MISSING", "The operation needs a JWT token.")
    if len(value) > 100_000:
        _fail("jwt", "JWT_INVALID_TOKEN", "JWT token is too large.")
    parts = value.split(".")
    if len(parts) != 3 or not parts[0] or not parts[1]:
        _fail(
            "jwt",
            "JWT_INVALID_TOKEN",
            "JWT must have three dot-separated header.payload.signature parts.",
        )
    header = _b64url_decode(parts[0], "header")
    claims = _b64url_decode(parts[1], "payload")
    return header, claims, parts[2]


def _jwt_decode(params: JwtParams, items: list[dict[str, Any]]) -> NodeResult:
    token = _resolve_token(params, items)
    header, claims, signature = _decode_compact_token(token)
    return NodeResult(
        output_items=[
            {
                "header": header,
                "claims": claims,
                "signature": signature,
                "algorithm": header.get("alg"),
                "verified": False,
            }
        ],
        metadata={"operation": "decode", "verified": False},
    )


def _jwt_sign(params: JwtParams, items: list[dict[str, Any]]) -> NodeResult:
    jwt = _pyjwt()
    secret = _require_secret(params.secret)
    claims = _resolve_claims(params, items)
    if any(str(key).lower() == "alg" for key in params.extra_headers):
        _fail(
            "jwt",
            "JWT_HEADER_ALG_CONFLICT",
            "extra_headers cannot override the signing algorithm.",
        )
    try:
        headers = dict(params.extra_headers) if params.extra_headers else None
        token = jwt.encode(claims, secret, algorithm=params.algorithm, headers=headers)
    except Exception as exc:
        _fail("jwt", "JWT_SIGN_FAILED", f"Could not sign the JWT: {exc}")
        raise AssertionError("unreachable") from exc
    if isinstance(token, bytes):  # PyJWT < 2.0 compatibility
        token = token.decode("ascii")
    return NodeResult(
        output_items=[
            {"token": token, "algorithm": params.algorithm, "claims": claims}
        ],
        metadata={"operation": "sign", "algorithm": params.algorithm},
    )


def _audience_value(params: JwtParams) -> str | list[str] | None:
    if isinstance(params.audience, list):
        return [value for value in params.audience if value] or None
    return params.audience or None


def _jwt_verify(params: JwtParams, items: list[dict[str, Any]]) -> NodeResult:
    jwt = _pyjwt()
    token = _resolve_token(params, items)
    secret = _require_secret(params.secret)
    issuer = params.issuer if params.issuer.strip() else None
    try:
        claims = jwt.decode(
            _strip_bearer(token),
            secret,
            algorithms=list(_JWT_ALLOWED),
            options={"require": []},
            issuer=issuer,
            audience=_audience_value(params),
            leeway=params.leeway_seconds,
        )
    except jwt.ExpiredSignatureError as exc:
        return NodeResult(
            output_items=[{"valid": False, "reason": "expired", "error": str(exc)}]
        )
    except jwt.ImmatureSignatureError as exc:
        return NodeResult(
            output_items=[{"valid": False, "reason": "not_yet_valid", "error": str(exc)}]
        )
    except jwt.InvalidIssuerError as exc:
        return NodeResult(
            output_items=[{"valid": False, "reason": "issuer_mismatch", "error": str(exc)}]
        )
    except jwt.InvalidAudienceError as exc:
        return NodeResult(
            output_items=[{"valid": False, "reason": "audience_mismatch", "error": str(exc)}]
        )
    except jwt.InvalidSignatureError as exc:
        return NodeResult(
            output_items=[{"valid": False, "reason": "invalid_signature", "error": str(exc)}]
        )
    except jwt.MissingRequiredClaimError as exc:
        return NodeResult(
            output_items=[{"valid": False, "reason": "missing_claim", "error": str(exc)}]
        )
    except jwt.InvalidAlgorithmError as exc:
        return NodeResult(
            output_items=[
                {"valid": False, "reason": "algorithm_not_allowed", "error": str(exc)}
            ]
        )
    except jwt.DecodeError as exc:
        return NodeResult(
            output_items=[{"valid": False, "reason": "malformed", "error": str(exc)}]
        )
    except jwt.InvalidTokenError as exc:
        return NodeResult(
            output_items=[{"valid": False, "reason": "invalid", "error": str(exc)}]
        )
    except jwt.PyJWTError as exc:
        return NodeResult(
            output_items=[{"valid": False, "reason": "invalid", "error": str(exc)}]
        )

    try:
        header = jwt.get_unverified_header(_strip_bearer(token))
    except Exception:
        header = {}
    return NodeResult(
        output_items=[
            {
                "valid": True,
                "claims": claims,
                "header": header,
                "algorithm": header.get("alg", params.algorithm),
            }
        ],
        metadata={"operation": "verify", "algorithm": header.get("alg", params.algorithm)},
    )


class JwtNode(BaseNode[JwtParams]):
    node_type = "jwt"
    display_name = "JWT"
    version = 1
    description = "Decode, sign, or verify HMAC (HS256/384/512) JSON Web Tokens."
    category = "Development"
    icon = "jwt"
    parameters_schema = JwtParams
    idempotency = "idempotent"
    operations: dict[str, dict[str, Any]] = {
        "decode": {
            "display_name": "Decode",
            "description": "Read the header and claims without verifying the signature.",
            "properties": ["token"],
            "required": ["token"],
            "idempotency": "idempotent",
            "retryable": True,
        },
        "sign": {
            "display_name": "Sign",
            "description": "Sign claims into a compact HS* JWT.",
            "properties": ["secret", "claims", "algorithm", "extra_headers"],
            "required": ["secret", "claims"],
            "idempotency": "idempotent",
            "retryable": True,
        },
        "verify": {
            "display_name": "Verify",
            "description": "Validate the signature and optional issuer/audience.",
            "properties": ["token", "secret", "issuer", "audience", "leeway_seconds"],
            "required": ["token", "secret"],
            "idempotency": "idempotent",
            "retryable": True,
        },
    }

    async def run(
        self,
        ctx: NodeContext,
        params: JwtParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        items = input_items or []
        if params.operation == "sign":
            return _jwt_sign(params, items)
        if params.operation == "verify":
            return _jwt_verify(params, items)
        return _jwt_decode(params, items)


# ---------------------------------------------------------------------------
# TOTP (RFC 6238)
# ---------------------------------------------------------------------------


class TotpParams(BaseModel):
    operation: Literal["generateSecret", "generate", "verify"] = "generate"
    secret: str = Field(default="", description="Base32 shared secret.")
    code: str = Field(default="", description="Code to verify (empty = first input item).")
    digits: int = Field(default=6, ge=6, le=8)
    step: int = Field(default=30, ge=1, le=300)
    algorithm: Literal["SHA1", "SHA256", "SHA512"] = "SHA1"
    timestamp: int = Field(
        default=0, ge=0, description="Unix time to use; 0 = the current time."
    )
    window: int = Field(
        default=1, ge=0, le=10, description="Neighbouring time steps accepted when verifying."
    )
    secret_bytes: int = Field(default=20, ge=10, le=64)

    @field_validator("operation", mode="before")
    @classmethod
    def _normalize_operation(cls, value: Any) -> Any:
        if isinstance(value, str):
            raw = value.strip()
            aliases = {
                "generatesecret": "generateSecret",
                "generate_secret": "generateSecret",
                "totp_generate_secret": "generateSecret",
                "totp_generate": "generate",
                "totp_verify": "verify",
            }
            return aliases.get(raw.lower(), raw)
        return value

    @field_validator("algorithm", mode="before")
    @classmethod
    def _normalize_algorithm(cls, value: Any) -> Any:
        if isinstance(value, str):
            raw = value.strip().upper().replace("-", "").replace("_", "")
            return raw
        return value


def _totp_now(timestamp: int) -> int:
    return int(timestamp or time.time())


def _b32_decode(secret: str) -> bytes:
    cleaned = "".join(str(secret or "").split()).replace("-", "").upper()
    if not cleaned:
        _fail("totp", "TOTP_SECRET_MISSING", "TOTP needs a base32 shared secret.")
    cleaned = cleaned.rstrip("=")
    if not re.fullmatch(r"[A-Z2-7]+", cleaned):
        _fail("totp", "TOTP_SECRET_INVALID", "TOTP secret must be base32 (A-Z, 2-7).")
    padded = cleaned + "=" * ((8 - len(cleaned) % 8) % 8)
    try:
        return base64.b32decode(padded, casefold=True)
    except Exception as exc:
        _fail("totp", "TOTP_SECRET_INVALID", "TOTP secret must be valid base32.")
        raise AssertionError("unreachable") from exc


def _hotp(key: bytes, counter: int, digits: int, algorithm: str) -> str:
    digest = hmac.new(key, struct.pack(">Q", counter), algorithm.lower()).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % (10**digits)).zfill(digits)


def _resolve_totp_secret(params: TotpParams, items: list[dict[str, Any]]) -> str:
    if params.secret.strip():
        return params.secret
    first = _first_item(items)
    if first is not None:
        for key in ("secret", "totp_secret", "totpSecret"):
            value = first.get(key)
            if isinstance(value, str) and value.strip():
                return value
    _fail(
        "totp",
        "TOTP_SECRET_MISSING",
        "TOTP needs a base32 shared secret. Reference one from the credential vault.",
    )
    raise AssertionError("unreachable")


def _resolve_totp_code(params: TotpParams, items: list[dict[str, Any]]) -> str:
    if params.code.strip():
        return params.code.strip()
    first = _first_item(items)
    if first is not None:
        for key in ("code", "token", "otp", "totp_code", "totpCode"):
            value = first.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    _fail("totp", "TOTP_CODE_MISSING", "TOTP verification needs a code.")
    raise AssertionError("unreachable")


def _generate_totp_secret(params: TotpParams) -> NodeResult:
    raw = secrets.token_bytes(params.secret_bytes)
    secret = base64.b32encode(raw).decode("ascii").rstrip("=")
    return NodeResult(
        output_items=[
            {
                "secret": secret,
                "encoding": "base32",
                "bytes": params.secret_bytes,
                "digits": params.digits,
                "step": params.step,
                "algorithm": params.algorithm,
            }
        ],
        metadata={"operation": "generateSecret"},
    )


def _generate_totp(params: TotpParams, items: list[dict[str, Any]]) -> NodeResult:
    key = _b32_decode(_resolve_totp_secret(params, items))
    now = _totp_now(params.timestamp)
    counter = now // params.step
    code = _hotp(key, counter, params.digits, params.algorithm)
    return NodeResult(
        output_items=[
            {
                "code": code,
                "counter": counter,
                "remaining_seconds": params.step - (now % params.step),
                "expires_at": (counter + 1) * params.step,
                "digits": params.digits,
                "step": params.step,
                "algorithm": params.algorithm,
            }
        ],
        metadata={"operation": "generate", "counter": counter},
    )


def _verify_totp(params: TotpParams, items: list[dict[str, Any]]) -> NodeResult:
    secret = _resolve_totp_secret(params, items)
    key = _b32_decode(secret)
    code = _resolve_totp_code(params, items)
    if not code.isdigit() or len(code) != params.digits:
        _fail(
            "totp",
            "TOTP_CODE_INVALID",
            f"TOTP code must be exactly {params.digits} digits.",
        )
    now = _totp_now(params.timestamp)
    base_counter = now // params.step
    for offset in range(-params.window, params.window + 1):
        counter = base_counter + offset
        if counter < 0:
            continue
        if hmac.compare_digest(code, _hotp(key, counter, params.digits, params.algorithm)):
            return NodeResult(
                output_items=[
                    {
                        "valid": True,
                        "window_offset": offset,
                        "counter": counter,
                        "algorithm": params.algorithm,
                    }
                ],
                metadata={"operation": "verify", "valid": True},
            )
    return NodeResult(
        output_items=[
            {
                "valid": False,
                "window_offset": None,
                "reason": "code_mismatch",
                "algorithm": params.algorithm,
            }
        ],
        metadata={"operation": "verify", "valid": False},
    )


class TotpNode(BaseNode[TotpParams]):
    node_type = "totp"
    display_name = "TOTP"
    version = 1
    description = "Generate a shared secret and RFC 6238 time-based one-time passwords."
    category = "Development"
    icon = "totp"
    parameters_schema = TotpParams
    idempotency = "conditionally_idempotent"
    operations: dict[str, dict[str, Any]] = {
        "generateSecret": {
            "display_name": "Generate Secret",
            "description": "Generate a random base32 TOTP shared secret.",
            "properties": ["secret_bytes", "digits", "step", "algorithm"],
            "required": [],
            "idempotency": "non-idempotent",
            "retryable": False,
        },
        "generate": {
            "display_name": "Generate Code",
            "description": "Generate the RFC 6238 code for the current (or given) time.",
            "properties": ["secret", "digits", "step", "algorithm", "timestamp"],
            "required": ["secret"],
            "idempotency": "conditionally_idempotent",
            "retryable": False,
        },
        "verify": {
            "display_name": "Verify Code",
            "description": "Check a code against the current and neighbouring windows.",
            "properties": ["secret", "code", "digits", "step", "algorithm", "timestamp", "window"],
            "required": ["secret", "code"],
            "idempotency": "idempotent",
            "retryable": True,
        },
    }

    async def run(
        self,
        ctx: NodeContext,
        params: TotpParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        items = input_items or []
        if params.operation == "generateSecret":
            return _generate_totp_secret(params)
        if params.operation == "verify":
            return _verify_totp(params, items)
        return _generate_totp(params, items)


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


PARITY_WEB_CRYPTO_NODES: list[type[BaseNode]] = [
    HtmlNode,
    JwtNode,
    TotpNode,
]


def register_parity_web_crypto_nodes() -> list[type[BaseNode]]:
    """Add the HTML/JWT/TOTP parity nodes to the global registry.

    Importing this module does not mutate the registry; the orchestrator (or a
    test) calls this once during startup.  Registration goes through the same
    ``register`` helper as built-in nodes so idempotency and ``node_type`` are
    validated consistently.
    """
    from app.nodes.registry import register

    for node_class in PARITY_WEB_CRYPTO_NODES:
        register(node_class)
    return list(PARITY_WEB_CRYPTO_NODES)

