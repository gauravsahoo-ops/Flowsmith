"""Native polling/watch triggers for the remaining first-wave keys.

Phase 46, workstream 27.  This module extends the contract in
:mod:`app.triggers.native_pollers` without editing that module: every class
here is a real :class:`~app.triggers.native_pollers.NativePoller` and is added
to the shared registry by :func:`register_extra_native_pollers`.

Implemented keys
----------------
``google_drive_trigger``
    Drive v3 ``changes.list`` with a ``startPageToken`` bootstrap and 410
    resync.  Removed files are emitted as change items (``removed: true``).
``google_sheets_trigger``
    Sheets v4 ``values`` polling with a content revision hash and a row
    snapshot cursor.  The snapshot diff reports added, updated and deleted
    rows; a unique key column is supported for stable delete detection.
``microsoft_one_drive_trigger``
    Graph drive ``/delta`` with ``@odata.deltaLink`` / ``@odata.nextLink``
    cursors and 410 resync.  A ``token=latest`` bootstrap starts from now.
``microsoft_share_point_trigger``
    Graph site drive ``/delta`` (site id, or hostname + site path) with the
    same delta-link and 410 semantics.
``local_file_trigger``
    A filesystem **poller** based on mtime/size/inode snapshots.  It reports
    created, modified and deleted files.  It deliberately does not claim
    inotify/watchdog semantics; events are observed at poll boundaries.
``sse_trigger``
    A bounded, reconnecting ``text/event-stream`` client.  Each poll opens
    the stream, replays from ``Last-Event-ID``, reads until the idle timeout
    or event cap, then closes.  The cursor is the last event id, so the next
    poll reconnects after it.  It is not an unbounded daemon-blocking socket.

``microsoft_teams_trigger`` is intentionally unsupported.  Graph Teams
message delta is per channel, per channel reply thread, or per chat, and each
scope has its own ``@odata.deltaLink``; there is no uniform cursor across a
team or a user's chats.  Teams delta also has no ``token=latest`` bootstrap,
so a first poll would replay the current message page rather than start from
now.  The concrete reason is recorded in
:data:`UNSUPPORTED_EXTRA_NATIVE_POLLERS`.

No ``endpoint_url`` option is exposed.  Provider endpoints are constructed
from the provider API base plus typed identifiers, and every HTTP call goes
through the shared SSRF-safe client when no test client is injected.
"""

from __future__ import annotations

import asyncio
import fnmatch
import logging
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, AsyncIterator, Literal, Mapping
from urllib.parse import quote, urlparse

import httpx
from pydantic import BaseModel, Field, field_validator, model_validator

from app.connectors import ConnectorErrorCode
from app.triggers import native_pollers as _base_native
from app.triggers.native_pollers import (
    DEFAULT_TIMEOUT,
    GRAPH_API_BASE,
    NativePoller,
    PollRequest,
    PollResult,
    PollingError,
    _assert_graph_url,
    _google_access_token,
    _graph_access_token,
    _has_fresh_access_token,
    _key,
    _request_json,
    _sha256,
    _use_client,
    raise_for_status,
)

logger = logging.getLogger("triggers.native_pollers_extra")

GOOGLE_DRIVE_API_BASE = "https://www.googleapis.com/drive/v3"
GOOGLE_SHEETS_API_BASE = "https://sheets.googleapis.com/v4"

MAX_SNAPSHOT_ROWS = 5000
MAX_LOCAL_FILES = 5000
MAX_SSE_EVENTS = 1000


def _now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _auth_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "Accept-Encoding": "identity",
    }


def _cfg_int(options: Mapping[str, Any], name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(options.get(name, default))
    except (TypeError, ValueError):
        value = default
    return min(max(value, low), high)


def _cfg_float(options: Mapping[str, Any], name: str, default: float, low: float, high: float) -> float:
    try:
        value = float(options.get(name, default))
    except (TypeError, ValueError):
        value = default
    return min(max(value, low), high)


def _require_access_token(credentials: Mapping[str, Any], provider: str, label: str) -> str:
    token = str(credentials.get("access_token") or "").strip()
    if not token:
        raise PollingError(
            ConnectorErrorCode.NOT_CONFIGURED,
            f"{label} needs an OAuth access token; resolve credentials first.",
            retryable=False,
            provider=provider,
        )
    return token


# ----------------------------------------------------------------------
# Google Drive
# ----------------------------------------------------------------------


class GoogleDrivePoller(NativePoller):
    """Drive v3 changes feed with a durable ``startPageToken`` cursor."""

    key = "google_drive_trigger"
    provider = "google_drive"
    credential_type = "google_drive"
    supports_oauth = True
    reset_status_codes = (410,)

    async def resolve_credentials(
        self, credentials: Mapping[str, Any], *, force_refresh: bool = False
    ) -> dict[str, Any]:
        creds = dict(credentials or {})
        if not force_refresh and not creds.get("refresh_token") and not _has_fresh_access_token(creds):
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Google Drive needs a google_drive credential with a refresh_token "
                "(drive.readonly or drive); reconnect the account in Credentials.",
                retryable=False,
                provider=self.provider,
            )
        try:
            return await _google_access_token(
                creds, http_client=self.http_client, force_refresh=force_refresh
            )
        except PollingError as exc:
            if exc.code == ConnectorErrorCode.NOT_CONFIGURED.value:
                raise PollingError(
                    ConnectorErrorCode.NOT_CONFIGURED,
                    "Google Drive needs a google_drive credential with a refresh_token "
                    "(drive.readonly or drive); reconnect the account in Credentials.",
                    retryable=False,
                    provider=self.provider,
                ) from exc
            raise

    async def initial_cursor(
        self, credentials: Mapping[str, Any]
    ) -> dict[str, Any]:
        creds = await self.resolve_credentials(credentials)
        token = _require_access_token(creds, self.provider, "Google Drive")
        params: dict[str, Any] = {"supportsAllDrives": "true"}
        drive_id = str(self.options.get("drive_id") or "").strip()
        if drive_id:
            params["driveId"] = drive_id
        async with _use_client(self.http_client) as client:
            payload = await _request_json(
                client,
                "GET",
                f"{GOOGLE_DRIVE_API_BASE}/changes/startPageToken",
                headers=_auth_headers(token),
                params=params,
                timeout=float(self.options.get("timeout_seconds") or DEFAULT_TIMEOUT),
            )
        start = str(payload.get("startPageToken") or "").strip() if isinstance(payload, dict) else ""
        if not start:
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Google Drive did not return a startPageToken.",
                retryable=False,
                provider=self.provider,
            )
        return {"start_page_token": start}

    def build_request(
        self, credentials: Mapping[str, Any], cursor: Mapping[str, Any] | None
    ) -> PollRequest:
        cursor = cursor or {}
        token = _require_access_token(credentials, self.provider, "Google Drive")
        page_token = str(
            cursor.get("page_token") or cursor.get("start_page_token") or ""
        ).strip()
        if not page_token:
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Google Drive changes cursor is not initialized; the poller must "
                "obtain a startPageToken before the first changes.list request.",
                retryable=False,
                provider=self.provider,
            )
        params: dict[str, Any] = {
            "pageToken": page_token,
            "pageSize": _cfg_int(self.options, "max_results", 100, 1, 1000),
            "includeRemoved": "true",
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
            "fields": (
                "nextPageToken,newStartPageToken,"
                "changes(changeType,time,fileId,removed,file("
                "id,name,mimeType,size,modifiedTime,createdTime,webViewLink,"
                "parents,trashed,md5Checksum))"
            ),
        }
        drive_id = str(self.options.get("drive_id") or "").strip()
        if drive_id:
            params["driveId"] = drive_id
        return PollRequest(
            method="GET",
            url=f"{GOOGLE_DRIVE_API_BASE}/changes",
            headers=_auth_headers(token),
            params=params,
            timeout=float(self.options.get("timeout_seconds") or DEFAULT_TIMEOUT),
        )

    async def _fetch_once(
        self, credentials: Mapping[str, Any], cursor: dict[str, Any]
    ) -> PollResult:
        if not cursor.get("start_page_token") and not cursor.get("page_token"):
            cursor = {**cursor, **await self.initial_cursor(credentials)}
        return await super()._fetch_once(credentials, cursor)

    def parse_response(
        self,
        payload: Any,
        cursor: Mapping[str, Any] | None = None,
    ) -> PollResult:
        cursor = cursor or {}
        if not isinstance(payload, dict):
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Google Drive returned a non-object payload.",
                retryable=False,
                provider=self.provider,
            )
        raw_changes = payload.get("changes")
        if raw_changes is None:
            raw_changes = []
        if not isinstance(raw_changes, list):
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Google Drive returned an invalid 'changes' field.",
                retryable=False,
                provider=self.provider,
            )
        items = [dict(change) for change in raw_changes if isinstance(change, dict)]
        removed = sum(1 for item in items if item.get("removed"))
        next_cursor = dict(cursor)
        new_start = str(payload.get("newStartPageToken") or "").strip()
        next_page = str(payload.get("nextPageToken") or "").strip()
        if new_start:
            next_cursor = {"start_page_token": new_start}
        elif next_page:
            next_cursor["page_token"] = next_page
        else:
            # A malformed terminal page must not leave a consumed page token
            # behind; keep the prior start token if there is one.
            next_cursor.pop("page_token", None)
        return PollResult(
            items=items,
            next_cursor=next_cursor,
            metadata={
                "raw_count": len(items),
                "removed_count": removed,
                "mode": "paged" if next_page else "sync",
            },
        )

    def dedupe_key(self, item: Mapping[str, Any]) -> str:
        file_id = str(
            item.get("fileId")
            or (item.get("file") or {}).get("id")
            or ""
        ).strip()
        if not file_id:
            return _key("drive:change", item)
        if item.get("removed"):
            return f"drive:deleted:{file_id}"
        raw_file = item.get("file")
        file_info: dict[str, Any] = raw_file if isinstance(raw_file, dict) else {}
        version = str(
            file_info.get("modifiedTime")
            or item.get("time")
            or file_info.get("md5Checksum")
            or ""
        ).strip()
        if version:
            return f"drive:file:{file_id}:{version}"
        return f"drive:file:{file_id}"


