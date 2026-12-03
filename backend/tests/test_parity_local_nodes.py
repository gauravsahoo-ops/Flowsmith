"""Native local/transform parity nodes (phase 27 workstream 6).

Every implemented key is exercised with representative data, and the paths that
must not silently succeed (bad JSON, bad Base64, missing image/CSV options,
unsafe debug helper modes, unsupported file formats) are pinned to explicit
``NodeExecutionError`` failures.
"""

from __future__ import annotations

import base64
import csv
import io
import json

import pytest
from pydantic import ValidationError

from app.engine.errors import NodeExecutionError
from app.nodes.parity_local import (
    PARITY_LOCAL_NODES,
    ConvertToFileNode,
    DebugHelperNode,
    EditImageNode,
    ExtractFromFileNode,
    ICalendarNode,
    LimitNode,
    MoveBinaryDataNode,
    RemoveDuplicatesNode,
    SimulateNode,
    SortNode,
    SplitInBatchesNode,
    SpreadsheetFileNode,
    StickyNoteNode,
    SummarizeNode,
    TimeSavedNode,
    _make_binary_metadata,
    register_parity_local_nodes,
)
from app.nodes.registry import NODE_REGISTRY, _load_builtin_nodes

_load_builtin_nodes()
register_parity_local_nodes()


@pytest.fixture(scope="session", autouse=True)
def _pg_harness() -> None:
    """These local node tests never touch the database."""


@pytest.fixture(autouse=True)
def _clean_db() -> None:
    """Override the shared DB cleanup fixture; nothing here uses PostgreSQL."""


def _params(node_class, **kwargs):
    return node_class.parameters_schema.model_validate(kwargs)


async def _run(node_class, items, **kwargs):
    return await node_class().run(None, _params(node_class, **kwargs), items)


def _binary(raw: bytes, name: str = "data.bin", mime: str | None = None) -> dict:
    return {"binary": {"data": _make_binary_metadata(raw, name, mime)}}


def _base64_text(result) -> str:
    item = result.output_items[0]
    return base64.b64decode(item["base64"]).decode("utf-8")


# ---------------------------------------------------------------------------
# Registration and unsupported keys
# ---------------------------------------------------------------------------


def test_all_implemented_nodes_register_once():
    keys = {node.node_type for node in PARITY_LOCAL_NODES}
    assert keys == {
        "limit",
        "sort",
        "remove_duplicates",
        "summarize",
        "split_in_batches",
        "sticky_note",
        "simulate",
        "time_saved",
        "i_calendar",
        "move_binary_data",
        "convert_to_file",
        "extract_from_file",
        "spreadsheet_file",
        "edit_image",
        "debug_helper",
    }
    for key in keys:
        assert key in NODE_REGISTRY
    # The helper is intentionally idempotent.
    register_parity_local_nodes()
    assert all(node.node_type in NODE_REGISTRY for node in PARITY_LOCAL_NODES)


def test_unsafe_or_non_local_keys_are_not_implemented():
    for key in ("execute_command", "form", "execution_data", "flow", "ai_transform"):
        assert key not in {node.node_type for node in PARITY_LOCAL_NODES}


# ---------------------------------------------------------------------------
# Limit
# ---------------------------------------------------------------------------


async def test_limit_keeps_first_and_last():
    items = [{"n": index} for index in range(5)]
    first = await _run(LimitNode, items, max_items=2, keep="first")
    last = await _run(LimitNode, items, max_items=2, keep="last")
    assert [item["n"] for item in first.output_items] == [0, 1]
    assert [item["n"] for item in last.output_items] == [3, 4]
    assert first.metadata["input_count"] == 5


async def test_limit_accepts_vendor_values_and_rejects_zero():
    result = await _run(LimitNode, [{"n": 1}], maxItems=5, keep="firstItems")
    assert result.output_items == [{"n": 1}]
    with pytest.raises(ValidationError):
        _params(LimitNode, max_items=0)


# ---------------------------------------------------------------------------
# Sort
# ---------------------------------------------------------------------------


async def test_sort_simple_is_case_insensitive_and_stable():
    result = await _run(
        SortNode,
        [{"name": "b", "n": 1}, {"name": "A", "n": 2}, {"name": "a", "n": 3}],
        sort_fields=[{"field": "name"}],
    )
    assert [item["name"] for item in result.output_items] == ["A", "a", "b"]
    assert result.output_items[0]["n"] == 2


