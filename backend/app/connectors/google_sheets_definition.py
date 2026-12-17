"""Google Sheets connector definition (Phase 39): read/append/update."""

from __future__ import annotations

from app.connectors import (
    ConnectorDefinitionV1,
    ConnectorOperationV1,
    ConnectorLifecycle,
    CredentialTypeV1,
)

KEY = "google_sheets"
VERSION = "1.0.0"


def _operation(key, display, description, props, required, output, *, retryable=False, idempotency="idempotent"):
    return ConnectorOperationV1(
        connector_key=KEY, connector_version=VERSION,
        operation_key=key, operation_version=VERSION,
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
                "read", "Read Rows", "Read values from an A1 range.",
                {"spreadsheet_id": _SSID, "range": _RANGE, "timeout_seconds": {"type": "number", "default": 30}},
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
        triggers={},
        credential_types={
            "google_sheets": CredentialTypeV1(
                type_key="google_sheets",
                display_name="Google Sheets",
                description=(
                    "Google Sheets connection via 'Connect Google Sheets': refresh token stored "
                    "encrypted; access tokens minted server-side on demand."
                ),
                secret_fields=["refresh_token"],
                validation_schema={
                    "type": "object",
                    "properties": {
                        "user": {"type": "string", "title": "Authorizing account (display)"},
                        "refresh_token": {"type": "string", "title": "Refresh Token"},
                        "oauth": {"type": "boolean", "title": "OAuth-connected", "default": False},
                    },
                    "required": ["refresh_token"],
                },
                encryption_required=True,
            )
        },
        metadata={
            "initial_operations": ["read", "append", "update", "clear", "delete_rows", "get_info", "create_spreadsheet", "batch_update", "add_sheet", "delete_sheet"],
            "auth": "OAuth2 offline access",
        },
        icon="google_sheets",
    )
