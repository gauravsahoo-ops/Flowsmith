"""Google Sheets connector (Phase 39): read/append/update via Sheets v4."""

from __future__ import annotations

import logging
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
from app.providers.google_sheets import GoogleSheetsProviderClient

logger = logging.getLogger(__name__)


class GoogleSheetsConnectorParams(BaseModel):
    operation: str = Field(default="read", description="read | append | update | clear | delete_rows | get_info | create_spreadsheet.")
    spreadsheet_id: str = Field(default="", description="Spreadsheet id (from its URL).")
    title: str = Field(default="", description="Title for create_spreadsheet.")
    sheet_id: int = Field(default=0, description="Numeric sheet id (0 = first tab; used by delete_rows/delete_sheet).")
    start_row: int = Field(default=2, description="First row to delete (1-based, inclusive); accepts a number or resolved expression.")
    end_row: int = Field(default=2, description="Last row to delete (1-based, inclusive); accepts a number or resolved expression.")
    requests: list[dict[str, Any]] = Field(default_factory=list, description="Raw Sheets batchUpdate requests.")
    range: str = Field(default="Sheet1!A1:Z100", description="A1-notation range.")
    values: list[Any] = Field(default_factory=list, description="Row values (append/update).")
    timeout_seconds: float = Field(default=30.0, ge=1, le=300)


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
        if not config.get("refresh_token"):
            return False
        self.status = ConnectorStatus.CONNECTED
        return True

    async def disconnect(self) -> None:
        self.status = ConnectorStatus.DISCONNECTED
        self._provider.reset()
        self._metadata.clear()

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
                return await self._provider.read_values(creds, sid, rng, timeout=params.timeout_seconds)
            if op == "append":
                sid, rng = self._require_ids(payload, params)
                values = payload.get("values") or params.values
                if not isinstance(values, list) or not values:
                    raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "operation=append requires a values row.", retryable=False)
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