async def test_sort_multiple_fields_and_descending():
    items = [
        {"dept": "eng", "age": 40},
        {"dept": "eng", "age": 30},
        {"dept": "sales", "age": 50},
    ]
    result = await _run(
        SortNode,
        items,
        sort_fields=[
            {"field": "dept", "order": "ascending"},
            {"field": "age", "order": "descending"},
        ],
    )
    assert [(item["dept"], item["age"]) for item in result.output_items] == [
        ("eng", 40),
        ("eng", 30),
        ("sales", 50),
    ]


async def test_sort_nested_path_and_legacy_field():
    result = await _run(
        SortNode,
        [{"profile": {"rank": 2}}, {"profile": {"rank": 1}}],
        sort_fields=[{"field": "profile.rank"}],
    )
    assert [item["profile"]["rank"] for item in result.output_items] == [1, 2]

    legacy = await _run(SortNode, [{"n": 1}, {"n": 2}], field="n", descending=True)
    assert [item["n"] for item in legacy.output_items] == [2, 1]


async def test_sort_random_is_seeded_and_repeatable():
    items = [{"n": index} for index in range(10)]
    first = await _run(SortNode, items, type="random", seed=7)
    second = await _run(SortNode, items, type="random", seed=7)
    assert first.output_items == second.output_items
    assert sorted(item["n"] for item in first.output_items) == list(range(10))


async def test_sort_missing_field_and_empty_fields_fail():
    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(SortNode, [{"n": 1}], sort_fields=[{"field": "missing"}])
    assert exc_info.value.code == "SORT_FIELD_NOT_FOUND"
    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(SortNode, [{"n": 1}], sort_fields=[])
    assert exc_info.value.code == "SORT_NO_FIELDS"


# ---------------------------------------------------------------------------
# Remove Duplicates
# ---------------------------------------------------------------------------


async def test_remove_duplicates_selected_fields_keep_first_and_report_discarded():
    items = [
        {"id": 1, "version": "a"},
        {"id": 1, "version": "b"},
        {"id": 2, "version": "c"},
    ]
    result = await _run(
        RemoveDuplicatesNode,
        items,
        compare="selected",
        fields=["id"],
        keep="first",
    )
    assert result.output_items == [{"id": 1, "version": "a"}, {"id": 2, "version": "c"}]
    assert result.output_by_handle["discarded"] == [{"id": 1, "version": "b"}]


async def test_remove_duplicates_keep_last_and_all_fields():
    items = [{"id": 1, "v": 1}, {"id": 1, "v": 1}, {"id": 2, "v": 2}]
    result = await _run(RemoveDuplicatesNode, items, keep="last")
    assert result.output_items == [{"id": 1, "v": 1}, {"id": 2, "v": 2}]
    # An exact duplicate is represented by the later item when keeping last.
    assert result.metadata == {"input_count": 3, "kept": 2, "discarded": 1}


async def test_remove_duplicates_requires_fields_for_selected_mode():
    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(RemoveDuplicatesNode, [{"id": 1}], compare="selected", fields=[])
    assert exc_info.value.code == "DEDUPE_NO_FIELDS"


async def test_remove_duplicates_missing_selected_field_is_distinct():
    result = await _run(
        RemoveDuplicatesNode,
        [{"id": 1}, {"other": 2}],
        compare="selected",
        fields=["id"],
    )
    assert len(result.output_items) == 2


# ---------------------------------------------------------------------------
# Summarize
# ---------------------------------------------------------------------------


async def test_summarize_groups_and_all_aggregations():
    items = [
        {"country": "US", "amount": 10, "name": "a"},
        {"country": "US", "amount": 20, "name": "b"},
        {"country": "CA", "amount": 5, "name": "c"},
    ]
    result = await _run(
        SummarizeNode,
        items,
        group_by=["country"],
        aggregations=[
            {"aggregation": "count", "output_field": "n"},
            {"aggregation": "sum", "field": "amount", "output_field": "total"},
            {"aggregation": "average", "field": "amount", "output_field": "avg"},
            {"aggregation": "min", "field": "amount", "output_field": "low"},
            {"aggregation": "max", "field": "amount", "output_field": "high"},
            {"aggregation": "concatenate", "field": "name", "separator": "|", "output_field": "names"},
            {"aggregation": "append", "field": "amount", "output_field": "values"},
            {"aggregation": "count_unique", "field": "name", "output_field": "unique_names"},
        ],
    )
    by_country = {item["country"]: item for item in result.output_items}
    assert by_country["US"] == {
        "country": "US",
        "n": 2,
        "total": 30.0,
        "avg": 15.0,
        "low": 10.0,
        "high": 20.0,
        "names": "a|b",
        "values": [10, 20],
        "unique_names": 2,
    }
    assert by_country["CA"]["n"] == 1
    assert result.metadata["groups"] == 2