# ----------------------------------------------------------------------
# Google Sheets
# ----------------------------------------------------------------------


class GoogleSheetsPoller(NativePoller):
    """Sheets values poller with a content revision + row snapshot cursor."""

    key = "google_sheets_trigger"
    provider = "google_sheets"
    credential_type = "google_sheets"
    supports_oauth = True

    async def resolve_credentials(
        self, credentials: Mapping[str, Any], *, force_refresh: bool = False
    ) -> dict[str, Any]:
        creds = dict(credentials or {})
        if not force_refresh and not creds.get("refresh_token") and not creds.get("service_account_json") and not _has_fresh_access_token(creds):
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Google Sheets needs a google_sheets credential with a refresh_token or "
                "service_account_json (spreadsheets.readonly or spreadsheets); reconnect "
                "the account in Credentials.",
                retryable=False,
                provider=self.provider,
            )
        try:
            return await _google_access_token(
                creds, http_client=self.http_client, force_refresh=force_refresh
            )
        except PollingError as exc:
            if exc.code == ConnectorErrorCode.NOT_CONFIGURED.value:
                raise PollingError(
                    ConnectorErrorCode.NOT_CONFIGURED,
                    "Google Sheets needs a google_sheets credential with a refresh_token or "
                    "service_account_json (spreadsheets.readonly or spreadsheets); reconnect "
                    "the account in Credentials.",
                    retryable=False,
                    provider=self.provider,
                ) from exc
            raise

    def _config(self) -> tuple[str, str]:
        spreadsheet_id = str(self.options.get("spreadsheet_id") or "").strip()
        range_ = str(self.options.get("range") or "").strip()
        if not spreadsheet_id:
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Google Sheets trigger requires a 'spreadsheet_id' option.",
                retryable=False,
                provider=self.provider,
            )
        if not range_:
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Google Sheets trigger requires an A1 'range' option "
                "(for example 'Sheet1!A1:D1000').",
                retryable=False,
                provider=self.provider,
            )
        return spreadsheet_id, range_

    def _values_url(self) -> str:
        spreadsheet_id, range_ = self._config()
        encoded_id = quote(spreadsheet_id, safe="")
        encoded_range = quote(range_, safe="!:$'")
        return f"{GOOGLE_SHEETS_API_BASE}/spreadsheets/{encoded_id}/values/{encoded_range}"

    def build_request(
        self, credentials: Mapping[str, Any], cursor: Mapping[str, Any] | None
    ) -> PollRequest:
        token = _require_access_token(credentials, self.provider, "Google Sheets")
        self._config()
        return PollRequest(
            method="GET",
            url=self._values_url(),
            headers=_auth_headers(token),
            params={
                "majorDimension": "ROWS",
                "valueRenderOption": str(
                    self.options.get("value_render_option") or "FORMATTED_VALUE"
                ),
            },
            timeout=float(self.options.get("timeout_seconds") or DEFAULT_TIMEOUT),
        )

    def _snapshot(self, values: list[Any]) -> list[dict[str, Any]]:
        key_column = _cfg_int(self.options, "key_column", -1, -1, 1000)
        track_values = self._track_values()
        rows: list[dict[str, Any]] = []
        seen: dict[str, int] = {}
        for index, row in enumerate(values):
            if not isinstance(row, list):
                row = [row]
            key = ""
            if key_column >= 0 and key_column < len(row):
                cell = row[key_column]
                key = "" if cell is None else str(cell).strip()
            if not key:
                key = f"row:{index}"
            else:
                count = seen.get(key, 0) + 1
                seen[key] = count
                if count > 1:
                    key = f"{key}#{count}"
            entry = {"key": key, "hash": _sha256(row), "row": index}
            if track_values:
                entry["values"] = list(row)
            rows.append(entry)
        return rows

    def _track_values(self) -> bool:
        return bool(str(self.options.get("columns_to_watch") or "").strip()) or bool(
            self.options.get("include_previous_values")
        )

    def _watch_columns(self) -> list[int]:
        raw = str(self.options.get("columns_to_watch") or "").strip()
        if not raw:
            return []
        out: list[int] = []
        for token in raw.replace(";", ",").split(","):
            value = token.strip()
            if not value:
                continue
            if value.isdigit():
                number = int(value)
                if number >= 1:
                    out.append(number - 1)
                    continue
            elif re.fullmatch(r"[A-Za-z]{1,3}", value):
                number = 0
                for char in value.upper():
                    number = number * 26 + (ord(char) - ord("A") + 1)
                out.append(number - 1)
                continue
            raise PollingError(
                ConnectorErrorCode.BAD_REQUEST,
                f"columns_to_watch token '{value}' is invalid; use column letters (A,C) or 1-based numbers (1,3).",
                retryable=False,
                provider=self.provider,
            )
        return sorted(set(out))

    def _event_filter(self) -> str:
        raw = str(self.options.get("event") or self.options.get("event_filter") or "any").strip().lower()
        aliases = {
            "": "any",
            "any": "any",
            "anyupdate": "row_added_or_updated",
            "any_update": "row_added_or_updated",
            "rowadded": "row_added",
            "row_added": "row_added",
            "rowupdate": "row_updated",
            "row_updated": "row_updated",
            "rowdelete": "row_deleted",
            "row_deleted": "row_deleted",
            "row_added_or_updated": "row_added_or_updated",
        }
        normalized = aliases.get(raw)
        if normalized is None:
            raise PollingError(
                ConnectorErrorCode.BAD_REQUEST,
                f"Unsupported Google Sheets trigger event '{raw}'.",
                retryable=False,
                provider=self.provider,
            )
        return normalized

    def _apply_item_filters(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        event_filter = self._event_filter()
        watch = self._watch_columns()
        if event_filter == "any" and not watch:
            return items
        kept: list[dict[str, Any]] = []
        for item in items:
            event = str(item.get("event") or "")
            if event_filter != "any":
                if event_filter == "row_added_or_updated":
                    if event not in ("row_added", "row_updated"):
                        continue
                elif event != event_filter:
                    continue
            if event == "row_updated" and watch:
                previous = item.get("previous_values")
                current = item.get("values")
                if isinstance(previous, list) and isinstance(current, list):
                    def _at(row: list[Any], idx: int) -> str:
                        cell = row[idx] if idx < len(row) else ""
                        return "" if cell is None else str(cell).strip()

                    if all(_at(previous, idx) == _at(current, idx) for idx in watch):
                        continue
            kept.append(item)
        return kept

    def _revision(self, spreadsheet_id: str, range_: str, values: list[Any]) -> str:
        return _sha256(
            {"spreadsheet_id": spreadsheet_id, "range": range_, "values": values}
        )

    def _cursor(
        self,
        spreadsheet_id: str,
        range_: str,
        values: list[Any],
        snapshot: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return {
            "spreadsheet_id": spreadsheet_id,
            "range": range_,
            "revision": self._revision(spreadsheet_id, range_, values),
            "row_count": len(snapshot),
            "snapshot": snapshot,
        }

    async def initial_cursor(
        self, credentials: Mapping[str, Any]
    ) -> dict[str, Any]:
        creds = await self.resolve_credentials(credentials)
        token = _require_access_token(creds, self.provider, "Google Sheets")
        spreadsheet_id, range_ = self._config()
        async with _use_client(self.http_client) as client:
            payload = await _request_json(
                client,
                "GET",
                self._values_url(),
                headers=_auth_headers(token),
                params={
                    "majorDimension": "ROWS",
                    "valueRenderOption": str(
                        self.options.get("value_render_option") or "FORMATTED_VALUE"
                    ),
                },
                timeout=float(self.options.get("timeout_seconds") or DEFAULT_TIMEOUT),
            )
        values = payload.get("values") if isinstance(payload, dict) else None
        if values is None:
            values = []
        if not isinstance(values, list):
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Google Sheets returned an invalid 'values' field.",
                retryable=False,
                provider=self.provider,
            )
        self._check_row_limit(values)
        snapshot = self._snapshot(values)
        return self._cursor(spreadsheet_id, range_, values, snapshot)

    def _check_row_limit(self, values: list[Any]) -> None:
        max_rows = _cfg_int(self.options, "max_rows", MAX_SNAPSHOT_ROWS, 1, MAX_SNAPSHOT_ROWS)
        if len(values) > max_rows:
            raise PollingError(
                ConnectorErrorCode.BAD_REQUEST,
                f"Google Sheets range returned {len(values)} rows, above the "
                f"configured max_rows={max_rows}; narrow the range instead of "
                "silently dropping rows.",
                retryable=False,
                provider=self.provider,
            )

    async def _fetch_once(
        self, credentials: Mapping[str, Any], cursor: dict[str, Any]
    ) -> PollResult:
        if not isinstance(cursor.get("snapshot"), list):
            baseline = await self.initial_cursor(credentials)
            return PollResult(
                items=[],
                next_cursor=baseline,
                metadata={"baseline": True, "mode": "baseline"},
            )
        return await super()._fetch_once(credentials, cursor)

    def _row_item(
        self,
        event: str,
        entry: Mapping[str, Any],
        values: list[Any],
        *,
        spreadsheet_id: str,
        range_: str,
        revision: str,
        previous_hash: Any = None,
        previous_values: Any = None,
    ) -> dict[str, Any]:
        item: dict[str, Any] = {
            "event": event,
            "spreadsheet_id": spreadsheet_id,
            "range": range_,
            "row": entry.get("row"),
            "key": entry.get("key"),
            "revision": revision,
        }
        if event != "row_deleted":
            item["values"] = values[int(entry["row"])]
        if previous_hash is not None:
            item["previous_hash"] = previous_hash
        if event == "row_updated" and previous_values is not None:
            item["previous_values"] = previous_values
        return item

    def _diff_unkeyed(
        self,
        previous: list[dict[str, Any]],
        current: list[dict[str, Any]],
        values: list[Any],
        *,
        spreadsheet_id: str,
        range_: str,
        revision: str,
    ) -> tuple[list[dict[str, Any]], dict[str, int]]:
        """Content-aware diff when no stable key column is configured.

        Row indexes are not stable after a deletion.  Matching by content
        avoids reporting every shifted row as an update and still reports the
        row whose content disappeared as ``row_deleted``.
        """
        previous_by_key = {
            str(entry.get("key")): entry
            for entry in previous
            if isinstance(entry, dict) and entry.get("key") is not None
        }
        current_by_key = {str(entry["key"]): entry for entry in current}
        previous_hashes = {str(entry.get("hash")) for entry in previous}
        current_hashes = {str(entry.get("hash")) for entry in current}
        items: list[dict[str, Any]] = []
        added = updated = deleted = 0
        handled_previous: set[str] = set()
        handled_current: set[str] = set()
        indexes = sorted(
            {
                int(str(key).split(":", 1)[1])
                for key in set(previous_by_key) | set(current_by_key)
                if str(key).startswith("row:")
                and str(key).split(":", 1)[1].isdigit()
            }
        )
        for index in indexes:
            key = f"row:{index}"
            prior = previous_by_key.get(key)
            entry = current_by_key.get(key)
            if prior is None and entry is None:
                continue
            if prior is None and entry is not None:
                current_hash = str(entry.get("hash"))
                if current_hash in previous_hashes:
                    handled_current.add(key)
                    continue
                added += 1
                items.append(
                    self._row_item(
                        "row_added",
                        entry,
                        values,
                        spreadsheet_id=spreadsheet_id,
                        range_=range_,
                        revision=revision,
                    )
                )
                handled_current.add(key)
                continue
            if entry is None and prior is not None:
                previous_hash = str(prior.get("hash"))
                if previous_hash in current_hashes:
                    handled_previous.add(key)
                    continue
                deleted += 1
                items.append(
                    self._row_item(
                        "row_deleted",
                        prior,
                        values,
                        spreadsheet_id=spreadsheet_id,
                        range_=range_,
                        revision=revision,
                    )
                )
                handled_previous.add(key)
                continue
            assert prior is not None and entry is not None
            previous_hash = str(prior.get("hash"))
            current_hash = str(entry.get("hash"))
            if previous_hash == current_hash:
                handled_previous.add(key)
                handled_current.add(key)
                continue
            if current_hash in previous_hashes and previous_hash in current_hashes:
                # The two rows swapped position; this is a move, not an edit.
                handled_previous.add(key)
                handled_current.add(key)
                continue
            if current_hash in previous_hashes and previous_hash not in current_hashes:
                deleted += 1
                items.append(
                    self._row_item(
                        "row_deleted",
                        prior,
                        values,
                        spreadsheet_id=spreadsheet_id,
                        range_=range_,
                        revision=revision,
                    )
                )
                handled_previous.add(key)
                handled_current.add(key)
                continue
            if previous_hash in current_hashes and current_hash not in previous_hashes:
                added += 1
                items.append(
                    self._row_item(
                        "row_added",
                        entry,
                        values,
                        spreadsheet_id=spreadsheet_id,
                        range_=range_,
                        revision=revision,
                    )
                )
                handled_previous.add(key)
                handled_current.add(key)
                continue
            updated += 1
            items.append(
                self._row_item(
                    "row_updated",
                    entry,
                    values,
                    spreadsheet_id=spreadsheet_id,
                    range_=range_,
                    revision=revision,
                    previous_hash=prior.get("hash"),
                    previous_values=prior.get("values"),
                )
            )
            handled_previous.add(key)
            handled_current.add(key)
        # Duplicate content counts can leave an unmatched occurrence after
        # the index pass; report the extras rather than losing them.
        for key, entry in current_by_key.items():
            if key in handled_current:
                continue
            added += 1
            items.append(
                self._row_item(
                    "row_added",
                    entry,
                    values,
                    spreadsheet_id=spreadsheet_id,
                    range_=range_,
                    revision=revision,
                )
            )
        for key, prior in previous_by_key.items():
            if key in handled_previous:
                continue
            deleted += 1
            items.append(
                self._row_item(
                    "row_deleted",
                    prior,
                    values,
                    spreadsheet_id=spreadsheet_id,
                    range_=range_,
                    revision=revision,
                )
            )
        return items, {"added": added, "updated": updated, "deleted": deleted}

    def parse_response(
        self,
        payload: Any,
        cursor: Mapping[str, Any] | None = None,
    ) -> PollResult:
        cursor = cursor or {}
        if not isinstance(payload, dict):
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Google Sheets returned a non-object payload.",
                retryable=False,
                provider=self.provider,
            )
        values = payload.get("values")
        if values is None:
            values = []
        if not isinstance(values, list):
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Google Sheets returned an invalid 'values' field.",
                retryable=False,
                provider=self.provider,
            )
        self._check_row_limit(values)
        spreadsheet_id = str(
            cursor.get("spreadsheet_id")
            or self.options.get("spreadsheet_id")
            or ""
        ).strip()
        range_ = str(
            payload.get("range")
            or cursor.get("range")
            or self.options.get("range")
            or ""
        ).strip()
        current = self._snapshot(values)
        revision = self._revision(spreadsheet_id, range_, values)
        previous = cursor.get("snapshot")
        if not isinstance(previous, list):
            return PollResult(
                items=[],
                next_cursor=self._cursor(spreadsheet_id, range_, values, current),
                metadata={"baseline": True, "mode": "baseline", "revision": revision},
            )

        key_column = _cfg_int(self.options, "key_column", -1, -1, 1000)
        if key_column < 0:
            items, counts = self._diff_unkeyed(
                [entry for entry in previous if isinstance(entry, dict)],
                current,
                values,
                spreadsheet_id=spreadsheet_id,
                range_=range_,
                revision=revision,
            )
            items = self._apply_item_filters(items)
            counts = {
                "added": sum(1 for item in items if item.get("event") == "row_added"),
                "updated": sum(1 for item in items if item.get("event") == "row_updated"),
                "deleted": sum(1 for item in items if item.get("event") == "row_deleted"),
            }
            return PollResult(
                items=items,
                next_cursor=self._cursor(spreadsheet_id, range_, values, current),
                metadata={
                    "mode": "diff",
                    "revision": revision,
                    "raw_count": len(values),
                    **counts,
                },
            )

        previous_by_key = {
            str(entry.get("key")): entry
            for entry in previous
            if isinstance(entry, dict) and entry.get("key") is not None
        }
        current_by_key = {str(entry["key"]): entry for entry in current}
        items: list[dict[str, Any]] = []
        for entry in current:
            key = str(entry["key"])
            prior = previous_by_key.get(key)
            if prior is None:
                items.append(
                    self._row_item(
                        "row_added",
                        entry,
                        values,
                        spreadsheet_id=spreadsheet_id,
                        range_=range_,
                        revision=revision,
                    )
                )
            elif prior.get("hash") != entry["hash"]:
                items.append(
                    self._row_item(
                        "row_updated",
                        entry,
                        values,
                        spreadsheet_id=spreadsheet_id,
                        range_=range_,
                        revision=revision,
                        previous_hash=prior.get("hash"),
                        previous_values=prior.get("values"),
                    )
                )
        for key, prior in previous_by_key.items():
            if key in current_by_key:
                continue
            items.append(
                self._row_item(
                    "row_deleted",
                    prior,
                    values,
                    spreadsheet_id=spreadsheet_id,
                    range_=range_,
                    revision=revision,
                )
            )
        items = self._apply_item_filters(items)
        added = sum(1 for item in items if item.get("event") == "row_added")
        updated = sum(1 for item in items if item.get("event") == "row_updated")
        deleted = sum(1 for item in items if item.get("event") == "row_deleted")
        return PollResult(
            items=items,
            next_cursor=self._cursor(spreadsheet_id, range_, values, current),
            metadata={
                "mode": "diff",
                "revision": revision,
                "raw_count": len(values),
                "added": added,
                "updated": updated,
                "deleted": deleted,
            },
        )

    def dedupe_key(self, item: Mapping[str, Any]) -> str:
        spreadsheet_id = str(
            item.get("spreadsheet_id")
            or self.options.get("spreadsheet_id")
            or ""
        )
        event = str(item.get("event") or "")
        key = _sha256(item.get("key"))
        if event == "row_deleted":
            return f"sheets:row:{spreadsheet_id}:{key}:deleted"
        return (
            f"sheets:row:{spreadsheet_id}:{key}:{event}:"
            f"{_sha256(item.get('values'))}"
        )


