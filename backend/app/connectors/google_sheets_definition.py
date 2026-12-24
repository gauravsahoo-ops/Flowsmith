"""Google Sheets connector definition (Phase 39): read/append/update."""

from __future__ import annotations

from app.connectors import (
    ConnectorDefinitionV1,
    ConnectorOperationV1,
    ConnectorLifecycle,
    ConnectorTriggerV1,
    CredentialTypeV1,
)

KEY = "google_sheets"
VERSION = "1.1.0"
OPERATION_VERSION = "1.0.0"


def _operation(key, display, description, props, required, output, *, retryable=False, idempotency="idempotent"):
    return ConnectorOperationV1(
        connector_key=KEY, connector_version=VERSION,
        operation_key=key, operation_version=OPERATION_VERSION,
        display_name=display, description=description,
        input_schema={"type": "object", "properties": props, "required": required},
        output_schema=output,
        credential_require="google_sheets",
        retryable=retryable, idempotency=idempotency,
        node_types=["google_sheets"],
    )


_SSID = {
    "type": "string",
    "title": "Spreadsheet",
    "description": "Choose a spreadsheet from the connected Google account.",
}
_RANGE = {"type": "string", "title": "Range (A1)", "default": "Sheet1!A1:Z100"}
_VALUES_ROW = {"type": "array", "title": "Row values", "items": {}}
_VALUES_ROWS = {"type": "array", "title": "Rows", "items": {"type": "array"}}
_COLUMNS = {
    "type": "object",
    "title": "Columns and values",
    "default": {},
    "description": (
        "Map spreadsheet column numbers (1 = A, 2 = B, ...) to static or dynamic values, "
        "for example {\"1\": \"{{ $json.name }}\", \"2\": \"{{ $json.email }}\"}."
    ),
}
_SHEET_ID = {
    "type": "integer",
    "title": "Sheet id",
    "default": 0,
    "minimum": 0,
    "description": "Numeric sheet id. Use 0 for the first tab (Sheet1); for another tab use its gid from the sheet URL.",
}
_START_ROW = {
    "type": "string",
    "title": "Start row (1-based)",
    "default": "2",
    "placeholder": "Row number or expression, e.g. {{ $json.row_number }}",
    "description": "First row number to delete, inclusive (row 1 is the header). Enter a number or map a value, e.g. {{ $json.row_number }}.",
}
_END_ROW = {
    "type": "string",
    "title": "End row (1-based)",
    "default": "2",
    "placeholder": "Row number or expression, e.g. {{ $json.row_number }}",
    "description": "Last row number to delete, inclusive. Enter a number or map a value, e.g. {{ $json.row_number }}. Must be greater than or equal to Start row.",
}
_START_COLUMN = {
    "type": "string",
    "title": "Start column",
    "default": "A",
    "placeholder": "A or 1",
    "description": "First column to delete (letter A, B, ... or 1-based column number).",
}
_END_COLUMN = {
    "type": "string",
    "title": "End column",
    "default": "A",
    "placeholder": "A or 1",
    "description": "Last column to delete, inclusive (letter or 1-based number).",
}
_MATCH_COLUMN = {
    "type": "string",
    "title": "Column to match on",
    "default": "Email",
    "description": "Header name from row 1, or a column letter/number (A or 1), whose value identifies the row.",
}
_MATCH_VALUE = {
    "type": "string",
    "title": "Value of column to match on",
    "default": "",
    "description": "Value to look for in the match column, e.g. {{ $json.email }}.",
}
_FILTERS = {
    "type": "array",
    "title": "Filters",
    "default": [],
    "items": {
        "type": "object",
        "properties": {
            "column": {"type": "string", "title": "Column", "description": "Header name, column letter, or 1-based number."},
            "value": {"title": "Value", "description": "Value the column must match."},
        },
        "required": ["column", "value"],
    },
    "description": "Only return rows matching these column/value conditions.",
}
_COMBINE_FILTERS = {
    "type": "string",
    "title": "Combine filters",
    "enum": ["AND", "OR"],
    "default": "AND",
    "description": "AND requires every filter to match; OR requires at least one.",
}
_FIRST_MATCH_ONLY = {
    "type": "boolean",
    "title": "Return only first matching row",
    "default": False,
    "description": "Stop after the first matching row (useful for lookups).",
}
_HEADER_ROW = {
    "type": "integer",
    "title": "Header row",
    "default": 0,
    "minimum": 0,
    "description": "Absolute 1-based header row for column names in filters. 0 = first row of the selected range.",
}
_VALUE_RENDER = {
    "type": "string",
    "title": "Value render",
    "enum": ["FORMATTED_VALUE", "UNFORMATTED_VALUE", "FORMULA"],
    "default": "FORMATTED_VALUE",
    "description": "How cell values are rendered: formatted text, raw values, or formulas.",
}
_DATE_TIME_RENDER = {
    "type": "string",
    "title": "Date/time render",
    "enum": ["FORMATTED_STRING", "SERIAL_NUMBER"],
    "default": "FORMATTED_STRING",
    "description": "Render dates as formatted text or serial numbers.",
}
_UPSERT_OUTPUT = {
    "type": "object",
    "properties": {
        "spreadsheet_id": {"type": "string"},
        "sheet_title": {"type": "string"},
        "match_column": {"type": "string"},
        "match_value": {"type": "string"},
        "matched_rows": {"type": "integer"},
        "row_number": {"type": ["integer", "null"]},
        "updated": {"type": "boolean"},
        "appended": {"type": "boolean"},
        "found": {"type": "boolean"},
        "updated_range": {"type": "string"},
        "updated_cells": {"type": "integer"},
        "success": {"type": "boolean"},
    },
}