async def test_summarize_without_groups_returns_one_item():
    result = await _run(
        SummarizeNode,
        [{"v": 1}, {"v": 2}],
        aggregations=[{"aggregation": "sum", "field": "v"}],
    )
    assert result.output_items == [{"sum_v": 3.0}]


async def test_summarize_errors_are_explicit():
    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(SummarizeNode, [], aggregations=[])
    assert exc_info.value.code == "SUMMARY_NO_AGGREGATIONS"

    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(
            SummarizeNode,
            [{"v": "not-a-number"}],
            aggregations=[{"aggregation": "sum", "field": "v"}],
        )
    assert exc_info.value.code == "SUMMARY_NON_NUMERIC"

    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(
            SummarizeNode,
            [{"v": 1}],
            aggregations=[
                {"aggregation": "count", "output_field": "same"},
                {"aggregation": "count", "output_field": "same"},
            ],
        )
    assert exc_info.value.code == "SUMMARY_DUPLICATE_OUTPUT"


# ---------------------------------------------------------------------------
# Split In Batches
# ---------------------------------------------------------------------------


async def test_split_in_batches_all_batches_and_single_batch():
    items = [{"n": index} for index in range(5)]
    result = await _run(SplitInBatchesNode, items, batch_size=2)
    assert result.metadata["total_batches"] == 3
    assert [batch["item_count"] for batch in result.output_items] == [2, 2, 1]
    assert result.output_items[1]["batch"] == [{"n": 2}, {"n": 3}]

    selected = await _run(
        SplitInBatchesNode, items, batch_size=2, mode="single_batch", batch_index=1
    )
    assert selected.output_items == [{"n": 2}, {"n": 3}]
    assert selected.metadata["batch_index"] == 1


async def test_split_in_batches_out_of_range_and_empty():
    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(
            SplitInBatchesNode, [{"n": 1}], batch_size=5, mode="single_batch", batch_index=1
        )
    assert exc_info.value.code == "BATCH_INDEX_OUT_OF_RANGE"

    empty = await _run(SplitInBatchesNode, [], batch_size=5, include_empty=True)
    assert empty.output_items[0]["batch"] == []


# ---------------------------------------------------------------------------
# Sticky Note / Simulate / Time Saved
# ---------------------------------------------------------------------------


async def test_sticky_note_passes_items_through_and_records_metadata():
    items = [{"id": 1}]
    result = await _run(StickyNoteNode, items, content="Remember this", color="blue")
    assert result.output_items == items
    assert result.output_items is not items
    assert result.metadata["sticky_note"]["content"] == "Remember this"


async def test_simulate_all_specify_and_custom():
    items = [{"n": 1}, {"n": 2}]
    all_result = await _run(SimulateNode, items, output="all")
    assert all_result.output_items == items
    assert all_result.metadata["simulated"] is True

    specified = await _run(SimulateNode, items, output="specify", number_of_items=1)
    assert specified.output_items == [{"n": 1}]

    custom = await _run(
        SimulateNode, items, output="custom", json_output='[{"x": 1}, "scalar"]'
    )
    assert custom.output_items == [{"x": 1}, {"value": "scalar"}]


async def test_simulate_invalid_json_fails_loudly():
    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(SimulateNode, [], output="custom", json_output="{not json")
    assert exc_info.value.code == "SIMULATE_INVALID_JSON"

    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(SimulateNode, [], output="custom", json_output=None)
    assert exc_info.value.code == "SIMULATE_NO_JSON"


async def test_time_saved_once_and_per_item():
    items = [{"id": 1}, {"id": 2}, {"id": 3}]
    once = await _run(TimeSavedNode, items, mode="once", minutes_saved=5)
    assert once.output_items == items
    assert once.metadata["timeSaved"]["minutes"] == 5

    per_item = await _run(TimeSavedNode, items, mode="perItem", minutes_saved=2)
    assert per_item.metadata["time_saved_minutes"] == 6


# ---------------------------------------------------------------------------
# iCalendar
# ---------------------------------------------------------------------------