# ----------------------------------------------------------------------
# Salesforce record polling
# ----------------------------------------------------------------------


def _salesforce_default_fields(object_name: str) -> str:
    obj = str(object_name or "").lower()
    if obj == "task":
        return "Id, Subject, Status, Priority, LastModifiedDate"
    if obj == "case":
        return "Id, CaseNumber, Subject, Status, LastModifiedDate"
    if obj == "user":
        return "Id, Name, Email, IsActive"
    if obj == "opportunity":
        return "Id, Name, StageName, Amount, LastModifiedDate"
    if obj in ("contact", "lead", "account"):
        return "Id, Name, LastModifiedDate"
    return "Id, Name, LastModifiedDate"


_SF_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")


class SalesforcePollPoller(NativePoller):
    """Poll Salesforce for records created/updated since the last poll."""

    key = "salesforce_poll_trigger"
    provider = "salesforce"
    credential_type = "salesforce"
    supports_oauth = True

    async def resolve_credentials(
        self, credentials: Mapping[str, Any], *, force_refresh: bool = False
    ) -> dict[str, Any]:
        from app.connectors import ConnectorError
        from app.providers.salesforce import SalesforceProviderClient

        creds = dict(credentials or {})
        if not creds:
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Salesforce trigger needs a salesforce credential; connect Salesforce in Credentials.",
                retryable=False,
                provider=self.provider,
            )
        provider = SalesforceProviderClient()
        try:
            await provider.authenticate(creds, force=force_refresh)
        except ConnectorError as exc:
            code = ConnectorErrorCode.PROVIDER_ERROR
            try:
                code = ConnectorErrorCode(exc.code)
            except ValueError:
                pass
            raise PollingError(
                code,
                str(exc),
                retryable=bool(exc.retryable),
                provider=self.provider,
            ) from exc
        except Exception as exc:
            raise PollingError(
                ConnectorErrorCode.AUTH_FAILED,
                f"Salesforce authentication failed: {exc}",
                retryable=False,
                provider=self.provider,
            ) from exc
        if getattr(provider, "_instance_url", None):
            creds["instance_url"] = provider._instance_url
        return creds

    def _config(self) -> tuple[str, str, str]:
        object_name = str(self.options.get("object_name") or "Account").strip()
        if not _SF_IDENT_RE.fullmatch(object_name):
            raise PollingError(
                ConnectorErrorCode.BAD_REQUEST,
                "Salesforce trigger object_name must be a valid sObject API name.",
                retryable=False,
                provider=self.provider,
            )
        raw_event = str(self.options.get("event_type") or "updated").strip().lower()
        if raw_event in ("created", "create"):
            event_type = "created"
        elif raw_event in ("updated", "update", "any", "modified"):
            event_type = "updated"
        else:
            raise PollingError(
                ConnectorErrorCode.BAD_REQUEST,
                "Salesforce trigger event_type must be created or updated.",
                retryable=False,
                provider=self.provider,
            )
        fields = str(self.options.get("fields") or "").strip() or _salesforce_default_fields(object_name)
        parts = [part.strip() for part in fields.split(",") if part.strip()]
        if not parts or any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", p) for p in parts):
            raise PollingError(
                ConnectorErrorCode.BAD_REQUEST,
                "Salesforce trigger fields must be a comma-separated list of field names.",
                retryable=False,
                provider=self.provider,
            )
        return object_name, event_type, ", ".join(parts)

    async def _fetch_once(
        self, credentials: Mapping[str, Any], cursor: dict[str, Any]
    ) -> PollResult:
        from app.connectors import ConnectorError
        from app.providers.salesforce import SalesforceProviderClient

        object_name, event_type, fields = self._config()
        now_iso = _now_iso()
        since = str((cursor or {}).get("last_checked") or "").strip()
        if not since:
            # Baseline on first poll so activation never replays history.
            return PollResult(
                items=[],
                next_cursor={"last_checked": now_iso},
                metadata={
                    "baseline": True,
                    "mode": "baseline",
                    "object_name": object_name,
                    "event_type": event_type,
                },
            )
        field = "CreatedDate" if event_type == "created" else "LastModifiedDate"
        soql = (
            f"SELECT {fields} FROM {object_name} "
            f"WHERE {field} >= {since} AND {field} <= {now_iso} "
            f"ORDER BY {field} ASC"
        )
        provider = SalesforceProviderClient()
        creds = dict(credentials or {})
        try:
            body = await provider.query(
                creds,
                soql,
                timeout=float(self.options.get("timeout_seconds") or DEFAULT_TIMEOUT),
                max_pages=_cfg_int(self.options, "max_pages", 10, 1, 100),
            )
        except ConnectorError as exc:
            code = ConnectorErrorCode.PROVIDER_ERROR
            try:
                code = ConnectorErrorCode(exc.code)
            except ValueError:
                pass
            raise PollingError(
                code,
                str(exc),
                retryable=bool(exc.retryable),
                provider=self.provider,
            ) from exc
        except Exception as exc:
            raise PollingError(
                ConnectorErrorCode.UNAVAILABLE,
                f"Salesforce poll failed: {exc}",
                retryable=True,
                provider=self.provider,
            ) from exc
        records = body.get("records") if isinstance(body, dict) else []
        if not isinstance(records, list):
            records = []
        items: list[dict[str, Any]] = []
        for rec in records:
            if not isinstance(rec, dict):
                continue
            timestamp = str(
                rec.get(field)
                or rec.get("LastModifiedDate")
                or rec.get("CreatedDate")
                or now_iso
            )
            items.append({
                "event": event_type,
                "object_name": object_name,
                "id": str(rec.get("Id") or rec.get("id") or ""),
                "record": rec,
                "timestamp": timestamp,
                "soql": soql,
            })
        return PollResult(
            items=items,
            next_cursor={"last_checked": now_iso},
            metadata={
                "count": len(items),
                "event_type": event_type,
                "object_name": object_name,
                "soql": soql,
            },
        )

    def dedupe_key(self, item: Mapping[str, Any]) -> str:
        return (
            f"salesforce:{item.get('object_name')}:{item.get('event')}:"
            f"{item.get('id')}:{item.get('timestamp')}"
        )


