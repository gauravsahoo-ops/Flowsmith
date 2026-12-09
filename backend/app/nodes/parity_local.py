"""Native implementations for catalog-only local/transform node keys.

The reference catalog contains a number of n8n core nodes that are pure local
operations (no vendor host, credential, or REST endpoint).  They were left
catalog-only because a generic HTTP adapter cannot execute them.  This module
implements the safe, dependency-light subset natively:

    limit, sort, remove_duplicates, summarize, split_in_batches,
    sticky_note, simulate, time_saved, i_calendar, move_binary_data,
    convert_to_file, extract_from_file, spreadsheet_file, edit_image,
    debug_helper

Everything is intentionally local: no network, no shell, no filesystem writes,
and no external service is called.  Large/unsupported formats (XLSX, ODS, RTF,
PDF) and unsafe operations (arbitrary command execution, OOM generation) fail
loudly with a typed ``NodeExecutionError`` rather than pretending to succeed.

Registration is opt-in so importing this module never mutates the global
registry by accident::

    from app.nodes.parity_local import register_parity_local_nodes
    register_parity_local_nodes()
"""

from __future__ import annotations

import asyncio
import base64
import csv
import io
import json
import mimetypes
import os
import random
import uuid
from datetime import date, datetime, timedelta, timezone
from functools import cmp_to_key
from typing import Any, Literal, NoReturn

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.engine.errors import NodeExecutionError
from app.engine.node_base import BaseNode, NodeContext, NodeResult

_MISSING = object()
_MAX_TEXT_BYTES = 10 * 1024 * 1024
_MAX_BINARY_BYTES = 20 * 1024 * 1024
_MAX_IMAGE_PIXELS = 40_000_000


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _fail(node_id: str, code: str, message: str) -> NoReturn:
    raise NodeExecutionError(message, code=code, node_id=node_id, retryable=False)


def _item(value: Any) -> dict[str, Any]:
    """Engine items are objects; preserve scalar input under ``value``."""
    return value if isinstance(value, dict) else {"value": value}


def _lookup(value: Any, path: str, *, disable_dot_notation: bool = False) -> Any:
    """Resolve a dot path, returning ``_MISSING`` when it does not exist."""
    if not path:
        return value
    if disable_dot_notation:
        return value.get(path, _MISSING) if isinstance(value, dict) else _MISSING
    current: Any = value
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return _MISSING
    return current


def _lookup_or(value: Any, path: str, default: Any = None) -> Any:
    found = _lookup(value, path)
    return default if found is _MISSING else found


def _set_path(target: dict[str, Any], path: str, value: Any) -> None:
    parts = [part for part in path.split(".") if part]
    if not parts:
        return
    current = target
    for part in parts[:-1]:
        child = current.get(part)
        if not isinstance(child, dict):
            child = {}
            current[part] = child
        current = child
    current[parts[-1]] = value


def _canonical(value: Any) -> str:
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return repr(value)


def _stringify(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (str, int, float)):
        return str(value)
    return json.dumps(value, ensure_ascii=False, default=str)


def _format_size(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.1f} MB"


def _make_binary_metadata(
    raw: bytes,
    file_name: str,
    mime_type: str | None = None,
) -> dict[str, Any]:
    """Build Flowsmith-compatible inline binary metadata (base64 ``data``)."""
    safe_name = os.path.basename(file_name or "data.bin") or "data.bin"
    _, extension = os.path.splitext(safe_name)
    guessed, _ = mimetypes.guess_type(safe_name)
    resolved_mime = mime_type or guessed or "application/octet-stream"
    return {
        "id": f"file_{uuid.uuid4().hex[:16]}",
        "fileName": safe_name,
        "fileExtension": extension.lstrip(".").lower() or "bin",
        "mimeType": resolved_mime,
        "fileSize": _format_size(len(raw)),
        "bytes": len(raw),
        "data": base64.b64encode(raw).decode("ascii"),
        "objectKey": "",
    }


def _binary_entry(item: dict[str, Any], property_name: str) -> Any:
    binary = item.get("binary")
    if not isinstance(binary, dict):
        return _MISSING
    if property_name in binary:
        return binary[property_name]
    return _lookup(binary, property_name)


def _bytes_from_binary_entry(
    entry: Any,
    node_id: str,
    ctx: NodeContext | None = None,
) -> bytes:
    if isinstance(entry, str):
        try:
            return _b64decode(entry)
        except ValueError as exc:
            _fail(node_id, "PARITY_BINARY_INVALID", f"Binary property is not valid Base64: {exc}")
    if not isinstance(entry, dict):
        _fail(node_id, "PARITY_BINARY_INVALID", "Binary property must be an object or Base64 string.")
    inline = entry.get("data")
    if isinstance(inline, str) and inline:
        try:
            return _b64decode(inline)
        except ValueError as exc:
            _fail(node_id, "PARITY_BINARY_INVALID", f"Binary data is not valid Base64: {exc}")
    # Fall back to the shared binary service only when metadata points at the
    # object store; inline data (the common local case) never touches the DB.
    if entry.get("objectKey") or entry.get("id"):
        try:
            from app.engine.binary_data import get_binary_data_buffer

            return get_binary_data_buffer(
                entry,
                user_id=getattr(ctx, "user_id", None),
                workspace_id=getattr(ctx, "workspace_id", None),
            )
        except Exception as exc:  # pragma: no cover - depends on object store
            _fail(node_id, "PARITY_BINARY_UNAVAILABLE", f"Binary data could not be read: {exc}")
    _fail(node_id, "PARITY_BINARY_EMPTY", "Binary property contains no data.")


def _b64decode(value: str) -> bytes:
    cleaned = str(value).strip()
    if cleaned.startswith("data:") and "," in cleaned:
        cleaned = cleaned.split(",", 1)[1]
    try:
        return base64.b64decode(cleaned, validate=True)
    except Exception as exc:
        raise ValueError(str(exc)) from exc


def _read_input_bytes(
    item: dict[str, Any],
    *,
    node_id: str,
    binary_property: str,
    source_field: str,
    data_is_base64: bool,
    ctx: NodeContext | None = None,
) -> bytes:
    """Read binary bytes from an item's binary map or a JSON/text field."""
    entry = _binary_entry(item, binary_property)
    if entry is not _MISSING:
        return _bytes_from_binary_entry(entry, node_id, ctx)

    raw_value: Any = _MISSING
    field = source_field
    if field:
        raw_value = _lookup(item, field)
    elif isinstance(item.get("base64"), str):
        raw_value = item["base64"]
        data_is_base64 = True
    elif isinstance(item.get("data"), str):
        raw_value = item["data"]
    elif isinstance(item.get("text"), str):
        raw_value = item["text"]
        data_is_base64 = False
    elif isinstance(item.get("content"), str):
        raw_value = item["content"]
        data_is_base64 = False

    if raw_value is _MISSING or raw_value is None:
        _fail(
            node_id,
            "PARITY_INPUT_MISSING",
            f"No binary property {binary_property!r} and no usable text field was supplied.",
        )

    if isinstance(raw_value, dict):
        inline = raw_value.get("data")
        if isinstance(inline, str):
            return _bytes_from_binary_entry(raw_value, node_id, ctx)
        raw_value = _stringify(raw_value)

    if not isinstance(raw_value, str):
        raw_value = _stringify(raw_value)

    if data_is_base64:
        try:
            return _b64decode(raw_value)
        except ValueError as exc:
            _fail(node_id, "PARITY_BASE64_INVALID", f"Input is not valid Base64: {exc}")
    return raw_value.encode("utf-8")


def _decode_text(raw: bytes, encoding: str, node_id: str) -> str:
    if len(raw) > _MAX_TEXT_BYTES:
        _fail(
            node_id,
            "PARITY_FILE_TOO_LARGE",
            f"Input is {len(raw)} bytes; the local text limit is {_MAX_TEXT_BYTES} bytes.",
        )
    try:
        return raw.decode(encoding or "utf-8")
    except (LookupError, UnicodeDecodeError) as exc:
        _fail(node_id, "PARITY_DECODE_ERROR", f"Could not decode input as {encoding!r}: {exc}")


def _csv_text(
    items: list[dict[str, Any]],
    *,
    fields: list[str],
    delimiter: str,
    include_header: bool,
) -> str:
    if not delimiter:
        raise ValueError("CSV delimiter must not be empty.")
    if len(delimiter) != 1:
        raise ValueError("CSV delimiter must be a single character.")
    if not items:
        return ""
    selected = list(fields)
    if not selected:
        seen: set[str] = set()
        for item in items:
            for key in item:
                if key == "binary":
                    continue
                if key not in seen:
                    seen.add(key)
                    selected.append(key)
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=delimiter, lineterminator="\n")
    if include_header:
        writer.writerow(selected)
    for item in items:
        source = _item(item)
        writer.writerow([_stringify(source.get(field)) for field in selected])
    return buffer.getvalue()