async def test_icalendar_generates_timed_event_binary():
    result = await _run(
        ICalendarNode,
        [],
        title="Planning, review",
        start="2026-01-02T10:00:00Z",
        end="2026-01-02T11:00:00Z",
        description="Line one\nLine two",
        location="Room; 4",
        uid="event-1@example",
        dtstamp="2026-01-01T00:00:00Z",
        organizer={"name": "Ada", "email": "ada@example.com"},
        attendees=[{"name": "Bob", "email": "bob@example.com", "rsvp": True}],
    )
    text = result.output_items[0]["ics"]
    assert text.startswith("BEGIN:VCALENDAR\r\n")
    assert "UID:event-1@example\r\n" in text
    assert "DTSTART:20260102T100000Z\r\n" in text
    assert "DTEND:20260102T110000Z\r\n" in text
    assert "SUMMARY:Planning\\, review\r\n" in text
    assert "DESCRIPTION:Line one\\nLine two\r\n" in text
    assert "LOCATION:Room\\; 4\r\n" in text
    assert "ORGANIZER;CN=Ada:mailto:ada@example.com\r\n" in text
    assert "ATTENDEE;CN=Bob;RSVP=TRUE:mailto:bob@example.com\r\n" in text
    meta = result.output_items[0]["binary"]["data"]
    assert meta["mimeType"] == "text/calendar"
    assert base64.b64decode(meta["data"]).decode() == text


async def test_icalendar_all_day_event_and_line_folding():
    result = await _run(
        ICalendarNode,
        [],
        title="Holiday",
        start="2026-07-04",
        all_day=True,
        description="x" * 200,
        dtstamp="2026-01-01T00:00:00Z",
    )
    text = result.output_items[0]["ics"]
    assert "DTSTART;VALUE=DATE:20260704\r\n" in text
    assert "DTEND;VALUE=DATE:20260705\r\n" in text
    assert all(len(line.encode("utf-8")) <= 75 for line in text.split("\r\n"))


async def test_icalendar_rejects_bad_dates():
    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(ICalendarNode, [], start="not-a-date")
    assert exc_info.value.code == "PARITY_ICS_DATE"


# ---------------------------------------------------------------------------
# Move Binary Data
# ---------------------------------------------------------------------------


async def test_json_to_binary_and_back_round_trip():
    payload = {"hello": "world", "n": 2}
    to_binary = await _run(
        MoveBinaryDataNode,
        [{"payload": payload}],
        operation="jsonToBinary",
        json_property="payload",
        convert_all_data=False,
        keep_source=True,
        file_name="payload.json",
        mime_type="application/json",
    )
    item = to_binary.output_items[0]
    assert item["payload"] == payload
    meta = item["binary"]["data"]
    assert meta["fileName"] == "payload.json"
    assert json.loads(base64.b64decode(meta["data"])) == payload

    back = await _run(
        MoveBinaryDataNode,
        [item],
        operation="binaryToJson",
        binary_property="data",
        set_all_data=True,
    )
    assert back.output_items == [payload]


async def test_binary_to_json_single_key_and_invalid_base64():
    raw = json.dumps({"a": 1}).encode()
    item = _binary(raw, "a.json", "application/json")
    result = await _run(
        MoveBinaryDataNode,
        [item],
        operation="binaryToJson",
        set_all_data=False,
        json_property="parsed",
        json_parse=True,
    )
    assert result.output_items[0]["parsed"] == {"a": 1}
    assert "binary" not in result.output_items[0]

    invalid = {"binary": {"data": {"data": "not-base64!!"}}}
    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(MoveBinaryDataNode, [invalid], operation="binaryToJson")
    assert exc_info.value.code == "PARITY_BINARY_INVALID"


async def test_json_to_binary_invalid_base64_source():
    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(
            MoveBinaryDataNode,
            [{"data": "not-base64!!"}],
            operation="jsonToBinary",
            convert_all_data=False,
            data_is_base64=True,
        )
    assert exc_info.value.code == "BINARY_BASE64_INVALID"


# ---------------------------------------------------------------------------
# Convert to File
# ---------------------------------------------------------------------------


async def test_convert_to_csv_quotes_and_headers():
    result = await _run(
        ConvertToFileNode,
        [{"name": "Ada", "note": "a,b"}, {"name": "Bob", "note": "line\nbreak"}],
        operation="csv",
    )
    text = _base64_text(result)
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == ["name", "note"]
    assert rows[1] == ["Ada", "a,b"]
    assert rows[2] == ["Bob", "line\nbreak"]
    assert result.output_items[0]["binary"]["data"]["mimeType"] == "text/csv"