# ----------------------------------------------------------------------
# Microsoft Graph drive delta (OneDrive / SharePoint)
# ----------------------------------------------------------------------


class _GraphDriveDeltaPoller(NativePoller):
    """Shared Graph drive delta cursor mechanics for file libraries."""

    supports_oauth = True
    reset_status_codes = (410,)

    def _label(self) -> str:
        return "Microsoft Graph drive"

    async def resolve_credentials(
        self, credentials: Mapping[str, Any], *, force_refresh: bool = False
    ) -> dict[str, Any]:
        try:
            return await _graph_access_token(
                credentials, http_client=self.http_client, force_refresh=force_refresh
            )
        except PollingError as exc:
            if exc.code == ConnectorErrorCode.NOT_CONFIGURED.value:
                raise PollingError(
                    ConnectorErrorCode.NOT_CONFIGURED,
                    f"{self._label()} needs a microsoft_graph credential with "
                    "tenant_id, client_id and client_secret (or a delegated "
                    "refresh_token); reconnect the account in Credentials.",
                    retryable=False,
                    provider=self.provider,
                ) from exc
            raise

    def _delta_url(
        self, credentials: Mapping[str, Any], cursor: Mapping[str, Any]
    ) -> str:
        raise NotImplementedError

    def build_request(
        self, credentials: Mapping[str, Any], cursor: Mapping[str, Any] | None
    ) -> PollRequest:
        cursor = cursor or {}
        token = _require_access_token(credentials, self.provider, self._label())
        headers = _auth_headers(token)
        delta_link = str(cursor.get("delta_link") or "").strip()
        next_link = str(cursor.get("next_link") or "").strip()
        if delta_link:
            return PollRequest(
                method="GET",
                url=_assert_graph_url(delta_link),
                headers=headers,
                timeout=float(self.options.get("timeout_seconds") or DEFAULT_TIMEOUT),
            )
        if next_link:
            return PollRequest(
                method="GET",
                url=_assert_graph_url(next_link),
                headers=headers,
                timeout=float(self.options.get("timeout_seconds") or DEFAULT_TIMEOUT),
            )
        return PollRequest(
            method="GET",
            url=self._delta_url(credentials, cursor),
            headers=headers,
            params={"$top": _cfg_int(self.options, "max_results", 200, 1, 1000)},
            timeout=float(self.options.get("timeout_seconds") or DEFAULT_TIMEOUT),
        )

    async def initial_cursor(
        self, credentials: Mapping[str, Any]
    ) -> dict[str, Any]:
        creds = await self.resolve_credentials(credentials)
        token = _require_access_token(creds, self.provider, self._label())
        headers = _auth_headers(token)
        url = self._delta_url(creds, {})
        params: Mapping[str, Any] | None = {"token": "latest"}
        async with _use_client(self.http_client) as client:
            for _ in range(10):
                payload = await _request_json(
                    client,
                    "GET",
                    url,
                    headers=headers,
                    params=params,
                    timeout=float(self.options.get("timeout_seconds") or DEFAULT_TIMEOUT),
                )
                params = None
                if not isinstance(payload, dict):
                    break
                delta_link = str(payload.get("@odata.deltaLink") or "").strip()
                if delta_link:
                    return {"delta_link": _assert_graph_url(delta_link)}
                next_link = str(payload.get("@odata.nextLink") or "").strip()
                if not next_link:
                    break
                url = _assert_graph_url(next_link)
        raise PollingError(
            ConnectorErrorCode.PROVIDER_ERROR,
            f"{self._label()} did not return a deltaLink for token=latest.",
            retryable=False,
            provider=self.provider,
        )

    async def _fetch_once(
        self, credentials: Mapping[str, Any], cursor: dict[str, Any]
    ) -> PollResult:
        if not cursor.get("delta_link") and not cursor.get("next_link"):
            cursor = {**cursor, **await self.initial_cursor(credentials)}
        return await super()._fetch_once(credentials, cursor)

    def parse_response(
        self,
        payload: Any,
        cursor: Mapping[str, Any] | None = None,
    ) -> PollResult:
        cursor = cursor or {}
        if not isinstance(payload, dict):
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                f"{self._label()} returned a non-object payload.",
                retryable=False,
                provider=self.provider,
            )
        raw_items = payload.get("value")
        if raw_items is None:
            raw_items = []
        if not isinstance(raw_items, list):
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                f"{self._label()} returned an invalid 'value' field.",
                retryable=False,
                provider=self.provider,
            )
        items: list[dict[str, Any]] = []
        removed = 0
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            if entry.get("@removed") is not None:
                removed += 1
                items.append({**entry, "deleted": True})
            else:
                items.append(entry)
        next_cursor = dict(cursor)
        delta_link = str(payload.get("@odata.deltaLink") or "").strip()
        next_link = str(payload.get("@odata.nextLink") or "").strip()
        if delta_link:
            next_cursor = {"delta_link": _assert_graph_url(delta_link)}
        elif next_link:
            next_cursor["next_link"] = _assert_graph_url(next_link)
        else:
            next_cursor.pop("next_link", None)
        return PollResult(
            items=items,
            next_cursor=next_cursor,
            metadata={
                "raw_count": len(raw_items),
                "removed_count": removed,
                "mode": "delta",
            },
        )

    def _item_version(self, item: Mapping[str, Any]) -> str:
        return str(
            item.get("eTag")
            or item.get("cTag")
            or item.get("lastModifiedDateTime")
            or item.get("size")
            or ""
        ).strip()

    def _short_provider(self) -> str:
        return "graph"

    def dedupe_key(self, item: Mapping[str, Any]) -> str:
        prefix = self._short_provider()
        item_id = str(item.get("id") or "").strip()
        if item_id and item.get("deleted"):
            return f"{prefix}:deleted:{item_id}"
        if item_id:
            version = self._item_version(item)
            if version:
                return f"{prefix}:item:{item_id}:{version}"
            return f"{prefix}:item:{item_id}"
        return _key(f"{prefix}:item", item)