def _parse_csv_text(
    text: str,
    *,
    delimiter: str,
    has_header: bool,
    node_id: str,
) -> list[dict[str, Any]]:
    if not delimiter or len(delimiter) != 1:
        _fail(node_id, "PARITY_CSV_DELIMITER", "CSV delimiter must be a single character.")
    try:
        rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except csv.Error as exc:
        _fail(node_id, "PARITY_CSV_PARSE", f"CSV could not be parsed: {exc}")
    rows = [row for row in rows if row and any(cell != "" for cell in row)]
    if not rows:
        return []
    width = max(len(row) for row in rows)
    if has_header:
        raw_headers = rows[0]
        data_rows = rows[1:]
        headers: list[str] = []
        seen: set[str] = set()
        for index in range(width):
            name = raw_headers[index].strip() if index < len(raw_headers) else ""
            if not name:
                name = f"column_{index + 1}"
            unique = name
            suffix = 2
            while unique in seen:
                unique = f"{name}_{suffix}"
                suffix += 1
            seen.add(unique)
            headers.append(unique)
    else:
        data_rows = rows
        headers = [f"column_{index + 1}" for index in range(width)]
    output: list[dict[str, Any]] = []
    for row in data_rows:
        output.append(
            {
                headers[index]: (row[index] if index < len(row) else "")
                for index in range(len(headers))
            }
        )
    return output


def _xml_to_data(element: Any) -> Any:
    """Convert an ElementTree element to JSON-ish data (local names only)."""
    children = list(element)
    text = (element.text or "").strip()
    if not children:
        return text
    result: dict[str, Any] = {}
    for child in children:
        key = child.tag.rsplit("}", 1)[-1] if "}" in child.tag else child.tag
        value = _xml_to_data(child)
        if key in result:
            if not isinstance(result[key], list):
                result[key] = [result[key]]
            result[key].append(value)
        else:
            result[key] = value
    if text:
        result["#text"] = text
    return result


def _parse_ics_datetime(value: str, field: str, node_id: str) -> datetime:
    raw = (value or "").strip()
    if not raw:
        _fail(node_id, "PARITY_ICS_DATE", f"iCalendar event requires a {field} value.")
    candidate = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        try:
            parsed_date = date.fromisoformat(candidate)
        except ValueError as exc:
            _fail(
                node_id,
                "PARITY_ICS_DATE",
                f"{field.capitalize()} must be an ISO date/time, got {value!r}.",
            )
        parsed = datetime(parsed_date.year, parsed_date.month, parsed_date.day)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _ics_escape(value: Any) -> str:
    text = str(value or "")
    text = text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return text.replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n")


def _ics_param(value: Any) -> str:
    text = str(value or "").replace('"', "")
    if any(char in text for char in ",;:"):
        return f'"{text}"'
    return text


def _fold_ics_line(line: str) -> bytes:
    data = line.encode("utf-8")
    chunks: list[bytes] = []
    prefix = b""
    while len(data) > 75 - len(prefix):
        cut = 75 - len(prefix)
        while cut > 0 and (data[cut] & 0xC0) == 0x80:
            cut -= 1
        chunks.append(prefix + data[:cut])
        data = data[cut:]
        prefix = b" "
    chunks.append(prefix + data)
    return b"\r\n".join(chunks)


def _build_ics(
    *,
    title: str,
    start: str,
    end: str,
    all_day: bool,
    uid: str,
    dtstamp: datetime,
    description: str,
    location: str,
    url: str,
    status: str,
    sequence: int,
    organizer: dict[str, Any] | None,
    attendees: list[dict[str, Any]],
    recurrence_rule: str,
    busy_status: str,
    cal_name: str,
    latitude: str,
    longitude: str,
    node_id: str,
) -> str:
    start_dt = _parse_ics_datetime(start, "start", node_id)
    end_dt = _parse_ics_datetime(end, "end", node_id) if end else start_dt

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Flowsmith//Local iCalendar//EN",
        "CALSCALE:GREGORIAN",
    ]
    if cal_name:
        lines.append(f"X-WR-CALNAME:{_ics_escape(cal_name)}")
    lines.extend(["BEGIN:VEVENT", f"UID:{_ics_escape(uid)}", f"DTSTAMP:{dtstamp.strftime('%Y%m%dT%H%M%SZ')}"])

    if all_day:
        end_date = end_dt.date() + timedelta(days=1)
        lines.append(f"DTSTART;VALUE=DATE:{start_dt.strftime('%Y%m%d')}")
        lines.append(f"DTEND;VALUE=DATE:{end_date.strftime('%Y%m%d')}")
    else:
        lines.append(f"DTSTART:{start_dt.strftime('%Y%m%dT%H%M%SZ')}")
        lines.append(f"DTEND:{end_dt.strftime('%Y%m%dT%H%M%SZ')}")

    lines.append(f"SUMMARY:{_ics_escape(title)}")
    if description:
        lines.append(f"DESCRIPTION:{_ics_escape(description)}")
    if location:
        lines.append(f"LOCATION:{_ics_escape(location)}")
    if url:
        lines.append(f"URL:{_ics_escape(url)}")
    if status:
        lines.append(f"STATUS:{status}")
    if sequence:
        lines.append(f"SEQUENCE:{sequence}")
    if recurrence_rule:
        lines.append(f"RRULE:{recurrence_rule}")
    if busy_status:
        lines.append(f"X-MICROSOFT-CDO-BUSYSTATUS:{busy_status}")
    if latitude and longitude:
        lines.append(f"GEO:{latitude};{longitude}")
    if organizer:
        email = str(organizer.get("email") or "").strip()
        name = str(organizer.get("name") or "").strip()
        if email:
            param = f";CN={_ics_param(name)}" if name else ""
            lines.append(f"ORGANIZER{param}:mailto:{email}")
    for attendee in attendees:
        email = str(attendee.get("email") or "").strip()
        if not email:
            continue
        name = str(attendee.get("name") or "").strip()
        param = f";CN={_ics_param(name)}" if name else ""
        if attendee.get("rsvp"):
            param += ";RSVP=TRUE"
        lines.append(f"ATTENDEE{param}:mailto:{email}")

    lines.extend(["END:VEVENT", "END:VCALENDAR"])
    return "\r\n".join(_fold_ics_line(line).decode("utf-8") for line in lines) + "\r\n"


# ---------------------------------------------------------------------------
# Limit
# ---------------------------------------------------------------------------


class LimitParams(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="allow")

    max_items: int = Field(default=1, ge=1, alias="maxItems", description="Maximum number of items to emit.")
    keep: Literal["first", "last"] = Field(default="first", description="first or last items.")

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        value = dict(data)
        keep = value.get("keep")
        if keep in ("firstItems", "first", "First Items"):
            value["keep"] = "first"
        elif keep in ("lastItems", "last", "Last Items"):
            value["keep"] = "last"
        return value


