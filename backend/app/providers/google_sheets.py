"""Google Sheets provider client (Phase 39, refactored onto BaseProviderClient).

Sheets v4 values API over shared Google OAuth machinery:

    GoogleSheets connector (op_execute)
        -> GoogleSheetsProviderClient (this module)
            -> BaseProviderClient (token cache + 401 retry + taxonomy)
                -> SafeHTTPClient (SSRF-protected) -> Sheets API
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from app.connectors import ConnectorError, ConnectorErrorCode, make_connector_error
from app.config import get_settings as _get_settings
from app.providers.base import BaseProviderClient

SHEETS_API_BASE = "https://sheets.googleapis.com/v4"
_WRITE_RETRY_ATTEMPTS = 3
_WRITE_QUOTA_RETRY_DELAY_S = 60.0
logger = logging.getLogger(__name__)


def _sheets_error_message(response) -> str:
    try:
        data = response.json()
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            message = str(err.get("message", "")).strip()
            status = str(err.get("status", "")).upper()
            reason = ""
            details = err.get("details")
            if isinstance(details, list):
                for item in details:
                    if isinstance(item, dict) and item.get("reason"):
                        reason = str(item["reason"])
                        break
            if status == "PERMISSION_DENIED" and (
                "insufficient" in message.lower()
                or reason == "ACCESS_TOKEN_SCOPE_INSUFFICIENT"
            ):
                return (
                    "Google Sheets permission missing — reconnect the Google Sheets "
                    "credential and grant access to your Google Sheets spreadsheets."
                )
            return message[:300]
    except Exception:
        pass
    return ""


_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_A1_START_ROW_RE = re.compile(r"^\$?[A-Za-z]{1,3}\$?(\d+)(?::|$)")


def range_start_row(value: str | None) -> int:
    """Return the 1-based starting row of an A1 notation range.

    The Sheets values API returns relative row arrays without row numbers.
    The response range tells us which absolute sheet row the first array maps
    to (for example ``Sheet1!A2:S1000`` starts at row 2). Unparseable or
    whole-sheet ranges default to row 1.
    """
    ref = str(value or "").strip()
    if not ref:
        return 1
    if "!" in ref:
        ref = ref.rsplit("!", 1)[-1].strip()
    match = _A1_START_ROW_RE.match(ref)
    if not match:
        return 1
    try:
        return max(1, int(match.group(1)))
    except (TypeError, ValueError):
        return 1


class GoogleSheetsProviderClient(BaseProviderClient):
    api_base = SHEETS_API_BASE
    token_url = "https://oauth2.googleapis.com/token"

    def _client_id_secret(self) -> tuple[str, str]:
        s = _get_settings()
        return s.google_client_id, s.google_client_secret

    def _resolve_client_id_secret(self, creds: dict[str, Any] | None) -> tuple[str, str]:
        """Prefer credentials bound to the connection, then DB OAuth config, then env."""
        cid = str((creds or {}).get("client_id") or "").strip()
        csecret = str((creds or {}).get("client_secret") or "").strip()
        if cid and csecret:
            return cid, csecret
        env_cid, env_secret = self._client_id_secret()
        cid = cid or str(env_cid or "").strip()
        csecret = csecret or str(env_secret or "").strip()
        if cid and csecret:
            return cid, csecret
        credential_id = str((creds or {}).get("_credential_id") or "").strip()
        if credential_id:
            try:
                from app.db import get_session
                from app.models.credential import Credential
                from app.oauth_providers import GOOGLE_SHEETS

                with get_session() as db:
                    owner = db.get(Credential, credential_id)
                    owner_id = owner.user_id if owner is not None else None
                    if owner_id is not None:
                        db_cid, db_secret, _ = GOOGLE_SHEETS.server_config(
                            _get_settings(), db=db, user_id=owner_id
                        )
                        cid = cid or db_cid
                        csecret = csecret or db_secret
            except Exception:
                pass
        return cid, csecret

    # ------------------------------------------------------------------

    @staticmethod
    def _spreadsheet_id(value: str) -> str:
        vid = str(value or "").strip()
        if not _ID_RE.match(vid):
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "Invalid spreadsheet id.", retryable=False)
        return vid

    @staticmethod
    def _creds(creds: dict) -> dict:
        rt = str((creds or {}).get("refresh_token") or "").strip()
        if not rt:
            raise make_connector_error(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Google Sheets connector needs a 'google_sheets' credential — connect it from the UI.",
                retryable=False,
            )
        return creds

    async def _write_request(
        self,
        creds: dict,
        *,
        method: str,
        url: str,
        json_body: Any = None,
        params: dict[str, Any] | None = None,
        timeout: float = 30.0,
        what: str = "write",
    ):
        """Execute a write request, backing off and retrying on 429 quota errors.

        Google Sheets enforces per-user write quotas (60 requests/minute by
        default). A 429 means the write was rejected before execution, so a
        delayed retry is safe even for append/delete operations.
        """
        last_error: ConnectorError | None = None
        for attempt in range(_WRITE_RETRY_ATTEMPTS):
            try:
                return await self.authorized_request(
                    creds=self._creds(creds),
                    method=method,
                    url=url,
                    json_body=json_body,
                    params=params,
                    timeout=timeout,
                    what=what,
                    extract_error_message=_sheets_error_message,
                )
            except ConnectorError as exc:
                last_error = exc
                if (
                    exc.code != ConnectorErrorCode.RATE_LIMITED.value
                    or attempt + 1 >= _WRITE_RETRY_ATTEMPTS
                ):
                    raise
                raw_delay = getattr(exc, "retry_after", None)
                try:
                    delay = (
                        float(raw_delay)
                        if raw_delay is not None
                        else _WRITE_QUOTA_RETRY_DELAY_S
                    )
                except (TypeError, ValueError):
                    delay = _WRITE_QUOTA_RETRY_DELAY_S
                delay = max(1.0, min(delay, 65.0))
                logger.warning(
                    "Google Sheets %s hit rate limit; retrying in %.0fs (attempt %d/%d)",
                    what,
                    delay,
                    attempt + 1,
                    _WRITE_RETRY_ATTEMPTS,
                )
                await asyncio.sleep(delay)
        assert last_error is not None
        raise last_error

    async def read_values(self, creds, spreadsheet_id: str, range_: str, timeout: float = 30.0) -> dict:
        sid = self._spreadsheet_id(spreadsheet_id)
        response = await self.authorized_request(
            creds=self._creds(creds), method="GET",
            url=f"{SHEETS_API_BASE}/spreadsheets/{sid}/values/{range_}",
            params={"majorDimension": "ROWS"}, timeout=timeout,
            what="read",
            extract_error_message=_sheets_error_message,
        )
        data = response.json()
        raw_rows = data.get("values") or []
        resolved_range = data.get("range", range_)
        start_row = range_start_row(resolved_range or range_)
        rows = [
            {
                "row_number": start_row + offset,
                "values": row if isinstance(row, list) else [row],
            }
            for offset, row in enumerate(raw_rows)
        ]
        return {
            "rows": rows,
            "row_numbers": [item["row_number"] for item in rows],
            "count": len(rows),
            "range": resolved_range,
            "start_row": start_row,
        }

    async def append_row(self, creds, spreadsheet_id: str, range_: str, values: list, timeout: float = 30.0) -> dict:
        sid = self._spreadsheet_id(spreadsheet_id)
        response = await self._write_request(
            creds, method="POST",
            url=f"{SHEETS_API_BASE}/spreadsheets/{sid}/values/{range_}:append",
            json_body={"values": [values]},
            params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
            timeout=timeout,
            what="append",
        )
        updates = response.json().get("updates", {})
        return {"appended": True, "updated_cells": updates.get("updatedCells", 0),
                "range": updates.get("updatedRange", "")}

    async def update_values(self, creds, spreadsheet_id: str, range_: str, values: list[list], timeout: float = 30.0) -> dict:
        sid = self._spreadsheet_id(spreadsheet_id)
        response = await self._write_request(
            creds, method="PUT",
            url=f"{SHEETS_API_BASE}/spreadsheets/{sid}/values/{range_}",
            json_body={"values": values},
            params={"valueInputOption": "USER_ENTERED"},
            timeout=timeout,
            what="update",
        )
        data = response.json()
        return {"updated_cells": data.get("updatedCells", 0), "updated_rows": data.get("updatedRows", 0), "success": True}

    async def clear_values(self, creds, spreadsheet_id: str, range_: str, timeout: float = 30.0) -> dict:
        sid = self._spreadsheet_id(spreadsheet_id)
        response = await self._write_request(
            creds, method="POST",
            url=f"{SHEETS_API_BASE}/spreadsheets/{sid}/values/{range_}:clear",
            json_body={},
            timeout=timeout,
            what="clear",
        )
        data = response.json()
        return {"cleared": True, "range": data.get("clearedRange", range_)}

    async def batch_update(self, creds, spreadsheet_id: str, requests: list[dict], timeout: float = 30.0) -> dict:
        sid = self._spreadsheet_id(spreadsheet_id)
        if not isinstance(requests, list) or not requests:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=batch_update requires a non-empty requests list.",
                retryable=False,
            )
        response = await self._write_request(
            creds,
            method="POST",
            url=f"{SHEETS_API_BASE}/spreadsheets/{sid}:batchUpdate",
            json_body={"requests": requests},
            timeout=timeout,
            what="batch update",
        )
        data = response.json()
        return {
            "spreadsheet_id": sid,
            "replies": data.get("replies", []),
            "success": True,
        }

    async def delete_rows(
        self,
        creds,
        spreadsheet_id: str,
        sheet_id: int,
        start_row: int,
        end_row: int,
        timeout: float = 30.0,
    ) -> dict:
        sid = self._spreadsheet_id(spreadsheet_id)
        try:
            sid_num = int(sheet_id)
            start = int(start_row)
            end = int(end_row)
        except (TypeError, ValueError) as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "delete_rows requires integer sheet_id, start_row, and end_row values.",
                retryable=False,
            ) from exc
        if start < 1:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "delete_rows start_row must be 1 or greater (row numbers are 1-based).",
                retryable=False,
            )
        if end < start:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "delete_rows end_row must be greater than or equal to start_row.",
                retryable=False,
            )
        await self.batch_update(
            creds,
            sid,
            [{
                "deleteDimension": {
                    "range": {
                        "sheetId": sid_num,
                        "dimension": "ROWS",
                        "startIndex": start - 1,
                        "endIndex": end,
                    }
                }
            }],
            timeout=timeout,
        )
        return {
            "success": True,
            "spreadsheet_id": sid,
            "sheet_id": sid_num,
            "start_row": start,
            "end_row": end,
            "deleted_rows": end - start + 1,
        }

    async def add_sheet(self, creds, spreadsheet_id: str, title: str, timeout: float = 30.0) -> dict:
        name = str(title or "").strip()
        if not name:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=add_sheet requires a title.",
                retryable=False,
            )
        result = await self.batch_update(
            creds,
            spreadsheet_id,
            [{"addSheet": {"properties": {"title": name}}}],
            timeout=timeout,
        )
        reply = (result.get("replies") or [{}])[0].get("addSheet", {})
        props = reply.get("properties", {})
        return {
            "sheet_id": props.get("sheetId"),
            "title": props.get("title", name),
            "success": True,
        }

    async def delete_sheet(self, creds, spreadsheet_id: str, sheet_id: int, timeout: float = 30.0) -> dict:
        result = await self.batch_update(
            creds,
            spreadsheet_id,
            [{"deleteSheet": {"sheetId": int(sheet_id)}}],
            timeout=timeout,
        )
        return {"deleted_sheet_id": int(sheet_id), "success": True, "replies": result.get("replies", [])}

    async def create_spreadsheet(self, creds, title: str, timeout: float = 30.0) -> dict:
        name = str(title or "").strip()
        if not name:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=create_spreadsheet requires a title.",
                retryable=False,
            )
        response = await self._write_request(
            creds, method="POST",
            url=f"{SHEETS_API_BASE}/spreadsheets",
            json_body={"properties": {"title": name}},
            timeout=timeout, what="create spreadsheet",
        )
        data = response.json()
        return {
            "spreadsheet_id": data.get("spreadsheetId", ""),
            "title": data.get("properties", {}).get("title", name),
            "spreadsheet_url": data.get("spreadsheetUrl"),
        }

    async def get_spreadsheet_info(self, creds, spreadsheet_id: str, timeout: float = 30.0) -> dict:
        sid = self._spreadsheet_id(spreadsheet_id)
        response = await self.authorized_request(
            creds=self._creds(creds), method="GET",
            url=f"{SHEETS_API_BASE}/spreadsheets/{sid}",
            timeout=timeout,
            what="get spreadsheet info",
            extract_error_message=_sheets_error_message,
        )
        data = response.json()
        sheets = [
            {
                "sheet_id": s.get("properties", {}).get("sheetId"),
                "title": s.get("properties", {}).get("title"),
                "index": s.get("properties", {}).get("index"),
            }
            for s in data.get("sheets", [])
        ]
        return {
            "spreadsheet_id": sid,
            "title": data.get("properties", {}).get("title"),
            "locale": data.get("properties", {}).get("locale"),
            "sheets": sheets,
            "sheet_count": len(sheets),
        }

