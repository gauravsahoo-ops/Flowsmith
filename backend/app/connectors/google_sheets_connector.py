"""Google Sheets connector (Phase 39): read/append/update via Sheets v4."""

from __future__ import annotations

import logging
import re
from typing import Any

from pydantic import BaseModel, Field

from app.connectors import (
    ConnectorSDK,
    ConnectorError,
    ConnectorCategory,
    ConnectorStatus,
    ConnectorErrorCode,
    make_connector_error,
)
from app.connectors.operations import ConnectorOperations
from app.providers.google_sheets import GoogleSheetsProviderClient, _sheets_error_message
from app.providers.google_service_account import service_account_info

logger = logging.getLogger(__name__)


class GoogleSheetsConnectorParams(BaseModel):
    operation: str = Field(default="read", description="read | append | update | clear | delete_rows | delete_columns | append_or_update | update_row | get_info | batch_update | add_sheet | delete_sheet | create_spreadsheet | delete_spreadsheet.")
    spreadsheet_id: str = Field(default="", description="Spreadsheet id (from its URL).")
    title: str = Field(default="", description="Title for create_spreadsheet.")
    sheet_id: int = Field(default=0, description="Numeric sheet id (0 = first tab; used by delete_rows/delete_columns/delete_sheet).")
    start_row: int = Field(default=2, description="First row to delete (1-based, inclusive); accepts a number or resolved expression.")
    end_row: int = Field(default=2, description="Last row to delete (1-based, inclusive); accepts a number or resolved expression.")
    start_column: Any = Field(default="A", description="First column to delete (letter or 1-based number).")
    end_column: Any = Field(default="A", description="Last column to delete (letter or 1-based number).")
    requests: list[dict[str, Any]] = Field(default_factory=list, description="Raw Sheets batchUpdate requests.")
    range: str = Field(default="Sheet1!A1:Z100", description="A1-notation range or sheet title.")
    values: list[Any] = Field(default_factory=list, description="Row values (append/update).")
    columns: dict[str, Any] = Field(
        default_factory=dict,
        description="Column mapping for append/append_or_update/update_row: header name, 1-based number, or column letter -> value.",
    )
    match_column: str = Field(default="", description="Header name, column letter, or 1-based column number used to match a row.")
    match_value: Any = Field(default="", description="Value to match in match_column.")
    filters: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Read filters: [{column: header|letter|number, value: expected}].",
    )
    combine_filters: str = Field(default="AND", description="Combine read filters with AND or OR.")
    first_match_only: bool = Field(default=False, description="Return only the first matching row.")
    header_row: int = Field(default=0, description="Absolute 1-based header row for filter column names (0 = first row of range).")
    value_render_option: str = Field(default="FORMATTED_VALUE", description="FORMATTED_VALUE | UNFORMATTED_VALUE | FORMULA.")
    date_time_render_option: str = Field(default="FORMATTED_STRING", description="FORMATTED_STRING | SERIAL_NUMBER.")
    timeout_seconds: float = Field(default=30.0, ge=1, le=300)


_A1_COLUMN_RE = re.compile(r"^\$?([A-Za-z]{1,3})$")
_A1_START_COLUMN_RE = re.compile(r"^\$?([A-Za-z]{1,3})(?=\$?\d|\$?:|:|$)")


def _letters_to_column(letters: str) -> int:
    number = 0
    for char in letters.upper():
        if not ("A" <= char <= "Z"):
            raise ValueError(f"invalid column letters: {letters!r}")
        number = number * 26 + (ord(char) - ord("A") + 1)
    return number


def _column_number(key: Any) -> int:
    """Resolve a column map key (1-based number or A1 letters) to an index."""
    if isinstance(key, bool):
        raise ValueError("boolean column keys are not supported")
    if isinstance(key, int):
        if key >= 1:
            return key
        raise ValueError("column numbers must be 1 or greater")
    raw = str(key or "").strip()
    if not raw:
        raise ValueError("column key cannot be empty")
    if raw.isdigit():
        value = int(raw)
        if value >= 1:
            return value
        raise ValueError("column numbers must be 1 or greater")
    match = _A1_COLUMN_RE.match(raw)
    if match:
        return _letters_to_column(match.group(1))
    raise ValueError(
        f"invalid column key {raw!r}; use a 1-based column number (1 = A) or column letters (A, B, ...)."
    )


def _range_start_column(range_: str) -> int:
    """Return the 1-based first column referenced by an A1 range (default A=1)."""
    ref = str(range_ or "").strip()
    if not ref:
        return 1
    if "!" in ref:
        ref = ref.rsplit("!", 1)[-1].strip()
    match = _A1_START_COLUMN_RE.match(ref)
    if not match:
        return 1
    try:
        return _letters_to_column(match.group(1))
    except ValueError:
        return 1


