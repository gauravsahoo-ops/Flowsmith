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
import time
from typing import Any
from urllib.parse import quote

from app.connectors import ConnectorError, ConnectorErrorCode, make_connector_error
from app.config import get_settings as _get_settings
from app.providers.base import BaseProviderClient
from app.providers.google_service_account import (
    has_service_account,
    mint_service_account_token,
    service_account_cache_key,
)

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
_A1_CELL_RANGE_RE = re.compile(
    r"^\$?([A-Za-z]{1,3})(\d+)?(?::\$?([A-Za-z]{1,3})(\d+)?)?$"
)
_A1_COLUMN_RE = re.compile(r"^\$?([A-Za-z]{1,3})$")


def _encode_range(value: str) -> str:
    """URL-encode an A1 range/sheet reference while keeping its syntax legible."""
    return quote(str(value or ""), safe="!:$'")


def _column_letters_to_number(letters: str) -> int:
    number = 0
    for char in str(letters or "").upper():
        if not ("A" <= char <= "Z"):
            raise ValueError(f"invalid column letters: {letters!r}")
        number = number * 26 + (ord(char) - ord("A") + 1)
    if number < 1:
        raise ValueError(f"invalid column letters: {letters!r}")
    return number


def _column_number_to_letters(number: int) -> str:
    value = int(number)
    if value < 1:
        raise ValueError("column numbers must be 1 or greater")
    letters = ""
    while value:
        value, remainder = divmod(value - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


def _column_from_token(token: Any) -> int | None:
    """Resolve a numeric or A1-letter column token to a 1-based index."""
    if isinstance(token, bool) or token is None:
        return None
    if isinstance(token, int):
        return token if token >= 1 else None
    raw = str(token).strip()
    if not raw:
        return None
    if raw.isdigit():
        value = int(raw)
        return value if value >= 1 else None
    match = _A1_COLUMN_RE.match(raw)
    if match:
        try:
            return _column_letters_to_number(match.group(1))
        except ValueError:
            return None
    return None


def _split_sheet_reference(reference: str) -> tuple[str, str]:
    """Split ``'My Sheet'!A1:B2`` into (sheet title, cell range)."""
    ref = str(reference or "").strip()
    if not ref:
        return "", ""
    if "!" in ref:
        sheet_part, cells = ref.rsplit("!", 1)
        sheet_part = sheet_part.strip()
        if len(sheet_part) >= 2 and sheet_part[0] == "'" and sheet_part[-1] == "'":
            sheet_part = sheet_part[1:-1].replace("''", "'")
        return sheet_part, cells.strip()
    return "", ref


def parse_range(reference: str | None) -> dict[str, Any]:
    """Parse common A1 ranges into sheet title, bounds, and kind.

    Bare ``Sheet1`` references are sheet titles. A1-looking references such
    as ``A1:Z100`` have no sheet title (callers resolve the first tab).
    """
    ref = str(reference or "").strip()
    sheet, cells = _split_sheet_reference(ref)
    if not sheet:
        # Bare sheet titles (Sheet1, Data, Q1) vs A1 ranges (A1:Z100, A:C).
        if not cells or (not any(ch.isdigit() for ch in cells) and ":" not in cells):
            sheet, cells = cells, ""
        elif not _A1_CELL_RANGE_RE.match(cells):
            sheet, cells = cells, ""
    bounds = {
        "sheet_title": sheet,
        "start_row": 1,
        "start_column": 1,
        "end_row": None,
        "end_column": None,
    }
    match = _A1_CELL_RANGE_RE.match(cells or "")
    if match:
        start_letters, start_digits, end_letters, end_digits = match.groups()
        if start_letters:
            bounds["start_column"] = _column_letters_to_number(start_letters)
        if start_digits:
            bounds["start_row"] = max(1, int(start_digits))
        if end_letters:
            bounds["end_column"] = _column_letters_to_number(end_letters)
        if end_digits:
            bounds["end_row"] = max(1, int(end_digits))
    return bounds


def _sheet_prefix(sheet_title: str) -> str:
    """Format a sheet title for A1 notation, quoting only when needed."""
    title = str(sheet_title or "").strip()
    if not title:
        return ""
    if re.fullmatch(r"[A-Za-z0-9_]+", title):
        return title
    return "'" + title.replace("'", "''") + "'"


def _cell_matches(cell: Any, expected: Any) -> bool:
    if cell == expected:
        return True
    if cell is None:
        cell = ""
    if expected is None:
        expected = ""
    left = str(cell).strip()
    right = str(expected).strip()
    if left == right:
        return True
    if left.lower() in ("true", "false") and right.lower() in ("true", "false"):
        return left.lower() == right.lower()
    return False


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

    def _has_service_account(self, creds: dict[str, Any] | None) -> bool:
        try:
            return has_service_account(creds)
        except ConnectorError:
            raise
        except Exception:
            return False

    def _can_refresh(self, creds: dict[str, Any]) -> bool:
        return bool(str(creds.get("refresh_token") or "").strip()) or self._has_service_account(creds)

    def _use_service_account(self, creds: dict[str, Any] | None) -> bool:
        """Prefer a user OAuth refresh token when both auth modes are present.

        OAuth tokens can create and delete spreadsheets in the user's Drive;
        service-account keys are the fallback when no refresh token exists.
        """
        if str((creds or {}).get("refresh_token") or "").strip():
            return False
        return self._has_service_account(creds)

    def _invalidate_token(self, creds: dict[str, Any]) -> None:
        if self._use_service_account(creds):
            try:
                key = service_account_cache_key(creds)
            except ConnectorError:
                key = ""
            if key:
                self._access_tokens.pop(key, None)
            return
        super()._invalidate_token(creds)

    async def _get_access_token(
        self, creds: dict[str, Any], *, private_token_field: str | None = None
    ) -> str:
        if self._use_service_account(creds):
            key = service_account_cache_key(creds)
            async with self._lock:
                cached = self._access_tokens.get(key)
                if cached and cached[1] > time.monotonic():
                    return cached[0]
                token, expires_at_epoch = await mint_service_account_token(creds)
                remaining = max(expires_at_epoch - time.time() - 60.0, 30.0)
                self._access_tokens[key] = (token, time.monotonic() + remaining)
                return token
        return await super()._get_access_token(
            creds, private_token_field=private_token_field
        )

    @staticmethod
    def _creds(creds: dict) -> dict:
        rt = str((creds or {}).get("refresh_token") or "").strip()
        if not rt and not has_service_account(creds):
            raise make_connector_error(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Google Sheets connector needs a 'google_sheets' credential - connect it "
                "from the UI or provide service_account_json.",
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

    async def _response_values(
        self,
        creds: dict,
        sid: str,
        range_: str,
        timeout: float,
        *,
        value_render_option: str = "FORMATTED_VALUE",
        date_time_render_option: str = "FORMATTED_STRING",
        what: str = "read",
    ):
        params: dict[str, Any] = {
            "majorDimension": "ROWS",
            "valueRenderOption": value_render_option or "FORMATTED_VALUE",
        }
        if (value_render_option or "FORMATTED_VALUE") == "FORMATTED_VALUE" and date_time_render_option:
            params["dateTimeRenderOption"] = date_time_render_option
        return await self.authorized_request(
            creds=self._creds(creds), method="GET",
            url=f"{SHEETS_API_BASE}/spreadsheets/{sid}/values/{_encode_range(range_)}",
            params=params, timeout=timeout,
            what=what,
            extract_error_message=_sheets_error_message,
        )

    async def get_sheet_matrix(
        self,
        creds: dict,
        spreadsheet_id: str,
        sheet_title: str,
        timeout: float = 30.0,
        *,
        value_render_option: str = "UNFORMATTED_VALUE",
    ) -> list[list[Any]]:
        """Return the used cell matrix for one sheet tab (all rows/columns)."""
        sid = self._spreadsheet_id(spreadsheet_id)
        title = str(sheet_title or "").strip()
        if not title:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "A sheet title is required to read its values.",
                retryable=False,
            )
        response = await self._response_values(
            creds, sid, title, timeout,
            value_render_option=value_render_option,
            what="read sheet values",
        )
        data = response.json()
        raw_rows = data.get("values") or []
        return [
            row if isinstance(row, list) else ([row] if row is not None else [])
            for row in raw_rows
        ]

    async def _resolve_sheet_title(
        self, creds: dict, sid: str, range_: str, timeout: float
    ) -> str:
        parsed = parse_range(range_)
        title = str(parsed.get("sheet_title") or "").strip()
        if title:
            return title
        info = await self.get_spreadsheet_info(creds, sid, timeout=timeout)
        sheets = info.get("sheets") or []
        if not sheets:
            raise make_connector_error(
                ConnectorErrorCode.NOT_FOUND,
                "The spreadsheet has no sheet tabs to read or write.",
                retryable=False,
            )
        return str(sheets[0].get("title") or "").strip()

    @staticmethod
    def _filter_token(entry: dict[str, Any], index: int) -> str:
        for key in ("column", "column_name", "field", "property"):
            value = entry.get(key)
            if value is not None and str(value).strip() != "":
                return str(value).strip()
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            f"operation=read filters[{index}] requires a 'column' value "
            "(header name, column letter, or 1-based column number).",
            retryable=False,
        )

    async def read_values(
        self,
        creds,
        spreadsheet_id: str,
        range_: str,
        timeout: float = 30.0,
        *,
        value_render_option: str = "FORMATTED_VALUE",
        date_time_render_option: str = "FORMATTED_STRING",
        filters: list[dict[str, Any]] | str | None = None,
        combine_filters: str = "AND",
        first_match_only: bool = False,
        header_row: int = 0,
    ) -> dict:
        sid = self._spreadsheet_id(spreadsheet_id)
        response = await self._response_values(
            creds, sid, range_, timeout,
            value_render_option=value_render_option,
            date_time_render_option=date_time_render_option,
            what="read",
        )
        data = response.json()
        raw_rows = [
            row if isinstance(row, list) else ([row] if row is not None else [])
            for row in (data.get("values") or [])
        ]
        resolved_range = data.get("range", range_)
        start_row = range_start_row(resolved_range or range_)
        parsed = parse_range(resolved_range or range_)
        start_col = int(parsed.get("start_column") or 1)

        if filters in (None, "", []):
            rows = [
                {
                    "row_number": start_row + offset,
                    "values": row,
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

        if isinstance(filters, str):
            import json

            try:
                filters = json.loads(filters)
            except ValueError as exc:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "operation=read filters must be a JSON array of {column, value} objects.",
                    retryable=False,
                ) from exc
        if not isinstance(filters, list) or not filters:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=read filters must be a non-empty array of {column, value} objects.",
                retryable=False,
            )
        normalized_filters: list[dict[str, Any]] = []
        for idx, entry in enumerate(filters):
            if not isinstance(entry, dict):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"operation=read filters[{idx}] must be an object with column and value.",
                    retryable=False,
                )
            normalized_filters.append({
                "token": self._filter_token(entry, idx),
                "value": entry.get("value"),
            })

        header_row_num = 0
        try:
            header_row_num = int(header_row or 0)
        except (TypeError, ValueError):
            header_row_num = 0

        data_indices: list[int]
        header_values: list[Any]
        header_start_col: int
        if header_row_num > 0:
            title = str(parsed.get("sheet_title") or "").strip()
            if not title:
                title = await self._resolve_sheet_title(creds, sid, range_, timeout)
            alias = _sheet_prefix(title)
            header_response = await self._response_values(
                creds, sid,
                f"{alias}!A{header_row_num}:ZZ{header_row_num}",
                timeout,
                value_render_option=value_render_option,
                date_time_render_option=date_time_render_option,
                what="read header row",
            )
            header_rows = header_response.json().get("values") or []
            header_values = (
                header_rows[0]
                if header_rows and isinstance(header_rows[0], list)
                else (list(header_rows[0]) if header_rows else [])
            )
            header_start_col = 1
            data_indices = [
                idx for idx in range(len(raw_rows))
                if (start_row + idx) != header_row_num
            ]
        else:
            if not raw_rows:
                return {
                    "rows": [],
                    "row_numbers": [],
                    "count": 0,
                    "range": resolved_range,
                    "start_row": start_row,
                    "total_rows": 0,
                }
            header_values = raw_rows[0]
            header_start_col = start_col
            data_indices = list(range(1, len(raw_rows)))

        header_map: dict[str, int] = {}
        for offset, value in enumerate(header_values):
            name = str(value).strip().lower() if value is not None else ""
            if name and name not in header_map:
                header_map[name] = header_start_col + offset

        resolved_filters: list[tuple[int, Any, str]] = []
        for entry in normalized_filters:
            token = entry["token"]
            col = _column_from_token(token)
            if col is None:
                col = header_map.get(token.lower())
                if col is None:
                    raise make_connector_error(
                        ConnectorErrorCode.BAD_REQUEST,
                        f"operation=read filter column '{token}' was not found in the header row.",
                        retryable=False,
                    )
            resolved_filters.append((col, entry["value"], token))

        combine = "OR" if str(combine_filters or "").strip().upper() == "OR" else "AND"
        first_only = first_match_only
        if isinstance(first_only, str):
            first_only = first_only.strip().lower() in ("1", "true", "yes", "on")

        def _row_cell(row_values: list[Any], column: int) -> Any:
            offset = column - start_col
            if 0 <= offset < len(row_values):
                return row_values[offset]
            return ""

        rows: list[dict[str, Any]] = []
        for idx in data_indices:
            row_values = raw_rows[idx]
            checks = [
                _cell_matches(_row_cell(row_values, col), expected)
                for col, expected, _token in resolved_filters
            ]
            matched = any(checks) if combine == "OR" else all(checks)
            if not matched:
                continue
            rows.append({"row_number": start_row + idx, "values": row_values})
            if first_only:
                break

        return {
            "rows": rows,
            "row_numbers": [item["row_number"] for item in rows],
            "count": len(rows),
            "range": resolved_range,
            "start_row": start_row,
            "total_rows": len(data_indices),
            "combine_filters": combine,
        }

    async def append_row(self, creds, spreadsheet_id: str, range_: str, values: list, timeout: float = 30.0) -> dict:
        sid = self._spreadsheet_id(spreadsheet_id)
        response = await self._write_request(
            creds, method="POST",
            url=f"{SHEETS_API_BASE}/spreadsheets/{sid}/values/{_encode_range(range_)}:append",
            json_body={"values": [values]},
            params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
            timeout=timeout,
            what="append",
        )
        updates = response.json().get("updates", {})
        return {"appended": True, "updated_cells": updates.get("updatedCells", 0),
                "range": updates.get("updatedRange", "")}

    async def upsert_row(
        self,
        creds,
        spreadsheet_id: str,
        range_: str,
        match_column: Any,
        match_value: Any,
        columns: dict[str, Any],
        timeout: float = 30.0,
        *,
        append_if_missing: bool = True,
    ) -> dict:
        """Find a row by header/column match and update it, or append it.

        ``columns`` keys may be header names (e.g. ``Email``), 1-based column
        numbers (``"2"``), or column letters (``"B"``). Missing header names
        are added to the header row automatically.
        """
        sid = self._spreadsheet_id(spreadsheet_id)
        if not isinstance(columns, dict) or not columns:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation requires at least one columns mapping (header name or column -> value).",
                retryable=False,
            )
        match_token = str(match_column or "").strip()
        if not match_token:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "A match_column (header name, column letter, or column number) is required.",
                retryable=False,
            )
        parsed = parse_range(range_)
        title = str(parsed.get("sheet_title") or "").strip()
        if not title:
            title = await self._resolve_sheet_title(creds, sid, range_, timeout)
        alias = _sheet_prefix(title)
        matrix = await self.get_sheet_matrix(creds, sid, title, timeout=timeout)
        header_row = list(matrix[0]) if matrix else []
        header = [
            str(cell).strip() if cell is not None else "" for cell in header_row
        ]
        header_map: dict[str, int] = {}
        for idx, name in enumerate(header, start=1):
            key = name.lower()
            if key and key not in header_map:
                header_map[key] = idx

        match_col = header_map.get(match_token.lower())
        if match_col is None:
            match_col = _column_from_token(match_token)
        if match_col is None:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"match_column '{match_token}' was not found in the header row "
                f"(available headers: {', '.join(h for h in header if h) or 'none'}).",
                retryable=False,
            )

        mapped: dict[int, Any] = {}
        new_headers: dict[int, str] = {}
        next_col = max([len(header)] + list(header_map.values()) + [0]) + 1
        for raw_key, value in columns.items():
            name = str(raw_key or "").strip()
            # Prefer an explicit matching header name (including short names
            # like "id" that also look like 1-3 letter A1 column tokens).
            existing = header_map.get(name.lower()) if name else None
            if existing is not None:
                col = existing
            else:
                col = _column_from_token(raw_key)
                if col is None:
                    if not name:
                        raise make_connector_error(
                            ConnectorErrorCode.BAD_REQUEST,
                            "columns mapping contains an empty column key.",
                            retryable=False,
                        )
                    col = next_col
                    next_col += 1
                    new_headers[col] = name
                    header_map[name.lower()] = col
            if col in mapped:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"Column {col} is mapped more than once in columns.",
                    retryable=False,
                )
            mapped[col] = "" if value is None else value

        if new_headers:
            new_max = max(new_headers)
            while len(header) < new_max:
                header.append("")
            for col, name in new_headers.items():
                header[col - 1] = name
            await self.update_values(
                creds, sid,
                f"{alias}!A1:{_column_number_to_letters(new_max)}1",
                [header[:new_max]],
                timeout=timeout,
            )

        match_row_index: int | None = None
        for idx in range(1, len(matrix)):
            row = matrix[idx]
            cell = row[match_col - 1] if len(row) >= match_col else ""
            if _cell_matches(cell, match_value):
                match_row_index = idx
                break

        if match_row_index is not None:
            existing = list(matrix[match_row_index])
            max_col = max({*mapped.keys(), match_col, len(existing)})
            row_values = existing + [""] * (max_col - len(existing))
            for col, value in mapped.items():
                row_values[col - 1] = value
            if match_col not in mapped:
                row_values[match_col - 1] = match_value
            row_number = match_row_index + 1
            write_range = (
                f"{alias}!A{row_number}:"
                f"{_column_number_to_letters(max_col)}{row_number}"
            )
            await self.update_values(
                creds, sid, write_range, [row_values], timeout=timeout
            )
            return {
                "spreadsheet_id": sid,
                "sheet_title": title,
                "match_column": match_token,
                "match_column_index": match_col,
                "match_value": match_value,
                "matched_rows": 1,
                "row_number": row_number,
                "updated": True,
                "appended": False,
                "found": True,
                "success": True,
            }

        if not append_if_missing:
            return {
                "spreadsheet_id": sid,
                "sheet_title": title,
                "match_column": match_token,
                "match_column_index": match_col,
                "match_value": match_value,
                "matched_rows": 0,
                "row_number": None,
                "updated": False,
                "appended": False,
                "found": False,
                "success": True,
            }

        max_col = max({*mapped.keys(), match_col, len(header) if header else 0})
        row_values = [""] * max_col
        for col, value in mapped.items():
            row_values[col - 1] = value
        if match_col not in mapped:
            row_values[match_col - 1] = match_value
        append_result = await self.append_row(
            creds, sid, f"{alias}!A1", row_values, timeout=timeout
        )
        return {
            "spreadsheet_id": sid,
            "sheet_title": title,
            "match_column": match_token,
            "match_column_index": match_col,
            "match_value": match_value,
            "matched_rows": 0,
            "row_number": None,
            "updated": False,
            "appended": True,
            "found": False,
            "updated_range": append_result.get("range", ""),
            "updated_cells": append_result.get("updated_cells", 0),
            "success": True,
        }

    async def update_values(self, creds, spreadsheet_id: str, range_: str, values: list[list], timeout: float = 30.0) -> dict:
        sid = self._spreadsheet_id(spreadsheet_id)
        response = await self._write_request(
            creds, method="PUT",
            url=f"{SHEETS_API_BASE}/spreadsheets/{sid}/values/{_encode_range(range_)}",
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
            url=f"{SHEETS_API_BASE}/spreadsheets/{sid}/values/{_encode_range(range_)}:clear",
            json_body={},
            timeout=timeout,
            what="clear",
        )
        data = response.json()
        return {"cleared": True, "range": data.get("clearedRange", range_)}

    async def delete_columns(
        self,
        creds,
        spreadsheet_id: str,
        sheet_id: int,
        start_column: Any,
        end_column: Any,
        timeout: float = 30.0,
    ) -> dict:
        sid = self._spreadsheet_id(spreadsheet_id)
        try:
            sid_num = int(sheet_id)
        except (TypeError, ValueError) as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "delete_columns requires an integer sheet_id.",
                retryable=False,
            ) from exc
        start = _column_from_token(start_column)
        end = _column_from_token(end_column)
        if start is None or end is None:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "delete_columns requires start_column and end_column as column letters (A, B) or 1-based numbers.",
                retryable=False,
            )
        if end < start:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "delete_columns end_column must be greater than or equal to start_column.",
                retryable=False,
            )
        await self.batch_update(
            creds,
            sid,
            [{
                "deleteDimension": {
                    "range": {
                        "sheetId": sid_num,
                        "dimension": "COLUMNS",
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
            "start_column": start,
            "end_column": end,
            "deleted_columns": end - start + 1,
        }

    async def delete_spreadsheet(self, creds, spreadsheet_id: str, timeout: float = 30.0) -> dict:
        sid = self._spreadsheet_id(spreadsheet_id)
        response = await self.authorized_request(
            creds=self._creds(creds), method="DELETE",
            url=f"https://www.googleapis.com/drive/v3/files/{sid}",
            timeout=timeout,
            what="delete spreadsheet",
            extract_error_message=_sheets_error_message,
        )
        return {
            "deleted": True,
            "spreadsheet_id": sid,
            "http_status": response.status_code,
            "success": True,
        }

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