class LimitNode(BaseNode[LimitParams]):
    node_type = "limit"
    display_name = "Limit"
    version = 1
    description = "Restrict the number of items passed through."
    category = "Transform"
    icon = "limit"
    parameters_schema = LimitParams

    async def run(
        self,
        ctx: NodeContext,
        params: LimitParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        if params.keep == "last":
            output = input_items[-params.max_items :]
        else:
            output = input_items[: params.max_items]
        return NodeResult(output_items=list(output), metadata={"input_count": len(input_items), "kept": len(output)})


# ---------------------------------------------------------------------------
# Sort
# ---------------------------------------------------------------------------


class SortField(BaseModel):
    model_config = ConfigDict(extra="allow")

    field: str = Field(min_length=1, description="Field or dot path to sort by.")
    order: Literal["ascending", "descending"] = "ascending"


class SortParams(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["simple", "random"] = "simple"
    sort_fields: list[SortField] = Field(default_factory=list)
    disable_dot_notation: bool = False
    seed: int | None = Field(default=None, description="Seed for random sorting.")

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        value = dict(data)
        # Legacy/simple callers: field + descending.
        if not value.get("sort_fields") and value.get("field"):
            value["sort_fields"] = [{
                "field": value["field"],
                "order": "descending" if value.get("descending") else "ascending",
            }]
        fields = value.get("sort_fields")
        if isinstance(fields, dict):
            fields = fields.get("sortField") or fields.get("values") or [fields]
            value["sort_fields"] = fields
        if isinstance(fields, list):
            normalized: list[Any] = []
            for entry in fields:
                if isinstance(entry, str):
                    normalized.append({"field": entry})
                elif isinstance(entry, dict):
                    item = dict(entry)
                    item.setdefault("field", item.get("fieldName") or item.get("name") or "")
                    order = str(item.get("order", "ascending")).lower()
                    item["order"] = "descending" if order in ("descending", "desc", "d") else "ascending"
                    normalized.append(item)
                else:
                    normalized.append(entry)
            value["sort_fields"] = normalized
        return value


def _ranked(value: Any) -> tuple[int, Any]:
    if isinstance(value, bool):
        return (0, int(value))
    if isinstance(value, (int, float)):
        return (1, float(value))
    if isinstance(value, str):
        return (2, value.casefold())
    return (3, _canonical(value))


def _compare_values(left: Any, right: Any) -> int:
    left_rank, left_value = _ranked(left)
    right_rank, right_value = _ranked(right)
    if left_rank != right_rank:
        return -1 if left_rank < right_rank else 1
    if left_value == right_value:
        return 0
    try:
        return -1 if left_value < right_value else 1
    except TypeError:
        return -1 if str(left_value) < str(right_value) else 1


class SortNode(BaseNode[SortParams]):
    node_type = "sort"
    display_name = "Sort"
    version = 1
    description = "Change item order by one or more fields, or randomly."
    category = "Transform"
    icon = "sort"
    parameters_schema = SortParams

    async def run(
        self,
        ctx: NodeContext,
        params: SortParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        items = list(input_items)
        if params.type == "random":
            rng = random.Random(params.seed)
            rng.shuffle(items)
            return NodeResult(output_items=items, metadata={"sort_type": "random"})

        if not params.sort_fields:
            _fail(self.node_type, "SORT_NO_FIELDS", "No sorting specified. Add at least one field to sort by.")

        for sort_field in params.sort_fields:
            found = any(
                _lookup(_item(item), sort_field.field, disable_dot_notation=params.disable_dot_notation)
                is not _MISSING
                for item in items
            )
            if not found:
                _fail(
                    self.node_type,
                    "SORT_FIELD_NOT_FOUND",
                    f"Couldn't find field {sort_field.field!r} in the input data.",
                )

        def compare(left_item: dict[str, Any], right_item: dict[str, Any]) -> int:
            left = _item(left_item)
            right = _item(right_item)
            for sort_field in params.sort_fields:
                left_value = _lookup(left, sort_field.field, disable_dot_notation=params.disable_dot_notation)
                right_value = _lookup(right, sort_field.field, disable_dot_notation=params.disable_dot_notation)
                left_missing = left_value is _MISSING
                right_missing = right_value is _MISSING
                if left_missing or right_missing:
                    if left_missing and right_missing:
                        continue
                    return 1 if left_missing else -1
                result = _compare_values(left_value, right_value)
                if result:
                    return result if sort_field.order == "ascending" else -result
            return 0

        return NodeResult(output_items=sorted(items, key=cmp_to_key(compare)))


# ---------------------------------------------------------------------------
# Remove Duplicates
# ---------------------------------------------------------------------------


class RemoveDuplicatesParams(BaseModel):
    model_config = ConfigDict(extra="allow")

    compare: Literal["all", "selected"] = "all"
    fields: list[str] = Field(default_factory=list, description="Fields used when compare='selected'.")
    keep: Literal["first", "last"] = "first"
    remove_other_fields: bool = False
    disable_dot_notation: bool = False

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        value = dict(data)
        fields = value.get("fields")
        if isinstance(fields, str):
            value["fields"] = [part.strip() for part in fields.split(",") if part.strip()]
        return value


class RemoveDuplicatesNode(BaseNode[RemoveDuplicatesParams]):
    node_type = "remove_duplicates"
    display_name = "Remove Duplicates"
    version = 1
    description = "Delete items with matching whole-item or selected-field values."
    category = "Transform"
    icon = "remove_duplicates"
    parameters_schema = RemoveDuplicatesParams
    output_handles = ["main", "kept", "discarded"]

    @staticmethod
    def _dedupe_key(item: dict[str, Any], params: RemoveDuplicatesParams) -> str:
        if params.compare == "selected":
            values = []
            for field in params.fields:
                value = _lookup(item, field, disable_dot_notation=params.disable_dot_notation)
                values.append(["__missing__"] if value is _MISSING else value)
            return _canonical(values)
        return _canonical(item)

    async def run(
        self,
        ctx: NodeContext,
        params: RemoveDuplicatesParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        if params.compare == "selected" and not params.fields:
            _fail(
                self.node_type,
                "DEDUPE_NO_FIELDS",
                "Remove Duplicates with compare='selected' needs at least one field.",
            )

        keys = [self._dedupe_key(_item(item), params) for item in input_items]
        keep_indexes: set[int] = set()
        if params.keep == "last":
            seen: set[str] = set()
            for index in range(len(input_items) - 1, -1, -1):
                if keys[index] not in seen:
                    seen.add(keys[index])
                    keep_indexes.add(index)
        else:
            seen = set()
            for index, key in enumerate(keys):
                if key not in seen:
                    seen.add(key)
                    keep_indexes.add(index)

        kept: list[dict[str, Any]] = []
        discarded: list[dict[str, Any]] = []
        for index, item in enumerate(input_items):
            if index in keep_indexes:
                output_item = item
                if params.remove_other_fields and params.compare == "selected":
                    source = _item(item)
                    output_item = {
                        field: source.get(field)
                        for field in params.fields
                        if field in source
                    }
                kept.append(output_item)
            else:
                discarded.append(item)

        return NodeResult(
            output_items=kept,
            output_by_handle={"main": kept, "kept": kept, "discarded": discarded},
            metadata={"input_count": len(input_items), "kept": len(kept), "discarded": len(discarded)},
        )


# ---------------------------------------------------------------------------
# Summarize
# ---------------------------------------------------------------------------


class SummarizeAggregation(BaseModel):
    model_config = ConfigDict(extra="allow")

    aggregation: Literal[
        "count", "count_unique", "sum", "average", "min", "max", "concatenate", "append"
    ] = "count"
    field: str = ""
    output_field: str = ""
    separator: str = ","
    include_empty: bool = False

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        value = dict(data)
        aggregation = str(value.get("aggregation", "count")).lower()
        aliases = {
            "countunique": "count_unique",
            "count unique": "count_unique",
            "avg": "average",
            "mean": "average",
        }
        value["aggregation"] = aliases.get(aggregation, aggregation)
        if not value.get("separator") and value.get("separate_by") is not None:
            value["separator"] = value["separate_by"]
        return value


class SummarizeParams(BaseModel):
    model_config = ConfigDict(extra="allow")

    group_by: list[str] = Field(default_factory=list)
    aggregations: list[SummarizeAggregation] = Field(default_factory=list)
    disable_dot_notation: bool = False
    skip_empty_group_fields: bool = False

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        value = dict(data)
        group_by = value.get("group_by")
        if group_by is None:
            group_by = value.get("fields_to_split_by")
        if isinstance(group_by, str):
            value["group_by"] = [part.strip() for part in group_by.split(",") if part.strip()]
        elif isinstance(group_by, list):
            value["group_by"] = group_by
        aggregations = value.get("aggregations")
        if aggregations is None:
            aggregations = value.get("fields_to_summarize")
        if isinstance(aggregations, dict):
            aggregations = aggregations.get("values") or aggregations.get("aggregations") or [aggregations]
        if isinstance(aggregations, list):
            value["aggregations"] = [
                {"field": entry} if isinstance(entry, str) else entry
                for entry in aggregations
            ]
        return value


def _numeric_values(values: list[Any], field: str) -> list[float]:
    numbers: list[float] = []
    for value in values:
        if value is None or value == "":
            continue
        if isinstance(value, bool):
            _fail(
                "summarize",
                "SUMMARY_NON_NUMERIC",
                f"Field {field!r} contains a boolean; numeric aggregation needs numbers.",
            )
        if isinstance(value, (int, float)):
            numbers.append(float(value))
            continue
        if isinstance(value, str):
            try:
                numbers.append(float(value.strip()))
                continue
            except ValueError:
                pass
        _fail(
            "summarize",
            "SUMMARY_NON_NUMERIC",
            f"Field {field!r} contains a non-numeric value ({value!r}).",
        )
    return numbers


class SummarizeNode(BaseNode[SummarizeParams]):
    node_type = "summarize"
    display_name = "Summarize"
    version = 1
    description = "Count, sum, average, min, max, concatenate, or collect values across items."
    category = "Transform"
    icon = "summarize"
    parameters_schema = SummarizeParams

    async def run(
        self,
        ctx: NodeContext,
        params: SummarizeParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        if not params.aggregations:
            _fail(
                self.node_type,
                "SUMMARY_NO_AGGREGATIONS",
                "Add at least one aggregation to summarize the input.",
            )

        output_names: set[str] = set()
        for aggregation in params.aggregations:
            name = aggregation.output_field or (
                f"{aggregation.aggregation}_{aggregation.field.replace('.', '_')}"
                if aggregation.field
                else aggregation.aggregation
            )
            if name in output_names:
                _fail(
                    self.node_type,
                    "SUMMARY_DUPLICATE_OUTPUT",
                    f"Two aggregations would write {name!r}; set a distinct output_field.",
                )
            output_names.add(name)

        groups: dict[str, dict[str, Any]] = {}
        for item in input_items:
            source = _item(item)
            group_values: list[Any] = []
            skip = False
            for field in params.group_by:
                value = _lookup(source, field, disable_dot_notation=params.disable_dot_notation)
                if value is _MISSING:
                    value = None
                if params.skip_empty_group_fields and (value is None or value == ""):
                    skip = True
                    break
                group_values.append(value)
            if skip:
                continue
            key = _canonical(group_values)
            group = groups.setdefault(key, {"values": group_values, "items": []})
            group["items"].append(source)

        if not params.group_by and not groups:
            groups["[]"] = {"values": [], "items": []}

        output_items: list[dict[str, Any]] = []
        for group in groups.values():
            group_items: list[dict[str, Any]] = group["items"]
            output: dict[str, Any] = {}
            for field, value in zip(params.group_by, group["values"]):
                output[field] = value
            for aggregation in params.aggregations:
                name = aggregation.output_field or (
                    f"{aggregation.aggregation}_{aggregation.field.replace('.', '_')}"
                    if aggregation.field
                    else aggregation.aggregation
                )
                values: list[Any] = []
                if aggregation.field:
                    for source in group_items:
                        value = _lookup(
                            source,
                            aggregation.field,
                            disable_dot_notation=params.disable_dot_notation,
                        )
                        if value is _MISSING:
                            value = None
                        if not aggregation.include_empty and (value is None or value == ""):
                            continue
                        values.append(value)
                else:
                    values = [1] * len(group_items)

                if aggregation.aggregation == "count":
                    result: Any = len(values) if aggregation.field else len(group_items)
                elif aggregation.aggregation == "count_unique":
                    result = len({_canonical(value) for value in values})
                elif aggregation.aggregation == "append":
                    result = list(values)
                elif aggregation.aggregation == "concatenate":
                    result = aggregation.separator.join(_stringify(value) for value in values)
                elif aggregation.aggregation == "sum":
                    result = sum(_numeric_values(values, aggregation.field))
                elif aggregation.aggregation == "average":
                    numbers = _numeric_values(values, aggregation.field)
                    result = (sum(numbers) / len(numbers)) if numbers else None
                elif aggregation.aggregation == "min":
                    numbers = _numeric_values(values, aggregation.field)
                    result = min(numbers) if numbers else None
                else:  # max
                    numbers = _numeric_values(values, aggregation.field)
                    result = max(numbers) if numbers else None
                output[name] = result
            output_items.append(output)

        return NodeResult(output_items=output_items, metadata={"groups": len(output_items)})


# ---------------------------------------------------------------------------
# Split In Batches
# ---------------------------------------------------------------------------


class SplitInBatchesParams(BaseModel):
    model_config = ConfigDict(extra="allow")

    batch_size: int = Field(default=10, ge=1, description="Number of items per batch.")
    mode: Literal["all_batches", "single_batch"] = "all_batches"
    batch_index: int = Field(default=0, ge=0, description="Batch to emit in single_batch mode.")
    batch_field: str = Field(default="batch", min_length=1)
    include_empty: bool = False


class SplitInBatchesNode(BaseNode[SplitInBatchesParams]):
    node_type = "split_in_batches"
    display_name = "Split In Batches"
    version = 1
    description = "Slice input items into batches for controlled batch processing."
    category = "Flow"
    icon = "split_in_batches"
    parameters_schema = SplitInBatchesParams
    output_handles = ["main"]

    async def run(
        self,
        ctx: NodeContext,
        params: SplitInBatchesParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        items = list(input_items)
        batches = [
            items[index : index + params.batch_size]
            for index in range(0, len(items), params.batch_size)
        ]
        if not batches and params.include_empty:
            batches = [[]]

        if params.mode == "single_batch":
            if params.batch_index >= len(batches):
                _fail(
                    self.node_type,
                    "BATCH_INDEX_OUT_OF_RANGE",
                    f"batch_index {params.batch_index} is outside {len(batches)} available batch(es).",
                )
            selected = batches[params.batch_index]
            return NodeResult(
                output_items=list(selected),
                metadata={
                    "batch_index": params.batch_index,
                    "batch_size": params.batch_size,
                    "total_batches": len(batches),
                    "item_count": len(selected),
                },
            )

        output = [
            {
                params.batch_field: list(batch),
                "batch_index": index,
                "batch_size": params.batch_size,
                "item_count": len(batch),
            }
            for index, batch in enumerate(batches)
        ]
        return NodeResult(
            output_items=output,
            metadata={
                "batch_size": params.batch_size,
                "total_batches": len(batches),
                "item_count": len(items),
            },
        )


# ---------------------------------------------------------------------------
# Sticky Note
# ---------------------------------------------------------------------------


class StickyNoteParams(BaseModel):
    model_config = ConfigDict(extra="allow")

    content: str = Field(default="", description="Annotation text (never executed).")
    height: int = Field(default=100, ge=1)
    width: int = Field(default=200, ge=1)
    color: str = "yellow"

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        if isinstance(data, dict) and not data.get("content") and data.get("note"):
            value = dict(data)
            value["content"] = value["note"]
            return value
        return data


class StickyNoteNode(BaseNode[StickyNoteParams]):
    node_type = "sticky_note"
    display_name = "Sticky Note"
    version = 1
    description = "Canvas annotation; execution passes input items through unchanged."
    category = "Flow"
    icon = "sticky_note"
    parameters_schema = StickyNoteParams

    async def run(
        self,
        ctx: NodeContext,
        params: StickyNoteParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        return NodeResult(
            output_items=list(input_items),
            metadata={
                "sticky_note": {
                    "content": params.content,
                    "height": params.height,
                    "width": params.width,
                    "color": params.color,
                }
            },
        )


# ---------------------------------------------------------------------------
# Simulate (hidden test helper in n8n)
# ---------------------------------------------------------------------------


class SimulateParams(BaseModel):
    model_config = ConfigDict(extra="allow")

    output: Literal["all", "specify", "custom"] = "all"
    number_of_items: int = Field(default=1, ge=1)
    json_output: Any = None
    execution_duration_ms: int = Field(default=0, ge=0, le=30_000)
    subtitle: str = ""
    icon: str = ""

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        value = dict(data)
        if "number_of_items" not in value and "numberOfItems" in value:
            value["number_of_items"] = value["numberOfItems"]
        if "execution_duration_ms" not in value and "executionDuration" in value:
            value["execution_duration_ms"] = value["executionDuration"]
        if "json_output" not in value and "jsonOutput" in value:
            value["json_output"] = value["jsonOutput"]
        return value


class SimulateNode(BaseNode[SimulateParams]):
    node_type = "simulate"
    display_name = "Simulate"
    version = 1
    description = "Return all input, a prefix of it, or custom JSON as a test double."
    category = "Flow"
    icon = "simulate"
    parameters_schema = SimulateParams

    async def run(
        self,
        ctx: NodeContext,
        params: SimulateParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        if params.output == "specify":
            output = list(input_items[: params.number_of_items])
        elif params.output == "custom":
            payload = params.json_output
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except json.JSONDecodeError as exc:
                    _fail(
                        self.node_type,
                        "SIMULATE_INVALID_JSON",
                        f"Custom JSON could not be parsed: {exc.msg} (line {exc.lineno}, column {exc.colno}).",
                    )
            if payload is None:
                _fail(
                    self.node_type,
                    "SIMULATE_NO_JSON",
                    "Custom output needs json_output (an object, array, or JSON string).",
                )
            if not isinstance(payload, list):
                payload = [payload]
            output = [_item(entry) for entry in payload]
        else:
            output = list(input_items)

        if params.execution_duration_ms > 0:
            await asyncio.sleep(params.execution_duration_ms / 1000.0)
        return NodeResult(
            output_items=output,
            metadata={
                "simulated": True,
                "output": params.output,
                "execution_duration_ms": params.execution_duration_ms,
            },
        )


# ---------------------------------------------------------------------------
# Track Time Saved
# ---------------------------------------------------------------------------


class TimeSavedParams(BaseModel):
    model_config = ConfigDict(extra="allow")

    mode: Literal["once", "per_item"] = "once"
    minutes_saved: float = Field(default=0, ge=0, description="Minutes saved by this execution path.")

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        value = dict(data)
        mode = value.get("mode")
        if mode == "perItem":
            value["mode"] = "per_item"
        if "minutes_saved" not in value and "minutesSaved" in value:
            value["minutes_saved"] = value["minutesSaved"]
        return value


class TimeSavedNode(BaseNode[TimeSavedParams]):
    node_type = "time_saved"
    display_name = "Track Time Saved"
    version = 1
    description = "Record minutes saved in execution metadata and pass items through."
    category = "Transform"
    icon = "time_saved"
    parameters_schema = TimeSavedParams

    async def run(
        self,
        ctx: NodeContext,
        params: TimeSavedParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        minutes = params.minutes_saved * len(input_items) if params.mode == "per_item" else params.minutes_saved
        return NodeResult(
            output_items=list(input_items),
            metadata={"timeSaved": {"minutes": minutes}, "time_saved_minutes": minutes},
        )


# ---------------------------------------------------------------------------
# iCalendar
# ---------------------------------------------------------------------------


class Organizer(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str = ""
    email: str = ""


class Attendee(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str = ""
    email: str = ""
    rsvp: bool = False


class ICalendarParams(BaseModel):
    model_config = ConfigDict(extra="allow")

    operation: Literal["create_event"] = "create_event"
    title: str = ""
    start: str = Field(description="ISO start date/time (naive values are treated as UTC).")
    end: str = Field(default="", description="ISO end date/time; defaults to start.")
    all_day: bool = False
    binary_property: str = Field(default="data", min_length=1)
    file_name: str = "event.ics"
    description: str = ""
    location: str = ""
    url: str = ""
    uid: str = ""
    organizer: Organizer | None = None
    attendees: list[Attendee] = Field(default_factory=list)
    recurrence_rule: str = ""
    status: Literal["CONFIRMED", "CANCELLED", "TENTATIVE"] = "CONFIRMED"
    sequence: int = Field(default=0, ge=0)
    busy_status: Literal["BUSY", "TENTATIVE", ""] = ""
    cal_name: str = ""
    latitude: str = ""
    longitude: str = ""
    dtstamp: str = Field(default="", description="Optional ISO timestamp for reproducible output.")

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        value = dict(data)
        if value.get("operation") in ("createEventFile", "execute"):
            value["operation"] = "create_event"
        if "all_day" not in value and "allDay" in value:
            value["all_day"] = value["allDay"]
        if "binary_property" not in value and "binaryPropertyName" in value:
            value["binary_property"] = value["binaryPropertyName"]
        attendees = value.get("attendees")
        if isinstance(attendees, dict):
            value["attendees"] = attendees.get("attendeeValues") or attendees.get("values") or []
        return value


class ICalendarNode(BaseNode[ICalendarParams]):
    node_type = "i_calendar"
    display_name = "iCalendar"
    version = 1
    description = "Generate an RFC 5545 .ics event file in memory."
    category = "Transform"
    icon = "i_calendar"
    parameters_schema = ICalendarParams

    async def run(
        self,
        ctx: NodeContext,
        params: ICalendarParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        dtstamp = (
            _parse_ics_datetime(params.dtstamp, "dtstamp", self.node_type)
            if params.dtstamp
            else datetime.now(timezone.utc)
        )
        text = _build_ics(
            title=params.title,
            start=params.start,
            end=params.end,
            all_day=params.all_day,
            uid=params.uid or f"{uuid.uuid4()}@flowsmith",
            dtstamp=dtstamp,
            description=params.description,
            location=params.location,
            url=params.url,
            status=params.status,
            sequence=params.sequence,
            organizer=params.organizer.model_dump() if params.organizer else None,
            attendees=[attendee.model_dump() for attendee in params.attendees],
            recurrence_rule=params.recurrence_rule,
            busy_status=params.busy_status,
            cal_name=params.cal_name,
            latitude=params.latitude,
            longitude=params.longitude,
            node_id=self.node_type,
        )
        raw = text.encode("utf-8")
        metadata = _make_binary_metadata(raw, params.file_name or "event.ics", "text/calendar")
        return NodeResult(
            output_items=[{
                "success": True,
                "ics": text,
                "fileName": metadata["fileName"],
                "mimeType": metadata["mimeType"],
                "size_bytes": len(raw),
                "binary": {params.binary_property: metadata},
            }],
            metadata={"mime_type": "text/calendar", "bytes": len(raw)},
        )


# ---------------------------------------------------------------------------
# Move Binary Data
# ---------------------------------------------------------------------------


class MoveBinaryDataParams(BaseModel):
    model_config = ConfigDict(extra="allow")

    operation: Literal["binaryToJson", "jsonToBinary"] = "binaryToJson"
    binary_property: str = Field(default="data", min_length=1)
    json_property: str = Field(default="data", min_length=1)
    set_all_data: bool = True
    json_parse: bool = False
    keep_as_base64: bool = False
    keep_source: bool = False
    convert_all_data: bool = True
    data_is_base64: bool = False
    use_raw_data: bool = False
    encoding: str = "utf-8"
    file_name: str = ""
    mime_type: str = ""

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        value = dict(data)
        aliases = {
            "mode": "operation",
            "sourceKey": "json_property",
            "destinationKey": "json_property",
            "setAllData": "set_all_data",
            "convertAllData": "convert_all_data",
            "keepAsBase64": "keep_as_base64",
            "keepSource": "keep_source",
            "dataIsBase64": "data_is_base64",
            "useRawData": "use_raw_data",
            "fileName": "file_name",
            "mimeType": "mime_type",
        }
        for source, target in aliases.items():
            if target not in value and source in value:
                value[target] = value[source]
        return value


class MoveBinaryDataNode(BaseNode[MoveBinaryDataParams]):
    node_type = "move_binary_data"
    display_name = "Convert to/from Binary Data"
    version = 1
    description = "Move data between inline Base64 binary metadata and JSON properties."
    category = "Transform"
    icon = "move_binary_data"
    parameters_schema = MoveBinaryDataParams

    async def run(
        self,
        ctx: NodeContext,
        params: MoveBinaryDataParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        output_items: list[dict[str, Any]] = []
        for item in input_items:
            source = _item(item)
            binary = dict(source.get("binary") or {}) if isinstance(source.get("binary"), dict) else {}

            if params.operation == "binaryToJson":
                entry = _binary_entry(source, params.binary_property)
                if entry is _MISSING:
                    _fail(
                        self.node_type,
                        "BINARY_PROPERTY_NOT_FOUND",
                        f"Binary property {params.binary_property!r} was not found on the item.",
                    )
                raw = _bytes_from_binary_entry(entry, self.node_type, ctx)
                try:
                    text = raw.decode(params.encoding or "utf-8")
                except (LookupError, UnicodeDecodeError) as exc:
                    _fail(
                        self.node_type,
                        "BINARY_DECODE_ERROR",
                        f"Binary data could not be decoded as {params.encoding!r}: {exc}",
                    )
                if params.set_all_data:
                    try:
                        parsed = json.loads(text)
                    except json.JSONDecodeError as exc:
                        _fail(
                            self.node_type,
                            "BINARY_JSON_INVALID",
                            f"Binary data is not valid JSON: {exc.msg} (line {exc.lineno}).",
                        )
                    if not isinstance(parsed, dict):
                        _fail(
                            self.node_type,
                            "BINARY_JSON_NOT_OBJECT",
                            "set_all_data requires the binary content to be a JSON object.",
                        )
                    output = dict(parsed)
                else:
                    output = dict(source)
                    value: Any = base64.b64encode(raw).decode("ascii") if params.keep_as_base64 else text
                    if params.json_parse:
                        try:
                            value = json.loads(value)
                        except json.JSONDecodeError as exc:
                            _fail(
                                self.node_type,
                                "BINARY_JSON_INVALID",
                                f"Binary data is not valid JSON: {exc.msg} (line {exc.lineno}).",
                            )
                    _set_path(output, params.json_property, value)
                if params.keep_source:
                    output["binary"] = binary
                else:
                    binary.pop(params.binary_property, None)
                    if binary:
                        output["binary"] = binary
                    else:
                        output.pop("binary", None)
            else:
                value: Any = source if params.convert_all_data else _lookup(source, params.json_property)
                if value is _MISSING:
                    _fail(
                        self.node_type,
                        "JSON_PROPERTY_NOT_FOUND",
                        f"JSON property {params.json_property!r} was not found on the item.",
                    )
                if params.data_is_base64:
                    if not isinstance(value, str):
                        _fail(
                            self.node_type,
                            "BINARY_BASE64_SOURCE",
                            "data_is_base64 requires the source value to be a Base64 string.",
                        )
                    try:
                        raw = _b64decode(value)
                    except ValueError as exc:
                        _fail(self.node_type, "BINARY_BASE64_INVALID", f"Source is not valid Base64: {exc}")
                elif params.use_raw_data and isinstance(value, str):
                    raw = value.encode(params.encoding or "utf-8")
                else:
                    raw = json.dumps(value, ensure_ascii=False, default=str).encode(params.encoding or "utf-8")

                resolved_name = params.file_name
                if not resolved_name:
                    resolved_name = "data.json" if params.mime_type in ("", "application/json") else "data.bin"
                resolved_mime = params.mime_type or (
                    "application/json" if not params.use_raw_data else "application/octet-stream"
                )
                binary[params.binary_property] = _make_binary_metadata(raw, resolved_name, resolved_mime)
                output = dict(source)
                output["binary"] = binary
                if not params.keep_source:
                    if params.convert_all_data:
                        output = {key: value for key, value in output.items() if key == "binary"}
                    else:
                        _unset_path(output, params.json_property)
            output_items.append(output)
        return NodeResult(output_items=output_items)


def _unset_path(target: dict[str, Any], path: str) -> None:
    parts = [part for part in path.split(".") if part]
    if not parts:
        return
    current: Any = target
    for part in parts[:-1]:
        if not isinstance(current, dict) or part not in current:
            return
        current = current[part]
    if isinstance(current, dict):
        current.pop(parts[-1], None)


# ---------------------------------------------------------------------------
# Convert to File
# ---------------------------------------------------------------------------


class ConvertToFileParams(BaseModel):
    model_config = ConfigDict(extra="allow")

    operation: Literal[
        "csv", "toJson", "toText", "toBinary", "html", "iCal", "xls", "xlsx", "ods", "rtf"
    ] = "csv"
    binary_property: str = Field(default="data", min_length=1)
    file_name: str = ""
    delimiter: str = ","
    include_header: bool = True
    fields: list[str] = Field(default_factory=list)
    source_field: str = ""
    line_separator: str = "\n"
    encoding: str = "utf-8"

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        value = dict(data)
        if "binary_property" not in value and "binaryPropertyName" in value:
            value["binary_property"] = value["binaryPropertyName"]
        if "file_name" not in value and "fileName" in value:
            value["file_name"] = value["fileName"]
        fields = value.get("fields")
        if isinstance(fields, str):
            value["fields"] = [part.strip() for part in fields.split(",") if part.strip()]
        return value


class ConvertToFileNode(BaseNode[ConvertToFileParams]):
    node_type = "convert_to_file"
    display_name = "Convert to File"
    version = 1
    description = "Convert JSON items to CSV, JSON, or plain-text binary data."
    category = "Transform"
    icon = "convert_to_file"
    parameters_schema = ConvertToFileParams

    async def run(
        self,
        ctx: NodeContext,
        params: ConvertToFileParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        items = list(input_items)
        default_names = {
            "csv": "data.csv",
            "toJson": "data.json",
            "toText": "data.txt",
            "toBinary": "data.bin",
        }
        mime_types = {
            "csv": "text/csv",
            "toJson": "application/json",
            "toText": "text/plain",
            "toBinary": "application/octet-stream",
        }
        if params.operation not in default_names:
            _fail(
                self.node_type,
                "CONVERT_UNSUPPORTED_FORMAT",
                f"Operation {params.operation!r} is not available locally; "
                "supported operations are csv, toJson, toText, and toBinary.",
            )

        if params.operation == "csv":
            try:
                text = _csv_text(
                    [_item(item) for item in items],
                    fields=params.fields,
                    delimiter=params.delimiter,
                    include_header=params.include_header,
                )
            except ValueError as exc:
                _fail(self.node_type, "CONVERT_CSV_OPTIONS", str(exc))
            raw = text.encode(params.encoding or "utf-8")
        elif params.operation == "toJson":
            raw = json.dumps(items, ensure_ascii=False, indent=2, default=str).encode(params.encoding or "utf-8")
        elif params.operation == "toText":
            if params.source_field:
                values = [_lookup_or(_item(item), params.source_field, "") for item in items]
            else:
                values = [_stringify(item) for item in items]
            raw = params.line_separator.join(_stringify(value) for value in values).encode(
                params.encoding or "utf-8"
            )
        else:  # toBinary
            if params.source_field and items:
                value = _lookup_or(_item(items[0]), params.source_field, "")
                raw = (_stringify(value)).encode(params.encoding or "utf-8")
            else:
                raw = json.dumps(items, ensure_ascii=False, default=str).encode(params.encoding or "utf-8")

        name = params.file_name or default_names[params.operation]
        metadata = _make_binary_metadata(raw, name, mime_types[params.operation])
        return NodeResult(
            output_items=[{
                "success": True,
                "fileName": metadata["fileName"],
                "mimeType": metadata["mimeType"],
                "size_bytes": len(raw),
                "base64": base64.b64encode(raw).decode("ascii"),
                "binary": {params.binary_property: metadata},
            }],
            metadata={"operation": params.operation, "bytes": len(raw)},
        )


# ---------------------------------------------------------------------------
# Extract from File
# ---------------------------------------------------------------------------


class ExtractFromFileParams(BaseModel):
    model_config = ConfigDict(extra="allow")

    operation: Literal[
        "csv", "fromJson", "text", "xml", "fromIcs", "html", "pdf", "rtf",
        "xls", "xlsx", "ods", "binaryToProperty",
    ] = "csv"
    binary_property: str = Field(default="data", min_length=1)
    source_field: str = ""
    data_is_base64: bool = True
    encoding: str = "utf-8"
    delimiter: str = ","
    header_row: bool = True

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        value = dict(data)
        if "binary_property" not in value and "binaryPropertyName" in value:
            value["binary_property"] = value["binaryPropertyName"]
        if "header_row" not in value and "headerRow" in value:
            value["header_row"] = value["headerRow"]
        return value


class ExtractFromFileNode(BaseNode[ExtractFromFileParams]):
    node_type = "extract_from_file"
    display_name = "Extract from File"
    version = 1
    description = "Extract items from CSV, JSON, text, or XML binary data."
    category = "Transform"
    icon = "extract_from_file"
    parameters_schema = ExtractFromFileParams

    async def run(
        self,
        ctx: NodeContext,
        params: ExtractFromFileParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        supported = {"csv", "fromJson", "text", "xml"}
        if params.operation not in supported:
            _fail(
                self.node_type,
                "EXTRACT_UNSUPPORTED_FORMAT",
                f"Operation {params.operation!r} is not available locally; "
                "supported operations are csv, fromJson, text, and xml.",
            )
        if not input_items:
            _fail(self.node_type, "EXTRACT_NO_INPUT", "Extract from File needs an input item.")

        output_items: list[dict[str, Any]] = []
        for item in input_items:
            raw = _read_input_bytes(
                _item(item),
                node_id=self.node_type,
                binary_property=params.binary_property,
                source_field=params.source_field,
                data_is_base64=params.data_is_base64,
                ctx=ctx,
            )
            text = _decode_text(raw, params.encoding, self.node_type)
            if params.operation == "csv":
                output_items.extend(
                    _parse_csv_text(
                        text,
                        delimiter=params.delimiter,
                        has_header=params.header_row,
                        node_id=self.node_type,
                    )
                )
            elif params.operation == "fromJson":
                try:
                    parsed = json.loads(text)
                except json.JSONDecodeError as exc:
                    _fail(
                        self.node_type,
                        "EXTRACT_JSON_INVALID",
                        f"Input is not valid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno}).",
                    )
                if isinstance(parsed, list):
                    output_items.extend(_item(entry) for entry in parsed)
                else:
                    output_items.append(_item(parsed))
            elif params.operation == "text":
                output_items.append({"text": text})
            else:  # xml
                if not text.strip():
                    _fail(self.node_type, "EXTRACT_XML_EMPTY", "XML input is empty.")
                try:
                    from defusedxml.ElementTree import fromstring as safe_fromstring

                    root = safe_fromstring(text.encode("utf-8"))
                except Exception as exc:
                    _fail(self.node_type, "EXTRACT_XML_INVALID", f"XML could not be parsed: {exc}")
                tag = root.tag.rsplit("}", 1)[-1] if "}" in root.tag else root.tag
                output_items.append({tag: _xml_to_data(root)})

        return NodeResult(output_items=output_items, metadata={"operation": params.operation})


# ---------------------------------------------------------------------------
# Spreadsheet File (CSV only)
# ---------------------------------------------------------------------------


class SpreadsheetFileParams(BaseModel):
    model_config = ConfigDict(extra="allow")

    operation: Literal["to_file", "from_file", "create", "read", "update", "delete"] = "from_file"
    format: str = "csv"
    binary_property: str = Field(default="data", min_length=1)
    file_name: str = ""
    delimiter: str = ","
    header_row: bool = True
    include_header: bool = True
    fields: list[str] = Field(default_factory=list)
    source_field: str = ""
    data_is_base64: bool = True
    encoding: str = "utf-8"

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        value = dict(data)
        if "binary_property" not in value and "binaryPropertyName" in value:
            value["binary_property"] = value["binaryPropertyName"]
        if "header_row" not in value and "headerRow" in value:
            value["header_row"] = value["headerRow"]
        fields = value.get("fields")
        if isinstance(fields, str):
            value["fields"] = [part.strip() for part in fields.split(",") if part.strip()]
        return value


class SpreadsheetFileNode(BaseNode[SpreadsheetFileParams]):
    node_type = "spreadsheet_file"
    display_name = "Spreadsheet File"
    version = 1
    description = "Read or create CSV spreadsheet binaries."
    category = "Transform"
    icon = "spreadsheet_file"
    parameters_schema = SpreadsheetFileParams

    async def run(
        self,
        ctx: NodeContext,
        params: SpreadsheetFileParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        if str(params.format or "csv").lower() != "csv":
            _fail(
                self.node_type,
                "SPREADSHEET_UNSUPPORTED_FORMAT",
                f"Spreadsheet format {params.format!r} is not available locally; only csv is supported.",
            )
        operation = params.operation
        if operation in ("to_file", "create"):
            try:
                text = _csv_text(
                    [_item(item) for item in input_items],
                    fields=params.fields,
                    delimiter=params.delimiter,
                    include_header=params.include_header,
                )
            except ValueError as exc:
                _fail(self.node_type, "SPREADSHEET_CSV_OPTIONS", str(exc))
            raw = text.encode(params.encoding or "utf-8")
            metadata = _make_binary_metadata(raw, params.file_name or "spreadsheet.csv", "text/csv")
            return NodeResult(
                output_items=[{
                    "success": True,
                    "fileName": metadata["fileName"],
                    "mimeType": metadata["mimeType"],
                    "size_bytes": len(raw),
                    "base64": base64.b64encode(raw).decode("ascii"),
                    "binary": {params.binary_property: metadata},
                }]
            )
        if operation in ("from_file", "read"):
            if not input_items:
                _fail(self.node_type, "SPREADSHEET_NO_INPUT", "Spreadsheet read needs an input item.")
            output: list[dict[str, Any]] = []
            for item in input_items:
                raw = _read_input_bytes(
                    _item(item),
                    node_id=self.node_type,
                    binary_property=params.binary_property,
                    source_field=params.source_field,
                    data_is_base64=params.data_is_base64,
                    ctx=ctx,
                )
                text = _decode_text(raw, params.encoding, self.node_type)
                output.extend(
                    _parse_csv_text(
                        text,
                        delimiter=params.delimiter,
                        has_header=params.header_row,
                        node_id=self.node_type,
                    )
                )
            return NodeResult(output_items=output)
        _fail(
            self.node_type,
            "SPREADSHEET_UNSUPPORTED_OPERATION",
            f"Spreadsheet File operation {operation!r} is not supported locally; use to_file/create or from_file/read.",
        )


# ---------------------------------------------------------------------------
# Edit Image
# ---------------------------------------------------------------------------


class EditImageParams(BaseModel):
    model_config = ConfigDict(extra="allow")

    operation: Literal[
        "resize", "crop", "rotate", "blur", "border", "composite", "create",
        "draw", "shear", "text", "transparent",
    ] = "resize"
    binary_property: str = Field(default="data", min_length=1)
    output_binary_property: str = Field(default="data", min_length=1)
    source_field: str = ""
    data_is_base64: bool = True
    width: int | None = Field(default=None, ge=1)
    height: int | None = Field(default=None, ge=1)
    x: int = Field(default=0, ge=0)
    y: int = Field(default=0, ge=0)
    angle: float = 0
    blur_radius: float = Field(default=5, ge=0)
    keep_aspect_ratio: bool = True
    only_if_larger: bool = False
    expand: bool = True
    output_format: Literal["auto", "png", "jpeg", "webp"] = "auto"
    quality: int = Field(default=85, ge=1, le=100)
    file_name: str = ""

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        value = dict(data)
        if value.get("operation") == "ignoreAspectRatio":
            value["keep_aspect_ratio"] = False
            value["operation"] = "resize"
        if "output_format" not in value and "format" in value:
            value["output_format"] = value["format"]
        if "blur_radius" not in value and "blurRadius" in value:
            value["blur_radius"] = value["blurRadius"]
        if "output_binary_property" not in value and "binaryPropertyName" in value:
            value["output_binary_property"] = value["binaryPropertyName"]
        return value


class EditImageNode(BaseNode[EditImageParams]):
    node_type = "edit_image"
    display_name = "Edit Image"
    version = 1
    description = "Resize, crop, rotate, or blur an image and optionally convert its format."
    category = "Transform"
    icon = "edit_image"
    parameters_schema = EditImageParams

    async def run(
        self,
        ctx: NodeContext,
        params: EditImageParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        if params.operation not in ("resize", "crop", "rotate", "blur"):
            _fail(
                self.node_type,
                "IMAGE_UNSUPPORTED_OPERATION",
                f"Image operation {params.operation!r} is not available locally; "
                "supported operations are resize, crop, rotate, and blur.",
            )
        try:
            from PIL import Image, ImageFilter
        except ImportError as exc:  # pragma: no cover - Pillow is a dependency
            _fail(self.node_type, "IMAGE_LIBRARY_MISSING", "Edit Image requires Pillow.")

        output_items: list[dict[str, Any]] = []
        for item in input_items:
            source = _item(item)
            raw = _read_input_bytes(
                source,
                node_id=self.node_type,
                binary_property=params.binary_property,
                source_field=params.source_field,
                data_is_base64=params.data_is_base64,
                ctx=ctx,
            )
            if len(raw) > _MAX_BINARY_BYTES:
                _fail(
                    self.node_type,
                    "IMAGE_TOO_LARGE",
                    f"Image is {len(raw)} bytes; the local limit is {_MAX_BINARY_BYTES} bytes.",
                )
            try:
                image = Image.open(io.BytesIO(raw))
                image.load()
            except Exception as exc:
                _fail(self.node_type, "IMAGE_DECODE_ERROR", f"Input is not a readable image: {exc}")
            width, height = image.size
            if width * height > _MAX_IMAGE_PIXELS:
                _fail(
                    self.node_type,
                    "IMAGE_DIMENSIONS_TOO_LARGE",
                    f"Image is {width}x{height}; the local limit is {_MAX_IMAGE_PIXELS} pixels.",
                )

            original_format = (image.format or "").lower()
            original_name = ""
            entry = _binary_entry(source, params.binary_property)
            if isinstance(entry, dict):
                original_name = str(entry.get("fileName") or "")

            if params.operation == "resize":
                image = self._resize(image, params)
            elif params.operation == "crop":
                image = self._crop(image, params)
            elif params.operation == "rotate":
                if params.angle:
                    image = image.rotate(
                        params.angle,
                        expand=params.expand,
                        fillcolor=(0, 0, 0, 0) if image.mode == "RGBA" else (255, 255, 255),
                    )
            else:  # blur
                image = image.filter(ImageFilter.GaussianBlur(params.blur_radius))

            fmt = params.output_format
            if fmt == "auto":
                fmt = original_format if original_format in ("png", "jpeg", "webp") else "png"
            extension = "jpg" if fmt == "jpeg" else fmt
            buffer = io.BytesIO()
            try:
                if fmt == "jpeg":
                    converted = image.convert("RGB") if image.mode in ("RGBA", "LA", "P") else image
                    converted.save(buffer, "JPEG", quality=params.quality)
                    mime = "image/jpeg"
                elif fmt == "webp":
                    image.save(buffer, "WEBP", quality=params.quality)
                    mime = "image/webp"
                else:
                    image.save(buffer, "PNG")
                    mime = "image/png"
            except Exception as exc:
                _fail(self.node_type, "IMAGE_ENCODE_ERROR", f"Image could not be encoded: {exc}")
            raw_output = buffer.getvalue()

            if params.file_name:
                output_name = params.file_name
            else:
                stem = os.path.splitext(original_name)[0] if original_name else "image"
                output_name = f"{stem}.{extension}"
            metadata = _make_binary_metadata(raw_output, output_name, mime)
            output = dict(source)
            binary = dict(source.get("binary") or {}) if isinstance(source.get("binary"), dict) else {}
            binary[params.output_binary_property] = metadata
            output["binary"] = binary
            output["fileName"] = metadata["fileName"]
            output["mimeType"] = mime
            output["size_bytes"] = len(raw_output)
            output_items.append(output)

        return NodeResult(output_items=output_items)

    @staticmethod
    def _resize(image: Any, params: EditImageParams) -> Any:
        from PIL import Image

        width, height = image.size
        if params.width is None and params.height is None:
            _fail("edit_image", "IMAGE_RESIZE_SIZE", "Resize requires width and/or height.")
        if params.keep_aspect_ratio:
            requested_w = params.width or width
            requested_h = params.height or height
            scale = min(requested_w / width, requested_h / height)
            if params.only_if_larger and scale >= 1:
                return image
            new_size = (max(1, round(width * scale)), max(1, round(height * scale)))
        else:
            new_size = (params.width or width, params.height or height)
            if params.only_if_larger and new_size[0] <= width and new_size[1] <= height:
                return image
        return image.resize(new_size, Image.Resampling.LANCZOS)

    @staticmethod
    def _crop(image: Any, params: EditImageParams) -> Any:
        if params.width is None or params.height is None:
            _fail("edit_image", "IMAGE_CROP_SIZE", "Crop requires width and height.")
        width, height = image.size
        if params.x + params.width > width or params.y + params.height > height:
            _fail(
                "edit_image",
                "IMAGE_CROP_BOUNDS",
                f"Crop box ({params.x},{params.y},{params.width},{params.height}) "
                f"exceeds the {width}x{height} image.",
            )
        return image.crop((params.x, params.y, params.x + params.width, params.y + params.height))


# ---------------------------------------------------------------------------
# Debug Helper
# ---------------------------------------------------------------------------


class DebugHelperParams(BaseModel):
    model_config = ConfigDict(extra="allow")

    category: Literal["doNothing", "throwError", "randomData", "oom"] = "throwError"
    throw_error_message: str = "Node has thrown an error"
    random_data_type: Literal[
        "user", "email", "address", "creditCard", "uuid", "macAddress", "ipv4",
        "ipv6", "latLong", "semver", "url", "nanoid",
    ] = "user"
    random_data_count: int = Field(default=10, ge=1, le=1000)
    random_data_seed: str = ""
    random_data_single_array: bool = False
    nanoid_alphabet: str = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    nanoid_length: int = Field(default=16, ge=1, le=256)

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        value = dict(data)
        aliases = {
            "throwErrorMessage": "throw_error_message",
            "randomDataType": "random_data_type",
            "randomDataCount": "random_data_count",
            "randomDataSeed": "random_data_seed",
            "randomDataSingleArray": "random_data_single_array",
            "nanoidAlphabet": "nanoid_alphabet",
            "nanoidLength": "nanoid_length",
        }
        for source, target in aliases.items():
            if target not in value and source in value:
                value[target] = value[source]
        return value


def _luhn_number(rng: random.Random) -> str:
    digits = [rng.randint(0, 9) for _ in range(15)]
    digits[0] = rng.randint(2, 6)
    total = 0
    for index, digit in enumerate(digits):
        value = digit * 2 if index % 2 == 0 else digit
        total += value - 9 if value > 9 else value
    digits.append((10 - total % 10) % 10)
    return "".join(str(digit) for digit in digits)


def _random_debug_item(data_type: str, rng: random.Random, params: DebugHelperParams) -> dict[str, Any]:
    first_names = ["Ada", "Grace", "Alan", "Linus", "Margaret", "Dennis", "Barbara", "Ken"]
    last_names = ["Lovelace", "Hopper", "Turing", "Torvalds", "Hamilton", "Ritchie", "Liskov", "Thompson"]
    cities = ["Springfield", "Riverton", "Fairview", "Greenville", "Clinton", "Madison"]
    countries = ["US", "GB", "DE", "FR", "CA", "AU"]
    domains = ["example.com", "example.org", "test.invalid", "mail.example"]
    first = rng.choice(first_names)
    last = rng.choice(last_names)
    email = f"{first.lower()}.{last.lower()}{rng.randint(1, 99)}@{rng.choice(domains)}"
    if data_type == "user":
        return {
            "firstName": first,
            "lastName": last,
            "name": f"{first} {last}",
            "email": email,
            "phone": f"+1-{rng.randint(200, 999)}-{rng.randint(100, 999)}-{rng.randint(1000, 9999)}",
            "address": {
                "street": f"{rng.randint(1, 9999)} {rng.choice(['Main', 'Oak', 'Maple', 'Cedar'])} St",
                "city": rng.choice(cities),
                "state": rng.choice(["CA", "NY", "TX", "WA", "MA"]),
                "zip": f"{rng.randint(10000, 99999)}",
                "country": rng.choice(countries),
            },
        }
    if data_type == "email":
        return {"email": email}
    if data_type == "address":
        return {
            "street": f"{rng.randint(1, 9999)} {rng.choice(['Main', 'Oak', 'Maple', 'Cedar'])} St",
            "city": rng.choice(cities),
            "state": rng.choice(["CA", "NY", "TX", "WA", "MA"]),
            "zip": f"{rng.randint(10000, 99999)}",
            "country": rng.choice(countries),
        }
    if data_type == "creditCard":
        return {
            "number": _luhn_number(rng),
            "type": rng.choice(["visa", "mastercard", "amex"]),
            "expiry": f"{rng.randint(1, 12):02d}/{rng.randint(27, 35)}",
            "cvv": f"{rng.randint(100, 999)}",
        }
    if data_type == "uuid":
        return {"uuid": str(uuid.UUID(int=rng.getrandbits(128), version=4))}
    if data_type == "macAddress":
        return {"macAddress": ":".join(f"{rng.randint(0, 255):02x}" for _ in range(6))}
    if data_type == "ipv4":
        return {"ipv4": ".".join(str(rng.randint(1, 254)) for _ in range(4))}
    if data_type == "ipv6":
        return {"ipv6": ":".join(f"{rng.randint(0, 0xFFFF):04x}" for _ in range(8))}
    if data_type == "latLong":
        return {
            "latitude": round(rng.uniform(-90, 90), 6),
            "longitude": round(rng.uniform(-180, 180), 6),
        }
    if data_type == "semver":
        return {"version": f"{rng.randint(1, 10)}.{rng.randint(0, 20)}.{rng.randint(0, 100)}"}
    if data_type == "url":
        return {"url": f"https://{rng.choice(['app', 'www', 'api'])}.{rng.choice(domains)}/{rng.choice(['users', 'items', 'docs'])}/{rng.randint(1, 9999)}"}
    alphabet = params.nanoid_alphabet or "0123456789abcdefghijklmnopqrstuvwxyz"
    return {"nanoid": "".join(rng.choice(alphabet) for _ in range(params.nanoid_length))}


class DebugHelperNode(BaseNode[DebugHelperParams]):
    node_type = "debug_helper"
    display_name = "DebugHelper"
    version = 1
    description = "Intentionally do nothing, throw an error, or generate random test data."
    category = "Development"
    icon = "debug_helper"
    parameters_schema = DebugHelperParams

    async def run(
        self,
        ctx: NodeContext,
        params: DebugHelperParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        if params.category == "doNothing":
            return NodeResult(output_items=list(input_items))
        if params.category == "throwError":
            _fail(self.node_type, "DEBUG_HELPER_THROWN_ERROR", params.throw_error_message)
        if params.category == "oom":
            _fail(
                self.node_type,
                "DEBUG_HELPER_OOM_UNSUPPORTED",
                "Out-of-memory generation is disabled; it can crash the worker process.",
            )

        rng = random.Random(params.random_data_seed) if params.random_data_seed else random.Random()
        generated = [
            _random_debug_item(params.random_data_type, rng, params)
            for _ in range(params.random_data_count)
        ]
        if params.random_data_single_array:
            return NodeResult(
                output_items=[{"generatedItems": generated}],
                metadata={"generated": len(generated), "data_type": params.random_data_type},
            )
        return NodeResult(
            output_items=generated,
            metadata={"generated": len(generated), "data_type": params.random_data_type},
        )


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


PARITY_LOCAL_NODES: list[type[BaseNode]] = [
    LimitNode,
    SortNode,
    RemoveDuplicatesNode,
    SummarizeNode,
    SplitInBatchesNode,
    StickyNoteNode,
    SimulateNode,
    TimeSavedNode,
    ICalendarNode,
    MoveBinaryDataNode,
    ConvertToFileNode,
    ExtractFromFileNode,
    SpreadsheetFileNode,
    EditImageNode,
    DebugHelperNode,
]


def register_parity_local_nodes() -> list[type[BaseNode]]:
    """Add every native parity node to the global registry.

    Importing this module does not mutate the registry; the orchestrator (or a
    test) calls this once during startup.  Registration goes through the same
    ``register`` helper as built-in nodes so idempotency and ``node_type`` are
    validated consistently.
    """
    from app.nodes.registry import register

    for node_class in PARITY_LOCAL_NODES:
        register(node_class)
    return list(PARITY_LOCAL_NODES)