def _columns_to_row(columns: dict[str, Any], range_: str) -> list[Any]:
    """Build one append row from a column-number -> value mapping."""
    if not isinstance(columns, dict) or not columns:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "operation=append requires at least one column mapping (column number -> value).",
            retryable=False,
        )
    start_col = _range_start_column(range_)
    mapped: dict[int, Any] = {}
    for raw_key, value in columns.items():
        try:
            col = _column_number(raw_key)
        except ValueError as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"operation=append {exc}",
                retryable=False,
            ) from exc
        if col < start_col:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"operation=append column {col} ({raw_key!r}) is before the range start column {start_col}.",
                retryable=False,
            )
        if col in mapped:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"operation=append column {col} is mapped more than once.",
                retryable=False,
            )
        mapped[col] = "" if value is None else value
    max_col = max(mapped)
    row: list[Any] = [""] * (max_col - start_col + 1)
    for col, value in mapped.items():
        row[col - start_col] = value
    return row


class GoogleSheetsConnector(ConnectorSDK, ConnectorOperations):
    connector_id = "google_sheets"
    display_name = "Google Sheets"
    description = "Read, append, update, clear and inspect Google Sheets spreadsheets."
    category = ConnectorCategory.API
    version = "1.0.0"

    def __init__(self) -> None:
        super().__init__(self.connector_id, self.display_name, self.description)
        self._provider = GoogleSheetsProviderClient()

    @property
    def node_types(self) -> list[str]:
        return ["google_sheets"]

    async def connect(self, config: dict[str, Any]) -> bool:
        try:
            uses_service_account = service_account_info(config) is not None
        except Exception:
            return False
        if not (config.get("refresh_token") or uses_service_account):
            return False
        self.status = ConnectorStatus.CONNECTED
        return True

    async def disconnect(self) -> None:
        self.status = ConnectorStatus.DISCONNECTED
        self._provider.reset()
        self._metadata.clear()

    async def test_connection(self, creds: dict[str, Any]) -> dict[str, Any]:
        """Live probe for credential testing (OAuth refresh token or service account)."""
        try:
            response = await self._provider.authorized_request(
                creds=self._provider._creds(dict(creds or {})),
                method="GET",
                url="https://www.googleapis.com/drive/v3/about",
                params={"fields": "user"},
                timeout=15.0,
                what="connection test",
                extract_error_message=_sheets_error_message,
            )
            data = response.json() if response.content else {}
            email = str(((data or {}).get("user") or {}).get("emailAddress") or "").strip()
            suffix = f" ({email})" if email else ""
            return {"ok": True, "message": f"Successfully connected to Google Sheets{suffix}."}
        except Exception as exc:
            return {
                "ok": False,
                "message": (str(exc) or "Google Sheets connection test failed.")[:300],
            }

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            params = GoogleSheetsConnectorParams.model_validate(payload)
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Invalid Google Sheets payload: {exc}",
                retryable=False,
            ) from exc

        creds = {}
        if context and context.get("credentials"):
            creds = context["credentials"].get("google_sheets") or {}

        op = (operation or "").lower()
        if op in ("", "execute"):
            op = params.operation.lower()
        try:
            if op == "read":
                sid, rng = self._require_ids(payload, params)
                raw = payload or {}
                filters = raw.get("filters", params.filters)
                if isinstance(filters, list) and not filters:
                    filters = None
                return await self._provider.read_values(
                    creds, sid, rng,
                    timeout=params.timeout_seconds,
                    value_render_option=str(raw.get("value_render_option") or params.value_render_option or "FORMATTED_VALUE"),
                    date_time_render_option=str(raw.get("date_time_render_option") or params.date_time_render_option or "FORMATTED_STRING"),
                    filters=filters,
                    combine_filters=str(raw.get("combine_filters") or params.combine_filters or "AND"),
                    first_match_only=raw.get("first_match_only", params.first_match_only),
                    header_row=raw.get("header_row", params.header_row) or 0,
                )
            if op in ("append_or_update", "update_row"):
                sid, rng = self._require_ids(payload, params)
                raw = payload or {}
                raw_columns = raw.get("columns", params.columns)
                if not isinstance(raw_columns, dict) or not raw_columns:
                    raise make_connector_error(
                        ConnectorErrorCode.BAD_REQUEST,
                        f"operation={op} requires a non-empty columns mapping "
                        "(header name/column -> value).",
                        retryable=False,
                    )
                match_column = raw.get("match_column", params.match_column)
                if "match_value" in raw:
                    match_value = raw.get("match_value")
                else:
                    match_value = params.match_value
                return await self._provider.upsert_row(
                    creds, sid, rng, match_column, match_value, raw_columns,
                    timeout=params.timeout_seconds,
                    append_if_missing=(op == "append_or_update"),
                )
            if op == "append":
                sid, rng = self._require_ids(payload, params)
                raw_columns = payload.get("columns", params.columns)
                if isinstance(raw_columns, dict) and raw_columns:
                    values = _columns_to_row(raw_columns, rng)
                else:
                    values = payload.get("values") or params.values
                if not isinstance(values, list) or not values:
                    raise make_connector_error(
                        ConnectorErrorCode.BAD_REQUEST,
                        "operation=append requires columns (column number -> value) or a non-empty values row.",
                        retryable=False,
                    )
                return await self._provider.append_row(creds, sid, rng, values, timeout=params.timeout_seconds)
            if op == "update":
                sid, rng = self._require_ids(payload, params)
                values = payload.get("values") or params.values
                if not isinstance(values, list) or not values or not isinstance(values[0], list):
                    raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "operation=update requires values as rows ([[...], [...]]).", retryable=False)
                return await self._provider.update_values(creds, sid, rng, values, timeout=params.timeout_seconds)
            if op == "clear":
                sid, rng = self._require_ids(payload, params)
                return await self._provider.clear_values(creds, sid, rng, timeout=params.timeout_seconds)
            if op == "delete_rows":
                sid = str(payload.get("spreadsheet_id") or params.spreadsheet_id or "").strip()
                if not sid:
                    raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "A spreadsheet_id is required.", retryable=False)
                return await self._provider.delete_rows(
                    creds,
                    sid,
                    params.sheet_id,
                    params.start_row,
                    params.end_row,
                    timeout=params.timeout_seconds,
                )
            if op == "delete_columns":
                sid = str(payload.get("spreadsheet_id") or params.spreadsheet_id or "").strip()
                if not sid:
                    raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "A spreadsheet_id is required.", retryable=False)
                raw = payload or {}
                return await self._provider.delete_columns(
                    creds,
                    sid,
                    params.sheet_id,
                    raw.get("start_column", params.start_column),
                    raw.get("end_column", params.end_column),
                    timeout=params.timeout_seconds,
                )
            if op == "delete_spreadsheet":
                sid = str(payload.get("spreadsheet_id") or params.spreadsheet_id or "").strip()
                if not sid:
                    raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "A spreadsheet_id is required.", retryable=False)
                return await self._provider.delete_spreadsheet(creds, sid, timeout=params.timeout_seconds)
            if op in ("get_info", "get_spreadsheet"):
                sid = str(payload.get("spreadsheet_id") or params.spreadsheet_id or "").strip()
                if not sid:
                    raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "A spreadsheet_id is required.", retryable=False)
                return await self._provider.get_spreadsheet_info(creds, sid, timeout=params.timeout_seconds)
            if op == "batch_update":
                sid = str(payload.get("spreadsheet_id") or params.spreadsheet_id or "").strip()
                requests = payload.get("requests") or params.requests
                return await self._provider.batch_update(creds, sid, requests, timeout=params.timeout_seconds)
            if op == "add_sheet":
                sid = str(payload.get("spreadsheet_id") or params.spreadsheet_id or "").strip()
                title = str(payload.get("title") or params.title or "").strip()
                return await self._provider.add_sheet(creds, sid, title, timeout=params.timeout_seconds)
            if op == "delete_sheet":
                sid = str(payload.get("spreadsheet_id") or params.spreadsheet_id or "").strip()
                sheet_id = payload.get("sheet_id", params.sheet_id)
                return await self._provider.delete_sheet(creds, sid, int(sheet_id), timeout=params.timeout_seconds)
            if op == "create_spreadsheet":
                title = str(payload.get("title") or params.title or "").strip()
                return await self._provider.create_spreadsheet(creds, title, timeout=params.timeout_seconds)
        except ConnectorError:
            raise

        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            f"Unsupported Google Sheets operation '{operation}'.",
            retryable=False,
        )

    def _require_ids(self, payload: dict[str, Any], params: GoogleSheetsConnectorParams) -> tuple[str, str]:
        sid = str(payload.get("spreadsheet_id") or params.spreadsheet_id or "").strip()
        rng = str(payload.get("range") or params.range or "").strip() or "Sheet1!A1:Z100"
        if not sid:
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "A spreadsheet_id is required.", retryable=False)
        return sid, rng