class MicrosoftOneDrivePoller(_GraphDriveDeltaPoller):
    """Graph OneDrive drive delta with a 410-resync cursor."""

    key = "microsoft_one_drive_trigger"
    provider = "microsoft_one_drive"
    credential_type = "microsoft_graph"

    def _label(self) -> str:
        return "Microsoft OneDrive"

    def _short_provider(self) -> str:
        return "onedrive"

    def _delta_url(
        self, credentials: Mapping[str, Any], cursor: Mapping[str, Any]
    ) -> str:
        drive_id = str(
            self.options.get("drive_id") or cursor.get("drive_id") or ""
        ).strip()
        user_id = str(self.options.get("user_id") or "").strip()
        folder_id = str(self.options.get("folder_id") or "").strip()
        if drive_id:
            base = f"/drives/{quote(drive_id, safe='')}"
        elif user_id:
            base = f"/users/{quote(user_id, safe='')}/drive"
        elif credentials.get("refresh_token"):
            base = "/me/drive"
        else:
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                "App-only OneDrive polling needs a 'drive_id' or 'user_id' option "
                "because Graph /me is delegated-only.",
                retryable=False,
                provider=self.provider,
            )
        if folder_id:
            base = f"{base}/items/{quote(folder_id, safe='')}"
        else:
            base = f"{base}/root"
        return f"{GRAPH_API_BASE}{base}/delta"


class MicrosoftSharePointPoller(_GraphDriveDeltaPoller):
    """Graph SharePoint site drive delta with a 410-resync cursor."""

    key = "microsoft_share_point_trigger"
    provider = "microsoft_share_point"
    credential_type = "microsoft_graph"

    def _label(self) -> str:
        return "Microsoft SharePoint"

    def _short_provider(self) -> str:
        return "sharepoint"

    def _site_base(self, cursor: Mapping[str, Any]) -> str:
        site_id = str(
            self.options.get("site_id") or cursor.get("site_id") or ""
        ).strip()
        hostname = str(self.options.get("site_hostname") or "").strip()
        site_path = str(self.options.get("site_path") or "").strip()
        if site_id:
            return f"/sites/{quote(site_id, safe=',')}"
        if hostname and site_path:
            clean = site_path.strip("/")
            host = quote(hostname, safe=".-")
            if not clean:
                return f"/sites/{host}"
            encoded = quote(clean, safe="/-._~")
            # Graph's hostname-addressed site form needs a trailing colon
            # before a sub-resource: /sites/{host}:/{path}:/drive/...
            return f"/sites/{host}:/{encoded}:"
        raise PollingError(
            ConnectorErrorCode.NOT_CONFIGURED,
            "SharePoint trigger requires a 'site_id' option, or both "
            "'site_hostname' and 'site_path'.",
            retryable=False,
            provider=self.provider,
        )

    def _delta_url(
        self, credentials: Mapping[str, Any], cursor: Mapping[str, Any]
    ) -> str:
        site_base = self._site_base(cursor)
        drive_id = str(
            self.options.get("drive_id") or cursor.get("drive_id") or ""
        ).strip()
        folder_id = str(self.options.get("folder_id") or "").strip()
        if drive_id:
            base = f"{site_base}/drives/{quote(drive_id, safe='')}"
        else:
            base = f"{site_base}/drive"
        if folder_id:
            base = f"{base}/items/{quote(folder_id, safe='')}"
        else:
            base = f"{base}/root"
        return f"{GRAPH_API_BASE}{base}/delta"


# ----------------------------------------------------------------------
# Local filesystem (mtime/size/inode polling, not inotify)
# ----------------------------------------------------------------------


class LocalFilePoller(NativePoller):
    """Filesystem snapshot poller; events are observed at poll boundaries."""

    key = "local_file_trigger"
    provider = "local_file"
    credential_type = None

    def _root(self) -> Path:
        raw = str(self.options.get("path") or "").strip()
        if not raw:
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Local File trigger requires a 'path' option.",
                retryable=False,
                provider=self.provider,
            )
        try:
            return Path(raw).expanduser().resolve(strict=False)
        except (OSError, RuntimeError) as exc:
            raise PollingError(
                ConnectorErrorCode.BAD_REQUEST,
                "Local File trigger path could not be resolved.",
                retryable=False,
                provider=self.provider,
            ) from exc

    def _pattern(self) -> str:
        return str(self.options.get("pattern") or "*").strip() or "*"

    def _max_files(self) -> int:
        return _cfg_int(self.options, "max_files", MAX_LOCAL_FILES, 1, MAX_LOCAL_FILES)

    def _signature(self, path: Path, base: Path) -> tuple[str, list[int]] | None:
        try:
            stat = os.stat(path, follow_symlinks=False)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise PollingError(
                ConnectorErrorCode.FORBIDDEN,
                f"Local File trigger cannot stat '{path.name}': {exc.strerror or exc}.",
                retryable=False,
                provider=self.provider,
            ) from exc
        relative = os.path.relpath(path, base).replace("\\", "/")
        return relative, [
            int(stat.st_mtime_ns),
            int(stat.st_size),
            int(getattr(stat, "st_ino", 0) or 0),
        ]

    def _scan(self) -> dict[str, list[int]]:
        root = self._root()
        if not root.exists():
            raise PollingError(
                ConnectorErrorCode.NOT_FOUND,
                "Local File trigger path does not exist.",
                retryable=False,
                provider=self.provider,
            )
        pattern = self._pattern()
        recursive = bool(self.options.get("recursive", True))
        snapshot: dict[str, list[int]] = {}
        if root.is_file():
            found = self._signature(root, root.parent)
            if found is not None:
                snapshot[found[0]] = found[1]
        elif root.is_dir():
            if recursive:
                for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
                    dirnames[:] = [
                        name
                        for name in dirnames
                        if not os.path.islink(os.path.join(dirpath, name))
                    ]
                    for name in filenames:
                        if not fnmatch.fnmatch(name, pattern):
                            continue
                        path = Path(dirpath) / name
                        if path.is_symlink():
                            continue
                        found = self._signature(path, root)
                        if found is not None:
                            snapshot[found[0]] = found[1]
            else:
                with os.scandir(root) as entries:
                    for entry in entries:
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        if not fnmatch.fnmatch(entry.name, pattern):
                            continue
                        found = self._signature(Path(entry.path), root)
                        if found is not None:
                            snapshot[found[0]] = found[1]
        else:
            raise PollingError(
                ConnectorErrorCode.NOT_FOUND,
                "Local File trigger path is neither a file nor a directory.",
                retryable=False,
                provider=self.provider,
            )
        max_files = self._max_files()
        if len(snapshot) > max_files:
            raise PollingError(
                ConnectorErrorCode.BAD_REQUEST,
                f"Local File trigger found {len(snapshot)} files, above "
                f"max_files={max_files}; narrow the path or pattern instead of "
                "silently dropping files.",
                retryable=False,
                provider=self.provider,
            )
        return snapshot

    def _cursor(self, snapshot: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "snapshot": dict(snapshot),
            "mode": "mtime_poll",
            "scanned_at": _now_iso(),
        }

    async def initial_cursor(
        self, credentials: Mapping[str, Any]
    ) -> dict[str, Any]:
        return self._cursor(self._scan())

    def build_request(
        self, credentials: Mapping[str, Any], cursor: Mapping[str, Any] | None
    ) -> PollRequest:
        root = self._root()
        return PollRequest(
            method="SCAN",
            url=root.as_uri(),
            params={
                "path": str(root),
                "recursive": bool(self.options.get("recursive", True)),
                "pattern": self._pattern(),
                "max_files": self._max_files(),
            },
            transport="filesystem",
            timeout=float(self.options.get("timeout_seconds") or DEFAULT_TIMEOUT),
        )

    async def _fetch_once(
        self, credentials: Mapping[str, Any], cursor: dict[str, Any]
    ) -> PollResult:
        if not isinstance(cursor.get("snapshot"), dict):
            baseline = self._cursor(self._scan())
            return PollResult(
                items=[],
                next_cursor=baseline,
                metadata={"baseline": True, "mode": "baseline", "watcher": "mtime_poll"},
            )
        snapshot = self._scan()
        return self.parse_response(
            {"entries": snapshot, "root": str(self._root())}, cursor
        )

    def parse_response(
        self,
        payload: Any,
        cursor: Mapping[str, Any] | None = None,
    ) -> PollResult:
        cursor = cursor or {}
        if not isinstance(payload, dict) or not isinstance(payload.get("entries"), dict):
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Local File poller received an invalid snapshot payload.",
                retryable=False,
                provider=self.provider,
            )
        try:
            current: dict[str, list[int]] = {
                str(key): [int(value) for value in values]
                for key, values in payload["entries"].items()
                if isinstance(values, (list, tuple)) and len(values) >= 3
            }
            root = str(payload.get("root") or self._root())
            previous_raw = cursor.get("snapshot")
            previous: dict[str, list[int]] = (
                {
                    str(key): [int(value) for value in values]
                    for key, values in previous_raw.items()
                    if isinstance(values, (list, tuple)) and len(values) >= 3
                }
                if isinstance(previous_raw, dict)
                else {}
            )
        except (TypeError, ValueError) as exc:
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Local File poller received a malformed snapshot signature.",
                retryable=False,
                provider=self.provider,
            ) from exc
        items: list[dict[str, Any]] = []
        created = modified = deleted = 0
        for relative in sorted(current):
            signature = current[relative]
            prior = previous.get(relative)
            event = None
            if prior is None:
                event = "created"
                created += 1
            elif prior != signature:
                event = "modified"
                modified += 1
            if event is None:
                continue
            items.append(
                {
                    "event": event,
                    "path": str(Path(root) / relative),
                    "relative_path": relative,
                    "size": signature[1],
                    "mtime_ns": signature[0],
                    "inode": signature[2],
                    "is_directory": False,
                    "watcher": "mtime_poll",
                }
            )
        for relative in sorted(previous):
            if relative in current:
                continue
            signature = previous[relative]
            deleted += 1
            items.append(
                {
                    "event": "deleted",
                    "path": str(Path(root) / relative),
                    "relative_path": relative,
                    "size": signature[1],
                    "mtime_ns": signature[0],
                    "inode": signature[2],
                    "is_directory": False,
                    "watcher": "mtime_poll",
                }
            )
        return PollResult(
            items=items,
            next_cursor=self._cursor(current),
            metadata={
                "mode": "diff",
                "watcher": "mtime_poll",
                "note": "mtime/size/inode snapshot; no inotify or watchdog claim",
                "created": created,
                "modified": modified,
                "deleted": deleted,
            },
        )

    def dedupe_key(self, item: Mapping[str, Any]) -> str:
        relative = str(item.get("relative_path") or item.get("path") or "")
        event = str(item.get("event") or "")
        if event == "deleted":
            return f"local_file:deleted:{_sha256(relative)}"
        return (
            f"local_file:{event}:{_sha256(relative)}:"
            f"{item.get('mtime_ns')}:{item.get('size')}"
        )