def build_google_sheets_definition() -> ConnectorDefinitionV1:
    return ConnectorDefinitionV1(
        connector_key=KEY,
        display_name="Google Sheets",
        description="Read, append, update, clear, delete rows and inspect Google Sheets spreadsheets via the v4 values API.",
        category="productivity",
        connector_version=VERSION,
        lifecycle_status=ConnectorLifecycle.STABLE.value,
        operations={
            "read": _operation(
                "read", "Read Rows", "Read values from an A1 range, optionally filtered by column values.",
                {
                    "spreadsheet_id": _SSID,
                    "range": _RANGE,
                    "filters": _FILTERS,
                    "combine_filters": _COMBINE_FILTERS,
                    "first_match_only": _FIRST_MATCH_ONLY,
                    "header_row": _HEADER_ROW,
                    "value_render_option": _VALUE_RENDER,
                    "date_time_render_option": _DATE_TIME_RENDER,
                    "timeout_seconds": {"type": "number", "default": 30},
                },
                ["spreadsheet_id"],
                {
                    "type": "object",
                    "properties": {
                        "rows": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "row_number": {"type": "integer"},
                                    "values": {"type": "array", "items": {}},
                                },
                            },
                        },
                        "row_numbers": {"type": "array", "items": {"type": "integer"}},
                        "count": {"type": "integer"},
                        "start_row": {"type": "integer"},
                        "range": {"type": "string"},
                    },
                },
                retryable=True,
            ),
            "append": _operation(
                "append", "Append Row", "Append one row after the last data row.",
                {"spreadsheet_id": _SSID, "range": _RANGE, "columns": _COLUMNS,
                 "timeout_seconds": {"type": "number", "default": 30}},
                ["spreadsheet_id", "columns"],
                {"type": "object", "properties": {"appended": {"type": "boolean"}, "updated_cells": {"type": "integer"}}},
                idempotency="non_idempotent",
            ),
            "update": _operation(
                "update", "Update Range", "Overwrite a range with rows.",
                {"spreadsheet_id": _SSID, "range": _RANGE, "values": _VALUES_ROWS,
                 "timeout_seconds": {"type": "number", "default": 30}},
                ["spreadsheet_id", "values"],
                {"type": "object", "properties": {"success": {"type": "boolean"}, "updated_cells": {"type": "integer"}}},
                retryable=True,
            ),
            "clear": _operation(
                "clear", "Clear Range", "Clear all values from a specified A1 range.",
                {"spreadsheet_id": _SSID, "range": _RANGE, "timeout_seconds": {"type": "number", "default": 30}},
                ["spreadsheet_id", "range"],
                {"type": "object", "properties": {"cleared": {"type": "boolean"}, "range": {"type": "string"}}},
                retryable=True,
                idempotency="idempotent",
            ),
            "delete_rows": _operation(
                "delete_rows", "Delete Rows", "Delete one or more rows from a sheet. Row numbers are 1-based and inclusive.",
                {
                    "spreadsheet_id": _SSID,
                    "sheet_id": _SHEET_ID,
                    "start_row": _START_ROW,
                    "end_row": _END_ROW,
                    "timeout_seconds": {"type": "number", "default": 30},
                },
                ["spreadsheet_id"],
                {
                    "type": "object",
                    "properties": {
                        "success": {"type": "boolean"},
                        "spreadsheet_id": {"type": "string"},
                        "sheet_id": {"type": "integer"},
                        "start_row": {"type": "integer"},
                        "end_row": {"type": "integer"},
                        "deleted_rows": {"type": "integer"},
                    },
                },
                retryable=False,
                idempotency="non_idempotent",
            ),
            "append_or_update": _operation(
                "append_or_update", "Append or Update Row",
                "Find a row by a matching column (header name) and update it, or append a new row when no match exists.",
                {
                    "spreadsheet_id": _SSID,
                    "range": {**_RANGE, "title": "Sheet / range", "description": "Sheet tab (e.g. Sheet1) or A1 range whose first sheet is used."},
                    "match_column": _MATCH_COLUMN,
                    "match_value": _MATCH_VALUE,
                    "columns": {
                        "type": "object",
                        "title": "Columns and values",
                        "default": {},
                        "description": "Values to write. Keys may be header names (Email), column letters (C), or 1-based numbers (3). Missing header names are added to row 1.",
                    },
                    "timeout_seconds": {"type": "number", "default": 30},
                },
                ["spreadsheet_id", "match_column", "match_value", "columns"],
                _UPSERT_OUTPUT,
                retryable=False,
                idempotency="non_idempotent",
            ),
            "update_row": _operation(
                "update_row", "Update Row by Match",
                "Find a row by a matching column and update its mapped columns. Returns found=false when no row matches.",
                {
                    "spreadsheet_id": _SSID,
                    "range": {**_RANGE, "title": "Sheet / range", "description": "Sheet tab (e.g. Sheet1) or A1 range whose first sheet is used."},
                    "match_column": _MATCH_COLUMN,
                    "match_value": _MATCH_VALUE,
                    "columns": {
                        "type": "object",
                        "title": "Columns and values",
                        "default": {},
                        "description": "Values to write. Keys may be header names (Email), column letters (C), or 1-based numbers (3). Missing header names are added to row 1.",
                    },
                    "timeout_seconds": {"type": "number", "default": 30},
                },
                ["spreadsheet_id", "match_column", "match_value", "columns"],
                _UPSERT_OUTPUT,
                retryable=True,
                idempotency="idempotent",
            ),
            "delete_columns": _operation(
                "delete_columns", "Delete Columns", "Delete one or more columns from a sheet tab. Column indexes are 1-based (A=1) and inclusive.",
                {
                    "spreadsheet_id": _SSID,
                    "sheet_id": _SHEET_ID,
                    "start_column": _START_COLUMN,
                    "end_column": _END_COLUMN,
                    "timeout_seconds": {"type": "number", "default": 30},
                },
                ["spreadsheet_id", "start_column", "end_column"],
                {
                    "type": "object",
                    "properties": {
                        "success": {"type": "boolean"},
                        "spreadsheet_id": {"type": "string"},
                        "sheet_id": {"type": "integer"},
                        "start_column": {"type": "integer"},
                        "end_column": {"type": "integer"},
                        "deleted_columns": {"type": "integer"},
                    },
                },
                retryable=False,
                idempotency="non_idempotent",
            ),
            "delete_spreadsheet": _operation(
                "delete_spreadsheet", "Delete Spreadsheet", "Delete a spreadsheet file through the Google Drive API (requires app access or Drive file scope).",
                {"spreadsheet_id": _SSID, "timeout_seconds": {"type": "number", "default": 30}},
                ["spreadsheet_id"],
                {
                    "type": "object",
                    "properties": {
                        "deleted": {"type": "boolean"},
                        "spreadsheet_id": {"type": "string"},
                        "http_status": {"type": "integer"},
                        "success": {"type": "boolean"},
                    },
                },
                retryable=False,
                idempotency="non_idempotent",
            ),
            "get_info": _operation(
                "get_info", "Get Spreadsheet Info", "Retrieve metadata, sheet names and grid properties.",
                {"spreadsheet_id": _SSID, "timeout_seconds": {"type": "number", "default": 30}},
                ["spreadsheet_id"],
                {"type": "object", "properties": {"spreadsheet_id": {"type": "string"}, "title": {"type": "string"}, "sheets": {"type": "array"}, "sheet_count": {"type": "integer"}}},
                retryable=True,
                idempotency="idempotent",
            ),
            "batch_update": _operation(
                "batch_update", "Batch Update", "Send one or more Sheets batchUpdate requests.",
                {"spreadsheet_id": _SSID, "requests": {"type": "array", "title": "batchUpdate requests"}, "timeout_seconds": {"type": "number", "default": 30}},
                ["spreadsheet_id", "requests"],
                {"type": "object", "properties": {"spreadsheet_id": {"type": "string"}, "replies": {"type": "array"}, "success": {"type": "boolean"}}},
                retryable=False,
                idempotency="non_idempotent",
            ),
            "add_sheet": _operation(
                "add_sheet", "Add Sheet", "Add a new tab to a spreadsheet.",
                {"spreadsheet_id": _SSID, "title": {"type": "string", "title": "Sheet title"}, "timeout_seconds": {"type": "number", "default": 30}},
                ["spreadsheet_id", "title"],
                {"type": "object", "properties": {"sheet_id": {"type": "integer"}, "title": {"type": "string"}, "success": {"type": "boolean"}}},
                retryable=False,
                idempotency="non_idempotent",
            ),
            "delete_sheet": _operation(
                "delete_sheet", "Delete Sheet", "Delete a tab by sheet id.",
                {"spreadsheet_id": _SSID, "sheet_id": _SHEET_ID, "timeout_seconds": {"type": "number", "default": 30}},
                ["spreadsheet_id", "sheet_id"],
                {"type": "object", "properties": {"deleted_sheet_id": {"type": "integer"}, "success": {"type": "boolean"}}},
                retryable=False,
                idempotency="non_idempotent",
            ),
            "create_spreadsheet": _operation(
                "create_spreadsheet", "Create Spreadsheet", "Create a new Google Sheets spreadsheet.",
                {"title": {"type": "string", "title": "Title"}, "timeout_seconds": {"type": "number", "default": 30}},
                ["title"],
                {"type": "object", "properties": {"spreadsheet_id": {"type": "string"}, "title": {"type": "string"}, "spreadsheet_url": {"type": "string"}}},
                retryable=False,
                idempotency="non_idempotent",
            ),
        },
        triggers={
            "row_events": ConnectorTriggerV1(
                connector_key=KEY,
                connector_version=VERSION,
                trigger_key="row_events",
                trigger_version="1.0.0",
                trigger_type="polling",
                configuration_schema={
                    "type": "object",
                    "properties": {
                        "spreadsheet_id": {
                            "type": "string",
                            "title": "Spreadsheet",
                            "description": "Spreadsheet id from the sheet URL.",
                        },
                        "range": {
                            "type": "string",
                            "title": "Range (A1)",
                            "description": "A1 range to watch, e.g. Sheet1!A1:D1000.",
                        },
                        "event": {
                            "type": "string",
                            "title": "Event",
                            "enum": [
                                "any",
                                "row_added",
                                "row_updated",
                                "row_deleted",
                                "row_added_or_updated",
                            ],
                            "default": "row_added_or_updated",
                            "description": "Row change event to emit.",
                        },
                        "key_column": {
                            "type": "integer",
                            "title": "Key column index",
                            "default": -1,
                            "minimum": -1,
                            "maximum": 1000,
                            "description": "0-based column used as a stable row key; -1 uses row index.",
                        },
                        "max_rows": {
                            "type": "integer",
                            "title": "Max rows",
                            "default": 2000,
                            "minimum": 1,
                            "maximum": 5000,
                        },
                        "value_render_option": {
                            "type": "string",
                            "title": "Value render option",
                            "default": "FORMATTED_VALUE",
                        },
                        "columns_to_watch": {
                            "type": "string",
                            "title": "Columns to watch",
                            "description": "Comma-separated column letters (A,C) or 1-based numbers; empty = all columns.",
                        },
                        "include_previous_values": {
                            "type": "boolean",
                            "title": "Include previous values",
                            "default": False,
                        },
                        "interval_seconds": {
                            "type": "integer",
                            "title": "Poll interval (seconds)",
                            "default": 60,
                            "minimum": 30,
                            "maximum": 86400,
                        },
                        "timeout_seconds": {
                            "type": "number",
                            "title": "Request timeout (seconds)",
                            "default": 30,
                            "minimum": 5,
                            "maximum": 120,
                        },
                    },
                    "required": ["spreadsheet_id", "range"],
                },
                credential_require="google_sheets",
                node_types=["google_sheets_trigger"],
            )
        },
        credential_types={
            "google_sheets": CredentialTypeV1(
                type_key="google_sheets",
                display_name="Google Sheets",
                description=(
                    "Google Sheets connection via 'Connect Google Sheets': refresh token stored "
                    "encrypted; access tokens minted server-side on demand."
                ),
                secret_fields=["refresh_token", "service_account_json"],
                validation_schema={
                    "type": "object",
                    "properties": {
                        "user": {"type": "string", "title": "Authorizing account (display)"},
                        "refresh_token": {"type": "string", "title": "Refresh Token", "description": "Leave empty when using a service account JSON key."},
                        "service_account_json": {
                            "type": "string",
                            "title": "Service account JSON (optional)",
                            "description": "Paste the full Google service-account key JSON (client_email + private_key). Alternative to OAuth.",
                        },
                        "oauth": {"type": "boolean", "title": "OAuth-connected", "default": False},
                    },
                    "required": ["refresh_token"],
                },
                encryption_required=True,
            )
        },
        metadata={
            "initial_operations": ["read", "append", "append_or_update", "update_row", "update", "clear", "delete_rows", "delete_columns", "delete_spreadsheet", "get_info", "create_spreadsheet", "batch_update", "add_sheet", "delete_sheet"],
            "auth": "OAuth2 offline access or Google service-account key (JWT bearer)",
            "event_triggers": (
                "Native Google Sheets row poller emits row_added, row_updated, row_deleted, "
                "or row_added_or_updated with optional key-column and watched-column filters."
            ),
        },
        icon="google_sheets",
    )
