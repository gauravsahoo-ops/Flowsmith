"""Google Sheets provider client (Phase 39, refactored onto BaseProviderClient).

Sheets v4 values API over shared Google OAuth machinery:

    GoogleSheets connector (op_execute)
        -> GoogleSheetsProviderClient (this module)
            -> BaseProviderClient (token cache + 401 retry + taxonomy)
                -> SafeHTTPClient (SSRF-protected) -> Sheets API
"""

from __future__ import annotations

import re

from app.connectors import ConnectorErrorCode, make_connector_error
from app.config import get_settings as _get_settings
from app.providers.base import BaseProviderClient

SHEETS_API_BASE = "https://sheets.googleapis.com/v4"


def _sheets_error_message(response) -> str:
    try:
        data = response.json()
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            return str(err.get("message", ""))[:300]
    except Exception:
        pass
    return ""
_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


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
        rows = data.get("values") or []
        return {"rows": rows, "count": len(rows), "range": data.get("range", range_)}

    async def append_row(self, creds, spreadsheet_id: str, range_: str, values: list, timeout: float = 30.0) -> dict:
        sid = self._spreadsheet_id(spreadsheet_id)
        response = await self.authorized_request(
            creds=self._creds(creds), method="POST",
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
        response = await self.authorized_request(
            creds=self._creds(creds), method="PUT",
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
        response = await self.authorized_request(
            creds=self._creds(creds), method="POST",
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
        response = await self.authorized_request(
            creds=self._creds(creds),
            method="POST",
            url=f"{SHEETS_API_BASE}/spreadsheets/{sid}:batchUpdate",
            json_body={"requests": requests},
            timeout=timeout,
            what="batch update",
            extract_error_message=_sheets_error_message,
        )
        data = response.json()
        return {
            "spreadsheet_id": sid,
            "replies": data.get("replies", []),
            "success": True,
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
        response = await self.authorized_request(
            creds=self._creds(creds), method="POST",
            url=f"{SHEETS_API_BASE}/spreadsheets",
            json_body={"properties": {"title": name}},
            timeout=timeout, what="create spreadsheet",
            extract_error_message=_sheets_error_message,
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