# ----------------------------------------------------------------------
# Server-Sent Events
# ----------------------------------------------------------------------


def _parse_sse_lines(lines: Any) -> list[dict[str, Any]]:
    """Parse SSE lines into event dictionaries (shared by stream and tests)."""
    events: list[dict[str, Any]] = []
    data: list[str] = []
    event_type = "message"
    event_id: str | None = None
    last_id = ""
    retry_ms: int | None = None

    def flush() -> None:
        nonlocal data, event_type, event_id, retry_ms
        if data:
            event = {
                "id": event_id,
                "event": event_type or "message",
                "data": "\n".join(data),
                "_last_event_id": last_id,
            }
            if retry_ms is not None:
                event["retry_ms"] = retry_ms
            events.append(event)
        data = []
        event_type = "message"
        event_id = None
        retry_ms = None

    for raw_line in lines:
        line = (
            raw_line.decode("utf-8", errors="replace")
            if isinstance(raw_line, (bytes, bytearray))
            else str(raw_line)
        )
        if line == "":
            flush()
            continue
        if line.startswith(":"):
            continue
        field, sep, value = line.partition(":")
        if not sep:
            value = ""
        elif value.startswith(" "):
            value = value[1:]
        if field == "data":
            data.append(value)
        elif field == "event":
            event_type = value or "message"
        elif field == "id":
            if "\x00" not in value:
                event_id = value
                last_id = value
        elif field == "retry":
            if value.isdigit():
                retry_ms = int(value)
    flush()
    return events


class SsePoller(NativePoller):
    """Bounded reconnecting SSE client with Last-Event-ID replay."""

    key = "sse_trigger"
    provider = "sse"
    credential_type = None

    def _url(self) -> str:
        url = str(self.options.get("url") or "").strip()
        parsed = urlparse(url)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            raise PollingError(
                ConnectorErrorCode.BAD_REQUEST,
                "SSE trigger requires a valid http:// or https:// stream URL.",
                retryable=False,
                provider=self.provider,
            )
        if parsed.username or parsed.password:
            raise PollingError(
                ConnectorErrorCode.BAD_REQUEST,
                "SSE URL credentials are not allowed; use an SSE credential.",
                retryable=False,
                provider=self.provider,
            )
        return url

    def _headers(self, credentials: Mapping[str, Any], cursor: Mapping[str, Any]) -> dict[str, str]:
        headers = {
            "Accept": "text/event-stream",
            "Cache-Control": "no-cache",
            "Accept-Encoding": "identity",
            "User-Agent": "Flowsmith-SSE-Poller/1.0",
        }
        last_event_id = str(cursor.get("last_event_id") or "").strip()
        if last_event_id:
            if "\r" in last_event_id or "\n" in last_event_id:
                raise PollingError(
                    ConnectorErrorCode.BAD_REQUEST,
                    "SSE Last-Event-ID cursor contains invalid header characters.",
                    retryable=False,
                    provider=self.provider,
                )
            headers["Last-Event-ID"] = last_event_id
        username = str(credentials.get("username") or "").strip()
        password = str(credentials.get("password") or "")
        token = str(
            credentials.get("bearer_token") or credentials.get("token") or ""
        ).strip()
        if username and password:
            import base64

            encoded = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {encoded}"
        elif token:
            headers["Authorization"] = f"Bearer {token}"
        api_key = str(credentials.get("api_key") or "").strip()
        if api_key:
            headers["X-Api-Key"] = api_key
        return headers

    def build_request(
        self, credentials: Mapping[str, Any], cursor: Mapping[str, Any] | None
    ) -> PollRequest:
        cursor = cursor or {}
        return PollRequest(
            method="GET",
            url=self._url(),
            headers=self._headers(credentials, cursor),
            timeout=float(self.options.get("timeout_seconds") or DEFAULT_TIMEOUT),
        )

    async def initial_cursor(
        self, credentials: Mapping[str, Any]
    ) -> dict[str, Any]:
        return {}

    def _idle_timeout(self) -> float:
        return _cfg_float(self.options, "idle_timeout_seconds", 10.0, 0.05, 120.0)

    async def _stream_client(self) -> Any:
        if self.http_client is not None:
            if hasattr(self.http_client, "stream"):
                return self.http_client
            if hasattr(self.http_client, "request"):
                # Non-streaming test/fallback client: _stream_events reads the
                # whole event-stream body with one GET.
                return self.http_client
            ensure = getattr(self.http_client, "_ensure_client", None)
            if ensure is not None:
                return await ensure()
        from app.security.safe_http_client import get_safe_http_client

        safe = get_safe_http_client()
        ensure = getattr(safe, "_ensure_client", None)
        if ensure is None:
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                "The shared HTTP client does not expose a streaming transport.",
                retryable=False,
                provider=self.provider,
            )
        return await ensure()

    async def _stream_events(
        self, request: PollRequest
    ) -> AsyncIterator[dict[str, Any]]:
        client = await self._stream_client()
        try:
            if not hasattr(client, "stream"):
                response = await client.request(
                    request.method,
                    request.url,
                    headers=request.headers,
                    params=request.params or None,
                    timeout=request.timeout,
                )
                status = int(getattr(response, "status_code", 0) or 0)
                if status == 204:
                    return
                raise_for_status(response, self.provider)
                body = getattr(response, "text", "") or getattr(
                    response, "content", b""
                )
                if isinstance(body, (bytes, bytearray)):
                    body = bytes(body).decode("utf-8", errors="replace")
                for event in _parse_sse_lines(str(body).splitlines()):
                    yield event
                return
            async with client.stream(
                request.method,
                request.url,
                headers=request.headers,
                params=request.params or None,
                timeout=request.timeout,
            ) as response:
                status = int(getattr(response, "status_code", 0) or 0)
                if status == 204:
                    return
                raise_for_status(response, self.provider)
                data: list[str] = []
                event_type = "message"
                event_id: str | None = None
                last_id = ""
                retry_ms: int | None = None
                async for raw_line in response.aiter_lines():
                    line = (
                        raw_line.decode("utf-8", errors="replace")
                        if isinstance(raw_line, (bytes, bytearray))
                        else str(raw_line)
                    )
                    if line == "":
                        if data:
                            event: dict[str, Any] = {
                                "id": event_id,
                                "event": event_type or "message",
                                "data": "\n".join(data),
                            }
                            if retry_ms is not None:
                                event["retry_ms"] = retry_ms
                            event["_last_event_id"] = last_id
                            yield event
                        data = []
                        event_type = "message"
                        event_id = None
                        retry_ms = None
                        continue
                    if line.startswith(":"):
                        continue
                    field, sep, value = line.partition(":")
                    if not sep:
                        value = ""
                    elif value.startswith(" "):
                        value = value[1:]
                    if field == "data":
                        data.append(value)
                    elif field == "event":
                        event_type = value or "message"
                    elif field == "id":
                        if "\x00" not in value:
                            event_id = value
                            last_id = value
                    elif field == "retry":
                        if value.isdigit():
                            retry_ms = int(value)
                if data:
                    event = {
                        "id": event_id,
                        "event": event_type or "message",
                        "data": "\n".join(data),
                        "_last_event_id": last_id,
                    }
                    if retry_ms is not None:
                        event["retry_ms"] = retry_ms
                    yield event
        except PollingError:
            raise
        except httpx.TimeoutException as exc:
            raise PollingError(
                ConnectorErrorCode.TIMEOUT,
                "SSE stream timed out.",
                retryable=True,
                provider=self.provider,
            ) from exc
        except Exception as exc:
            raise PollingError(
                ConnectorErrorCode.UNAVAILABLE,
                f"SSE stream is unreachable: {type(exc).__name__}.",
                retryable=True,
                provider=self.provider,
            ) from exc

    async def _collect(
        self,
        credentials: Mapping[str, Any],
        cursor: Mapping[str, Any],
    ) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
        last_id = str(cursor.get("last_event_id") or "").strip()
        retry_ms = _cfg_int(self.options, "retry_ms", 1000, 0, 60_000)
        if cursor.get("retry_ms") is not None:
            retry_ms = _cfg_int(cursor, "retry_ms", retry_ms, 0, 60_000)
        max_events = _cfg_int(self.options, "max_events", 100, 1, MAX_SSE_EVENTS)
        attempts = _cfg_int(self.options, "reconnect_attempts", 2, 0, 5) + 1
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        reconnects = 0
        for attempt in range(attempts):
            request = self.build_request(credentials, {"last_event_id": last_id})
            timed_out = False
            try:
                async with asyncio.timeout(self._idle_timeout()):
                    async for event in self._stream_events(request):
                        event_last_id = str(event.get("_last_event_id") or "").strip()
                        if event_last_id:
                            last_id = event_last_id
                        if event.get("retry_ms") is not None:
                            retry_ms = _cfg_int(event, "retry_ms", retry_ms, 0, 60_000)
                        event.pop("_last_event_id", None)
                        key = self.dedupe_key(event)
                        if key in seen:
                            continue
                        seen.add(key)
                        items.append(event)
                        if len(items) >= max_events:
                            break
            except TimeoutError:
                timed_out = True
            except PollingError as exc:
                if not exc.retryable or attempt >= attempts - 1:
                    raise
                reconnects += 1
                await asyncio.sleep(min(retry_ms / 1000.0, 5.0))
                continue
            if len(items) >= max_events or timed_out:
                break
            if attempt < attempts - 1:
                reconnects += 1
                await asyncio.sleep(min(retry_ms / 1000.0, 5.0))
        next_cursor = dict(cursor)
        if last_id:
            next_cursor["last_event_id"] = last_id
        else:
            next_cursor.pop("last_event_id", None)
        next_cursor["retry_ms"] = retry_ms
        return (
            items,
            next_cursor,
            {
                "mode": "sse",
                "event_count": len(items),
                "reconnects": reconnects,
            },
        )

    async def _fetch_once(
        self, credentials: Mapping[str, Any], cursor: dict[str, Any]
    ) -> PollResult:
        items, next_cursor, metadata = await self._collect(credentials, cursor)
        return PollResult(items=items, next_cursor=next_cursor, metadata=metadata)

    def parse_response(
        self,
        payload: Any,
        cursor: Mapping[str, Any] | None = None,
    ) -> PollResult:
        cursor = cursor or {}
        body = payload.get("body") if isinstance(payload, dict) else payload
        if isinstance(body, str):
            text = body
        elif isinstance(body, (bytes, bytearray)):
            text = bytes(body).decode("utf-8", errors="replace")
        else:
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "SSE poller received a non-text payload.",
                retryable=False,
                provider=self.provider,
            )
        events = _parse_sse_lines(text.splitlines())
        last_id = str(cursor.get("last_event_id") or "").strip()
        retry_ms = cursor.get("retry_ms")
        for event in events:
            event_last_id = str(event.pop("_last_event_id", "") or "").strip()
            if event_last_id:
                last_id = event_last_id
            if event.get("retry_ms") is not None:
                retry_ms = event["retry_ms"]
        next_cursor = dict(cursor)
        if last_id:
            next_cursor["last_event_id"] = last_id
        if retry_ms is not None:
            next_cursor["retry_ms"] = retry_ms
        return PollResult(
            items=events,
            next_cursor=next_cursor,
            metadata={"mode": "sse", "event_count": len(events)},
        )

    def dedupe_key(self, item: Mapping[str, Any]) -> str:
        event_id = str(item.get("id") or "").strip()
        if event_id:
            return f"sse:event:{event_id}"
        return _key(
            "sse:event",
            {"event": item.get("event"), "data": item.get("data")},
        )