async def test_convert_to_json_text_and_binary():
    items = [{"name": "Ada"}, {"name": "Bob"}]
    json_result = await _run(ConvertToFileNode, items, operation="toJson")
    assert json.loads(_base64_text(json_result)) == items

    text_result = await _run(ConvertToFileNode, items, operation="toText", source_field="name")
    assert _base64_text(text_result) == "Ada\nBob"

    binary_result = await _run(
        ConvertToFileNode, items, operation="toBinary", source_field="name"
    )
    assert _base64_text(binary_result) == "Ada"


async def test_convert_to_file_rejects_unavailable_formats():
    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(ConvertToFileNode, [{"a": 1}], operation="xlsx")
    assert exc_info.value.code == "CONVERT_UNSUPPORTED_FORMAT"


# ---------------------------------------------------------------------------
# Extract from File
# ---------------------------------------------------------------------------


async def test_extract_csv_with_and_without_header():
    raw = b"name,age\nAda,36\nBob,40\n"
    result = await _run(
        ExtractFromFileNode, [_binary(raw, "people.csv", "text/csv")], operation="csv"
    )
    assert result.output_items == [
        {"name": "Ada", "age": "36"},
        {"name": "Bob", "age": "40"},
    ]

    no_header = await _run(
        ExtractFromFileNode,
        [{"text": raw.decode()}],
        operation="csv",
        source_field="text",
        data_is_base64=False,
        header_row=False,
    )
    assert no_header.output_items[0] == {"column_1": "name", "column_2": "age"}


async def test_extract_json_text_and_xml():
    json_result = await _run(
        ExtractFromFileNode,
        [{"text": '{"a": 1, "items": [2, 3]}'}],
        operation="fromJson",
        source_field="text",
        data_is_base64=False,
    )
    assert json_result.output_items == [{"a": 1, "items": [2, 3]}]

    json_list = await _run(
        ExtractFromFileNode,
        [{"text": '[{"a": 1}, 2]'}],
        operation="fromJson",
        source_field="text",
        data_is_base64=False,
    )
    assert json_list.output_items == [{"a": 1}, {"value": 2}]

    text_result = await _run(
        ExtractFromFileNode,
        [_binary(b"hello", "a.txt", "text/plain")],
        operation="text",
    )
    assert text_result.output_items == [{"text": "hello"}]

    xml_result = await _run(
        ExtractFromFileNode,
        [_binary(b"<root><item>1</item><item>2</item></root>", "a.xml", "application/xml")],
        operation="xml",
    )
    assert xml_result.output_items == [{"root": {"item": ["1", "2"]}}]


async def test_extract_invalid_json_and_unsupported_format_fail():
    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(
            ExtractFromFileNode,
            [{"text": "{bad"}],
            operation="fromJson",
            source_field="text",
            data_is_base64=False,
        )
    assert exc_info.value.code == "EXTRACT_JSON_INVALID"

    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(ExtractFromFileNode, [{"text": "x"}], operation="pdf")
    assert exc_info.value.code == "EXTRACT_UNSUPPORTED_FORMAT"


# ---------------------------------------------------------------------------
# Spreadsheet File
# ---------------------------------------------------------------------------


async def test_spreadsheet_file_csv_round_trip():
    created = await _run(
        SpreadsheetFileNode,
        [{"name": "Ada", "age": 36}, {"name": "Bob", "age": 40}],
        operation="to_file",
        format="csv",
    )
    assert created.output_items[0]["mimeType"] == "text/csv"
    read = await _run(
        SpreadsheetFileNode,
        [created.output_items[0]],
        operation="from_file",
        format="csv",
    )
    assert read.output_items == [
        {"name": "Ada", "age": "36"},
        {"name": "Bob", "age": "40"},
    ]


async def test_spreadsheet_file_rejects_non_csv_and_unsupported_write_ops():
    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(
            SpreadsheetFileNode,
            [{"a": 1}],
            operation="to_file",
            format="xlsx",
        )
    assert exc_info.value.code == "SPREADSHEET_UNSUPPORTED_FORMAT"

    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(SpreadsheetFileNode, [{"a": 1}], operation="update")
    assert exc_info.value.code == "SPREADSHEET_UNSUPPORTED_OPERATION"