# ----------------------------------------------------------------------
# Registry, node schemas and explicit integration
# ----------------------------------------------------------------------


EXTRA_NATIVE_POLLERS: dict[str, type[NativePoller]] = {
    GoogleDrivePoller.key: GoogleDrivePoller,
    GoogleSheetsPoller.key: GoogleSheetsPoller,
    SalesforcePollPoller.key: SalesforcePollPoller,
    MicrosoftOneDrivePoller.key: MicrosoftOneDrivePoller,
    MicrosoftSharePointPoller.key: MicrosoftSharePointPoller,
    LocalFilePoller.key: LocalFilePoller,
    SsePoller.key: SsePoller,
}

EXTRA_NATIVE_POLLER_NODE_TYPES: dict[str, str] = {
    key: key for key in EXTRA_NATIVE_POLLERS
}

EXTRA_NODE_OPTION_FIELDS: dict[str, tuple[str, ...]] = {
    "google_drive_trigger": ("drive_id", "max_results", "timeout_seconds"),
    "google_sheets_trigger": (
        "spreadsheet_id",
        "range",
        "key_column",
        "max_rows",
        "value_render_option",
        "event",
        "columns_to_watch",
        "include_previous_values",
        "timeout_seconds",
    ),
    "salesforce_poll_trigger": (
        "object_name",
        "event_type",
        "fields",
        "max_pages",
        "timeout_seconds",
    ),
    "microsoft_one_drive_trigger": (
        "drive_id",
        "user_id",
        "folder_id",
        "max_results",
        "timeout_seconds",
    ),
    "microsoft_share_point_trigger": (
        "site_id",
        "site_hostname",
        "site_path",
        "drive_id",
        "folder_id",
        "max_results",
        "timeout_seconds",
    ),
    "local_file_trigger": (
        "path",
        "recursive",
        "pattern",
        "max_files",
        "timeout_seconds",
    ),
    "sse_trigger": (
        "url",
        "max_events",
        "idle_timeout_seconds",
        "reconnect_attempts",
        "retry_ms",
        "timeout_seconds",
    ),
}

UNSUPPORTED_EXTRA_NATIVE_POLLERS: dict[str, str] = {
    "microsoft_teams_trigger": (
        "microsoft_teams_trigger (Microsoft Teams) is not implemented as a "
        "poller: Graph Teams message delta is scoped per channel, per channel "
        "reply thread, or per chat, and each scope has its own "
        "@odata.deltaLink, so there is no uniform cursor across a team or "
        "across the user's chats. Teams delta also has no token=latest "
        "bootstrap (token=latest is documented for OneDrive/SharePoint and "
        "$deltatoken=latest for Entra resources), so a first poll would "
        "replay the current message page instead of starting from now."
    ),
}

_TRACKED_UNSUPPORTED_KEYS = set(EXTRA_NATIVE_POLLERS) | set(UNSUPPORTED_EXTRA_NATIVE_POLLERS)
_ORIGINAL_UNSUPPORTED_REASONS: dict[str, str] = {
    key: reason
    for key, reason in _base_native.UNSUPPORTED_NATIVE_POLLERS.items()
    if key in _TRACKED_UNSUPPORTED_KEYS
}

#: Compatibility aliases used by integration code that names the mappings
#: with a different word order.
UNSUPPORTED_NATIVE_POLLERS_EXTRA = UNSUPPORTED_EXTRA_NATIVE_POLLERS
EXTRA_POLLERS = EXTRA_NATIVE_POLLERS
SUPPORTED_NATIVE_POLLERS = EXTRA_NATIVE_POLLERS
UNSUPPORTED_EXTRA_POLLERS = UNSUPPORTED_EXTRA_NATIVE_POLLERS
UNSUPPORTED_NATIVE_POLLERS = UNSUPPORTED_EXTRA_NATIVE_POLLERS


# -- node parameter schemas ---------------------------------------------


class GoogleDriveTriggerParams(BaseModel):
    interval_seconds: int = Field(default=60, ge=30, le=86400)
    drive_id: str = Field(default="", max_length=255)
    max_results: int = Field(default=100, ge=1, le=1000)
    timeout_seconds: float = Field(default=30.0, ge=5, le=120)


class GoogleSheetsTriggerParams(BaseModel):
    interval_seconds: int = Field(default=60, ge=30, le=86400)
    spreadsheet_id: str = Field(min_length=1, max_length=255)
    range: str = Field(min_length=1, max_length=255)
    key_column: int = Field(
        default=-1,
        ge=-1,
        le=1000,
        description="0-based column used as a stable row key; -1 uses row index.",
    )
    max_rows: int = Field(default=2000, ge=1, le=MAX_SNAPSHOT_ROWS)
    value_render_option: str = Field(default="FORMATTED_VALUE", max_length=32)
    event: Literal[
        "any", "row_added", "row_updated", "row_deleted", "row_added_or_updated"
    ] = Field(
        default="any",
        description="Only emit this row event (any = added, updated and deleted).",
    )
    columns_to_watch: str = Field(
        default="",
        max_length=500,
        description="Comma-separated column letters (A,C) or 1-based numbers (1,3) to watch; empty = all columns.",
    )
    include_previous_values: bool = Field(
        default=False,
        description="Include previous_values on row_updated events.",
    )
    timeout_seconds: float = Field(default=30.0, ge=5, le=120)


class SalesforcePollTriggerParams(BaseModel):
    interval_seconds: int = Field(default=60, ge=30, le=86400)
    object_name: str = Field(
        default="Account",
        min_length=1,
        max_length=255,
        pattern=r"^[A-Za-z_][A-Za-z0-9_]*$",
        description="Standard or custom sObject API name to watch.",
    )
    event_type: Literal["updated", "created"] = Field(
        default="updated",
        description="Emit records created or modified since the previous poll.",
    )
    fields: str = Field(
        default="",
        max_length=2000,
        description="Comma-separated fields to return; empty = sensible defaults.",
    )
    max_pages: int = Field(default=10, ge=1, le=100)
    timeout_seconds: float = Field(default=30.0, ge=5, le=120)


class MicrosoftOneDriveTriggerParams(BaseModel):
    interval_seconds: int = Field(default=60, ge=30, le=86400)
    drive_id: str = Field(default="", max_length=255)
    user_id: str = Field(default="", max_length=255)
    folder_id: str = Field(default="", max_length=255)
    max_results: int = Field(default=200, ge=1, le=1000)
    timeout_seconds: float = Field(default=30.0, ge=5, le=120)


class MicrosoftSharePointTriggerParams(BaseModel):
    interval_seconds: int = Field(default=60, ge=30, le=86400)
    site_id: str = Field(default="", max_length=512)
    site_hostname: str = Field(default="", max_length=255)
    site_path: str = Field(default="", max_length=512)
    drive_id: str = Field(default="", max_length=255)
    folder_id: str = Field(default="", max_length=255)
    max_results: int = Field(default=200, ge=1, le=1000)
    timeout_seconds: float = Field(default=30.0, ge=5, le=120)

    @model_validator(mode="after")
    def require_site(self):
        if not self.site_id and not (self.site_hostname and self.site_path):
            raise ValueError("Provide site_id, or both site_hostname and site_path.")
        return self


class LocalFileTriggerParams(BaseModel):
    interval_seconds: int = Field(default=60, ge=30, le=86400)
    path: str = Field(min_length=1, max_length=4096)
    recursive: bool = True
    pattern: str = Field(default="*", min_length=1, max_length=255)
    max_files: int = Field(default=MAX_LOCAL_FILES, ge=1, le=MAX_LOCAL_FILES)
    timeout_seconds: float = Field(default=30.0, ge=1, le=120)


class SseTriggerParams(BaseModel):
    interval_seconds: int = Field(default=60, ge=30, le=86400)
    url: str = Field(min_length=8, max_length=2048)
    max_events: int = Field(default=100, ge=1, le=MAX_SSE_EVENTS)
    idle_timeout_seconds: float = Field(default=10.0, ge=0.05, le=120)
    reconnect_attempts: int = Field(default=2, ge=0, le=5)
    retry_ms: int = Field(default=1000, ge=0, le=60_000)
    timeout_seconds: float = Field(default=30.0, ge=5, le=120)

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        value = value.strip()
        parsed = urlparse(value)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            raise ValueError("SSE URL must be a valid http:// or https:// URL.")
        if parsed.username or parsed.password:
            raise ValueError("SSE URL must not contain embedded credentials.")
        return value


# -- node classes -------------------------------------------------------


def _extra_node_classes():
    """Build node classes lazily to avoid importing the node registry here."""
    # Import the registry first so its built-in loader completes before the
    # native polling module is imported.  Importing that module first would
    # re-enter the registry while it is still initializing.
    import app.nodes.registry  # noqa: F401
    from app.nodes.native_polling_triggers import NativePollingTriggerNode

    class GoogleDriveTriggerNode(NativePollingTriggerNode):
        node_type = "google_drive_trigger"
        display_name = "Google Drive Trigger"
        description = "Poll Drive changes with a startPageToken and 410 resync."
        icon = "google_drive"
        credential_types = ["google_drive"]
        parameters_schema = GoogleDriveTriggerParams
        native_poller_key = GoogleDrivePoller.key

    class GoogleSheetsTriggerNode(NativePollingTriggerNode):
        node_type = "google_sheets_trigger"
        display_name = "Google Sheets Trigger"
        description = "Poll sheet values and emit row_added, row_updated and row_deleted events."
        icon = "google_sheets"
        credential_types = ["google_sheets"]
        parameters_schema = GoogleSheetsTriggerParams
        native_poller_key = GoogleSheetsPoller.key

    class SalesforcePollTriggerNode(NativePollingTriggerNode):
        node_type = "salesforce_poll_trigger"
        display_name = "Salesforce Record Trigger"
        description = "Poll Salesforce for records created or updated since the previous poll."
        icon = "salesforce"
        credential_types = ["salesforce"]
        parameters_schema = SalesforcePollTriggerParams
        native_poller_key = SalesforcePollPoller.key

    class MicrosoftOneDriveTriggerNode(NativePollingTriggerNode):
        node_type = "microsoft_one_drive_trigger"
        display_name = "Microsoft OneDrive Trigger"
        description = "Poll a Graph drive delta feed with 410 resync."
        icon = "one_drive"
        credential_types = ["microsoft_graph"]
        parameters_schema = MicrosoftOneDriveTriggerParams
        native_poller_key = MicrosoftOneDrivePoller.key

    class MicrosoftSharePointTriggerNode(NativePollingTriggerNode):
        node_type = "microsoft_share_point_trigger"
        display_name = "Microsoft SharePoint Trigger"
        description = "Poll a Graph SharePoint site drive delta feed."
        icon = "share_point"
        credential_types = ["microsoft_graph"]
        parameters_schema = MicrosoftSharePointTriggerParams
        native_poller_key = MicrosoftSharePointPoller.key

    class LocalFileTriggerNode(NativePollingTriggerNode):
        node_type = "local_file_trigger"
        display_name = "Local File Trigger"
        description = "Poll a local path for created, modified and deleted files."
        icon = "file"
        credential_types = []
        parameters_schema = LocalFileTriggerParams
        native_poller_key = LocalFilePoller.key

    class SseTriggerNode(NativePollingTriggerNode):
        node_type = "sse_trigger"
        display_name = "SSE Trigger"
        description = "Consume an SSE stream with Last-Event-ID reconnect replay."
        icon = "sse"
        credential_types = []
        parameters_schema = SseTriggerParams
        native_poller_key = SsePoller.key

    return (
        GoogleDriveTriggerNode,
        GoogleSheetsTriggerNode,
        SalesforcePollTriggerNode,
        MicrosoftOneDriveTriggerNode,
        MicrosoftSharePointTriggerNode,
        LocalFileTriggerNode,
        SseTriggerNode,
    )


_EXTRA_NODE_CLASSES_CACHE: tuple[type, ...] | None = None


def extra_native_polling_node_classes() -> tuple[type, ...]:
    """Return the extra trigger node classes, importing the node runtime lazily.

    Importing :mod:`app.nodes.native_polling_triggers` at module import time
    can recurse through ``app.nodes.registry`` while the built-in node loader
    is still running.  The node classes are only needed by integration (and
    by tests that explicitly register them), so they are built on demand.
    """
    global _EXTRA_NODE_CLASSES_CACHE
    if _EXTRA_NODE_CLASSES_CACHE is None:
        _EXTRA_NODE_CLASSES_CACHE = _extra_node_classes()
    return _EXTRA_NODE_CLASSES_CACHE


def __getattr__(name: str) -> Any:
    if name == "EXTRA_NATIVE_POLLING_NODE_CLASSES":
        value = extra_native_polling_node_classes()
        globals()[name] = value
        return value
    raise AttributeError(name)


EXTRA_NATIVE_POLLING_NODE_TYPES: tuple[str, ...] = tuple(EXTRA_NATIVE_POLLERS)


def register_extra_native_pollers() -> tuple[str, ...]:
    """Add the extra pollers and nodes to the shared runtime registries.

    This function is deliberately explicit: importing this module must not
    change the first-wave registry (the existing tests and audit partition
    expect the original keys until integration opts in).  It is idempotent.
    """
    from app.triggers import native_pollers as base

    base._POLLERS.update(EXTRA_NATIVE_POLLERS)
    base.NATIVE_POLLER_NODE_TYPES.update(EXTRA_NATIVE_POLLER_NODE_TYPES)
    base._NODE_OPTION_FIELDS.update(EXTRA_NODE_OPTION_FIELDS)
    for key in EXTRA_NATIVE_POLLERS:
        base.UNSUPPORTED_NATIVE_POLLERS.pop(key, None)
    base.UNSUPPORTED_NATIVE_POLLERS.update(UNSUPPORTED_EXTRA_NATIVE_POLLERS)

    # Complete the built-in node loader before importing the native polling
    # node module; see _extra_node_classes for the circular-import rationale.
    import app.nodes.registry  # noqa: F401
    from app.nodes import native_polling_triggers as node_module
    from app.nodes.registry import register

    extra_classes = extra_native_polling_node_classes()
    existing = tuple(node_module.NATIVE_POLLING_NODE_CLASSES)
    for cls in extra_classes:
        if cls not in existing:
            existing = existing + (cls,)
        register(cls)
    node_module.NATIVE_POLLING_NODE_CLASSES = existing
    return tuple(EXTRA_NATIVE_POLLERS)


register_extra_pollers = register_extra_native_pollers


def unregister_extra_native_pollers() -> None:
    """Undo :func:`register_extra_native_pollers` (tests / opt-out)."""
    from app.triggers import native_pollers as base

    for key in EXTRA_NATIVE_POLLERS:
        base._POLLERS.pop(key, None)
        base.NATIVE_POLLER_NODE_TYPES.pop(key, None)
        base._NODE_OPTION_FIELDS.pop(key, None)
    for key in _TRACKED_UNSUPPORTED_KEYS:
        original = _ORIGINAL_UNSUPPORTED_REASONS.get(key)
        if original is not None:
            base.UNSUPPORTED_NATIVE_POLLERS[key] = original
    import app.nodes.registry  # noqa: F401
    from app.nodes import native_polling_triggers as node_module

    extra = set(extra_native_polling_node_classes())
    node_module.NATIVE_POLLING_NODE_CLASSES = tuple(
        cls for cls in node_module.NATIVE_POLLING_NODE_CLASSES if cls not in extra
    )
    from app.nodes.registry import NODE_REGISTRY

    for cls in extra:
        if NODE_REGISTRY.get(cls.node_type) is cls:
            NODE_REGISTRY.pop(cls.node_type, None)


__all__ = [
    "EXTRA_NATIVE_POLLER_NODE_TYPES",
    "EXTRA_NATIVE_POLLERS",
    "EXTRA_NATIVE_POLLING_NODE_CLASSES",  # noqa: F822 (lazy __getattr__)  # pyright: ignore[reportUnsupportedDunderAll]
    "EXTRA_NATIVE_POLLING_NODE_TYPES",
    "EXTRA_NODE_OPTION_FIELDS",
    "EXTRA_POLLERS",
    "GoogleDrivePoller",
    "GoogleDriveTriggerParams",
    "GoogleSheetsPoller",
    "GoogleSheetsTriggerParams",
    "LocalFilePoller",
    "LocalFileTriggerParams",
    "MicrosoftOneDrivePoller",
    "MicrosoftOneDriveTriggerParams",
    "MicrosoftSharePointPoller",
    "MicrosoftSharePointTriggerParams",
    "SUPPORTED_NATIVE_POLLERS",
    "SsePoller",
    "SseTriggerParams",
    "UNSUPPORTED_EXTRA_NATIVE_POLLERS",
    "UNSUPPORTED_EXTRA_POLLERS",
    "UNSUPPORTED_NATIVE_POLLERS",
    "UNSUPPORTED_NATIVE_POLLERS_EXTRA",
    "register_extra_native_pollers",
    "register_extra_pollers",
    "unregister_extra_native_pollers",
]