# ---------------------------------------------------------------------------
# Edit Image
# ---------------------------------------------------------------------------


def _png(width: int = 100, height: int = 50) -> bytes:
    PIL = pytest.importorskip("PIL")
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (200, 30, 30)).save(buffer, "PNG")
    return buffer.getvalue()


def _image_size(raw: bytes) -> tuple[int, int]:
    from PIL import Image

    return Image.open(io.BytesIO(raw)).size


async def test_edit_image_resize_crop_rotate_blur_and_jpeg_conversion():
    item = _binary(_png(), "source.png", "image/png")

    resized = await _run(EditImageNode, [item], operation="resize", width=50, height=25)
    resized_meta = resized.output_items[0]["binary"]["data"]
    assert _image_size(base64.b64decode(resized_meta["data"])) == (50, 25)
    assert resized.output_items[0]["fileName"] == "source.png"

    cropped = await _run(EditImageNode, [item], operation="crop", x=10, y=10, width=20, height=10)
    assert _image_size(base64.b64decode(cropped.output_items[0]["binary"]["data"]["data"])) == (20, 10)

    rotated = await _run(EditImageNode, [item], operation="rotate", angle=90)
    assert _image_size(base64.b64decode(rotated.output_items[0]["binary"]["data"]["data"])) == (50, 100)

    blurred = await _run(EditImageNode, [item], operation="blur", blur_radius=2)
    assert _image_size(base64.b64decode(blurred.output_items[0]["binary"]["data"]["data"])) == (100, 50)

    converted = await _run(
        EditImageNode, [item], operation="resize", width=40, height=20, output_format="jpeg"
    )
    converted_meta = converted.output_items[0]["binary"]["data"]
    assert converted_meta["mimeType"] == "image/jpeg"
    assert converted_meta["fileName"] == "source.jpg"


async def test_edit_image_rejects_missing_input_size_and_crop_bounds():
    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(EditImageNode, [{}], operation="blur")
    assert exc_info.value.code == "PARITY_INPUT_MISSING"

    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(EditImageNode, [_binary(_png())], operation="resize")
    assert exc_info.value.code == "IMAGE_RESIZE_SIZE"

    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(
            EditImageNode,
            [_binary(_png())],
            operation="crop",
            x=90,
            y=0,
            width=20,
            height=20,
        )
    assert exc_info.value.code == "IMAGE_CROP_BOUNDS"


# ---------------------------------------------------------------------------
# Debug Helper
# ---------------------------------------------------------------------------


async def test_debug_helper_do_nothing_and_throw_error():
    items = [{"id": 1}]
    passed = await _run(DebugHelperNode, items, category="doNothing")
    assert passed.output_items == items

    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(
            DebugHelperNode,
            [],
            category="throwError",
            throw_error_message="intentional failure",
        )
    assert exc_info.value.code == "DEBUG_HELPER_THROWN_ERROR"
    assert "intentional failure" in str(exc_info.value)


async def test_debug_helper_random_data_is_seeded_and_can_be_single_array():
    first = await _run(
        DebugHelperNode,
        [],
        category="randomData",
        random_data_type="user",
        random_data_count=2,
        random_data_seed="seed-1",
    )
    second = await _run(
        DebugHelperNode,
        [],
        category="randomData",
        random_data_type="user",
        random_data_count=2,
        random_data_seed="seed-1",
    )
    assert first.output_items == second.output_items
    assert len(first.output_items) == 2
    assert first.output_items[0]["email"]

    single = await _run(
        DebugHelperNode,
        [],
        category="randomData",
        random_data_type="uuid",
        random_data_count=3,
        random_data_single_array=True,
    )
    assert len(single.output_items[0]["generatedItems"]) == 3


async def test_debug_helper_nanoid_and_oom_is_disabled():
    nanoid = await _run(
        DebugHelperNode,
        [],
        category="randomData",
        random_data_type="nanoid",
        random_data_count=1,
        nanoid_length=8,
        nanoid_alphabet="abcdef",
    )
    assert len(nanoid.output_items[0]["nanoid"]) == 8
    assert set(nanoid.output_items[0]["nanoid"]) <= set("abcdef")

    with pytest.raises(NodeExecutionError) as exc_info:
        await _run(DebugHelperNode, [], category="oom")
    assert exc_info.value.code == "DEBUG_HELPER_OOM_UNSUPPORTED"
