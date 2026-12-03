"""Native Microsoft Teams polling trigger (Phase 49, W32).

Graph Teams message delta is **not** a single cursor per team or per user:

* ``GET /teams/{team-id}/channels/{channel-id}/messages/delta`` has its own
  ``@odata.deltaLink`` for every channel.
* Delegated chat polling uses ``GET /chats/{chat-id}/messages/delta`` and has
  its own ``@odata.deltaLink`` for every chat.
* App-only chat polling has no per-chat delta endpoint.  Graph only exposes
  ``GET /users/{mailbox}/chats/getAllMessages/delta``, which returns messages
  for every chat in the mailbox.  This poller keeps one independent cursor per
  configured chat and filters the mailbox stream client-side by ``chatId``.

The cursor is therefore a map, never a single uniform token::

    {
      "version": 1,
      "targets": {
        "channel:team-1:channel-1": {
          "kind": "channel",
          "team_id": "team-1",
          "channel_id": "channel-1",
          "delta_link": "https://graph.microsoft.com/v1.0/...$deltatoken=..."
        },
        "chat:19%3Aabc%40thread.v2": {
          "kind": "chat",
          "chat_id": "19:abc@thread.v2",
          "delta_link": "https://graph.microsoft.com/v1.0/...$deltatoken=..."
        }
      }
    }

Each target advances independently and paginates through ``@odata.nextLink``
until its own ``@odata.deltaLink``.  A ``410 Gone`` resets only the affected
target: its expired link is dropped and marked for a fresh silent baseline on
the next poll, while the other targets keep and advance their cursors.
Initial registration also uses a silent baseline, so pre-registration history
is never replayed as fake "new" events.

There is deliberately no ``endpoint_url`` option: URLs are constructed from
the Graph API base plus typed team/channel/chat identifiers, and every stored
next/delta link is checked to point at ``graph.microsoft.com`` before use.

This module registers nothing at import time.  Call
:func:`register_teams_native_pollers` from the integration layer; the explicit
registration keeps the Phase 46 "extra" registry and its audit expectations
untouched until integration opts in.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Mapping
from urllib.parse import quote

import httpx
from pydantic import AliasChoices, BaseModel, Field, model_validator

from app.connectors import ConnectorErrorCode
from app.triggers.native_pollers import (
    DEFAULT_TIMEOUT,
    GRAPH_API_BASE,
    NativePoller,
    PollingError,
    PollRequest,
    PollResult,
    _assert_graph_url,
    _graph_access_token,
    _key,
    _use_client,
    _validate_tenant,
    raise_for_status,
)

TEAMS_POLLER_KEY = "microsoft_teams_trigger"
TEAMS_PROVIDER = "microsoft_teams"

CURSOR_VERSION = 1
MAX_TARGETS = 50
MAX_RESULTS = 50
DEFAULT_MAX_PAGES = 5
DEFAULT_BOOTSTRAP_PAGES = 10
MAX_BOOTSTRAP_PAGES = 50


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
    except (TypeError, ValueError, OverflowError):
        value = default
    return min(max(value, low), high)


def _cfg_float(
    options: Mapping[str, Any], name: str, default: float, low: float, high: float
) -> float:
    try:
        value = float(options.get(name, default))
    except (TypeError, ValueError):
        value = default
    if not math.isfinite(value):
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
    if any(ord(char) < 32 for char in token):
        raise PollingError(
            ConnectorErrorCode.AUTH_FAILED,
            f"{label} access token is malformed; resolve credentials again.",
            retryable=False,
            provider=provider,
        )
    return token


def _is_app_only(credentials: Mapping[str, Any]) -> bool:
    return not str(credentials.get("refresh_token") or "").strip()


def _entry_has_link(entry: Mapping[str, Any]) -> bool:
    return bool(
        str(entry.get("delta_link") or "").strip()
        or str(entry.get("next_link") or "").strip()
    )


def _graph_url(url: str, provider: str) -> str:
    """Validate a Graph URL and reject header/path control characters."""
    if any(ord(char) < 32 for char in url):
        raise PollingError(
            ConnectorErrorCode.BAD_REQUEST,
            "Microsoft Teams Graph link contains invalid characters.",
            retryable=False,
            provider=provider,
        )
    return _assert_graph_url(url)


def _clean_identifier(value: Any, label: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{label} is required.")
    if len(text) > 512:
        raise ValueError(f"{label} is longer than 512 characters.")
    if any(ord(char) < 32 or char.isspace() for char in text):
        raise ValueError(f"{label} contains whitespace or control characters.")
    if "/" in text or "\\" in text:
        raise ValueError(f"{label} contains a path separator.")
    if text in (".", ".."):
        raise ValueError(f"{label} is not a valid resource id.")
    return text


@dataclass(frozen=True)
class TeamsTarget:
    """One independently-tracked channel or chat delta scope."""

    kind: str
    team_id: str = ""
    channel_id: str = ""
    chat_id: str = ""

    @property
    def key(self) -> str:
        if self.kind == "channel":
            return (
                f"channel:{quote(self.team_id, safe='')}:"
                f"{quote(self.channel_id, safe='')}"
            )
        return f"chat:{quote(self.chat_id, safe='')}"

    def as_dict(self) -> dict[str, str]:
        if self.kind == "channel":
            return {
                "kind": "channel",
                "team_id": self.team_id,
                "channel_id": self.channel_id,
            }
        return {"kind": "chat", "chat_id": self.chat_id}

    @classmethod
    def from_value(cls, value: Any) -> "TeamsTarget":
        if isinstance(value, cls):
            return value
        if isinstance(value, BaseModel):
            value = value.model_dump()
        if isinstance(value, str):
            return cls(kind="chat", chat_id=_clean_identifier(value, "chat_id"))
        if not isinstance(value, Mapping):
            raise ValueError(
                "Each target must be a chat id string or an object with "
                "team_id and channel_id, or chat_id."
            )

        kind = str(value.get("kind") or value.get("type") or "").strip().lower()
        team_id = str(value.get("team_id") or value.get("teamId") or "").strip()
        channel_id = str(
            value.get("channel_id") or value.get("channelId") or ""
        ).strip()
        chat_id = str(value.get("chat_id") or value.get("chatId") or "").strip()
        if kind not in ("", "channel", "chat"):
            raise ValueError("target kind must be 'channel' or 'chat'.")
        if kind in ("", "channel") and team_id and not channel_id:
            # Accept a Graph channel object shape ({"teamId": ..., "id": ...}).
            channel_id = str(value.get("id") or "").strip()

        if kind == "chat" or (not kind and chat_id and not team_id and not channel_id):
            raw_chat = chat_id or str(value.get("id") or "").strip()
            cleaned_chat = _clean_identifier(raw_chat, "chat_id")
            if team_id or channel_id:
                raise ValueError("A chat target must not set team_id/channel_id.")
            return cls(kind="chat", chat_id=cleaned_chat)

        if kind == "channel" or (not kind and (team_id or channel_id)):
            if chat_id:
                raise ValueError("A channel target must not set chat_id.")
            return cls(
                kind="channel",
                team_id=_clean_identifier(team_id, "team_id"),
                channel_id=_clean_identifier(channel_id, "channel_id"),
            )

        if not kind and not team_id and not channel_id and not chat_id:
            # A Graph chat object (or a compact ``{"id": ...}`` target).
            raw_id = str(value.get("id") or "").strip()
            if raw_id:
                return cls(
                    kind="chat",
                    chat_id=_clean_identifier(raw_id, "chat_id"),
                )

        raise ValueError(
            "Each target needs a chat id, or both team_id and channel_id."
        )


class MicrosoftTeamsPoller(NativePoller):
    """Per-target Graph Teams message delta poller.

    Options
    -------
    ``targets``
        Required array of channel objects ``{"team_id": ..., "channel_id":
        ...}`` or chat ids (strings or ``{"chat_id": ...}``).
    ``mailbox``
        User principal name or user id.  Required for app-only credentials
        because Graph's app-only chat delta is mailbox-scoped.  Optional for
        delegated credentials (defaults to ``me``).
    ``max_results``, ``max_pages``, ``bootstrap_pages``, ``timeout_seconds``
        Poll sizing and request timeout.
    """

    key = TEAMS_POLLER_KEY
    provider = TEAMS_PROVIDER
    credential_type = "microsoft_graph"
    supports_oauth = True
    reset_status_codes = (410,)

    # -- configuration --------------------------------------------------

    def _timeout(self) -> float:
        return _cfg_float(
            self.options,
            "timeout_seconds",
            float(DEFAULT_TIMEOUT),
            1.0,
            120.0,
        )

    def _targets(self) -> list[TeamsTarget]:
        raw: Any = self.options.get("targets")
        if raw is None:
            raw = []
        if isinstance(raw, BaseModel):
            raw = raw.model_dump()
        if isinstance(raw, str):
            text = raw.strip().lstrip("\ufeff")
            if not text:
                raw = []
            elif text[0] in "[{":
                try:
                    raw = json.loads(text)
                except json.JSONDecodeError as exc:
                    raise PollingError(
                        ConnectorErrorCode.NOT_CONFIGURED,
                        "Microsoft Teams 'targets' must be a JSON array of "
                        "channel objects or chat ids.",
                        retryable=False,
                        provider=self.provider,
                    ) from exc
            else:
                raw = [text]
        if isinstance(raw, str):
            # json.loads may have returned a JSON string (a single chat id).
            text = raw.strip().lstrip("\ufeff")
            raw = [text] if text else []
        if isinstance(raw, Mapping):
            raw = [raw]
        if not isinstance(raw, (list, tuple)):
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Microsoft Teams 'targets' must be an array of channel objects "
                "({team_id, channel_id}) or chat ids.",
                retryable=False,
                provider=self.provider,
            )

        if not raw:
            chat_id = str(self.options.get("chat_id") or "").strip()
            team_id = str(self.options.get("team_id") or "").strip()
            channel_id = str(self.options.get("channel_id") or "").strip()
            if chat_id:
                raw = [{"chat_id": chat_id}]
            elif team_id or channel_id:
                raw = [{"team_id": team_id, "channel_id": channel_id}]
            else:
                raise PollingError(
                    ConnectorErrorCode.NOT_CONFIGURED,
                    "Microsoft Teams trigger requires a non-empty 'targets' "
                    "array of channel objects ({team_id, channel_id}) or chat "
                    "ids.",
                    retryable=False,
                    provider=self.provider,
                )

        if len(raw) > MAX_TARGETS:
            raise PollingError(
                ConnectorErrorCode.BAD_REQUEST,
                f"Microsoft Teams trigger has {len(raw)} targets, above the "
                f"supported maximum of {MAX_TARGETS}.",
                retryable=False,
                provider=self.provider,
            )

        targets: list[TeamsTarget] = []
        seen: set[str] = set()
        for index, value in enumerate(raw):
            try:
                target = TeamsTarget.from_value(value)
            except (TypeError, ValueError) as exc:
                raise PollingError(
                    ConnectorErrorCode.NOT_CONFIGURED,
                    f"Microsoft Teams target #{index + 1} is invalid: {exc}",
                    retryable=False,
                    provider=self.provider,
                ) from exc
            if target.key in seen:
                continue
            seen.add(target.key)
            targets.append(target)

        if not targets:
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Microsoft Teams trigger requires at least one valid target.",
                retryable=False,
                provider=self.provider,
            )
        return targets

    def _mailbox(self, credentials: Mapping[str, Any], *, app_only: bool) -> str:
        mailbox = str(
            self.options.get("mailbox") or credentials.get("mailbox") or ""
        ).strip()
        if not mailbox:
            if app_only:
                raise PollingError(
                    ConnectorErrorCode.NOT_CONFIGURED,
                    "App-only Microsoft Teams polling needs a 'mailbox' option "
                    "(user principal name or user id) because Graph's app-only "
                    "chat delta is scoped to /users/{mailbox}/chats.",
                    retryable=False,
                    provider=self.provider,
                )
            return "me"
        if len(mailbox) > 320 or any(char.isspace() for char in mailbox):
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Microsoft Teams 'mailbox' must be a user principal name or "
                "user id without whitespace.",
                retryable=False,
                provider=self.provider,
            )
        # Guest UPNs legitimately contain '#' (for example
        # user_domain.com#EXT#@tenant.onmicrosoft.com); quote() encodes it.
        # Slashes and backslashes are still rejected because they can change
        # the Graph path even after percent-encoding on some proxies.
        if (
            mailbox in (".", "..")
            or "/" in mailbox
            or "\\" in mailbox
            or any(ord(char) < 32 for char in mailbox)
        ):
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Microsoft Teams 'mailbox' contains characters that cannot be "
                "used in a Graph user path.",
                retryable=False,
                provider=self.provider,
            )
        if app_only and mailbox.lower() == "me":
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                "App-only Microsoft Teams polling needs an explicit user "
                "principal name or user id in 'mailbox'; Graph /me is "
                "delegated-only.",
                retryable=False,
                provider=self.provider,
            )
        return mailbox

    def _missing_credentials_message(self) -> str:
        return (
            "Microsoft Teams needs a microsoft_graph credential with tenant_id, "
            "client_id and client_secret (app-only or delegated refresh), or a "
            "delegated refresh_token, plus a 'mailbox' option for app-only "
            "polling. Reconnect the account in Credentials."
        )

    async def resolve_credentials(
        self, credentials: Mapping[str, Any], *, force_refresh: bool = False
    ) -> dict[str, Any]:
        creds = dict(credentials or {})
        delegated = bool(str(creds.get("refresh_token") or "").strip())
        tenant_id = str(creds.get("tenant_id") or "").strip()
        client_id = str(creds.get("client_id") or "").strip()
        client_secret = str(creds.get("client_secret") or "").strip()
        mailbox = str(
            self.options.get("mailbox") or creds.get("mailbox") or ""
        ).strip()

        # Enforce Graph app material even when a fresh access token is already
        # attached: the next refresh must still be possible.
        missing_app = not tenant_id or not client_id or not client_secret
        missing_mailbox = not delegated and not mailbox
        if missing_app or missing_mailbox:
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                self._missing_credentials_message(),
                retryable=False,
                provider=self.provider,
            )

        # Validate fixed-path inputs before any network call so bad options are
        # configuration errors rather than Graph 400s.  The tenant check also
        # runs when a fresh access token would let _graph_access_token return
        # early without validating the refresh configuration.
        _validate_tenant(tenant_id)
        self._mailbox(creds, app_only=not delegated)

        try:
            resolved = await _graph_access_token(
                creds,
                http_client=self.http_client,
                force_refresh=force_refresh,
            )
        except PollingError as exc:
            if exc.code == ConnectorErrorCode.NOT_CONFIGURED.value:
                raise PollingError(
                    ConnectorErrorCode.NOT_CONFIGURED,
                    self._missing_credentials_message(),
                    retryable=False,
                    provider=self.provider,
                ) from exc
            raise

        token = str(resolved.get("access_token") or "").strip()
        if not token:
            raise PollingError(
                ConnectorErrorCode.AUTH_FAILED,
                "Microsoft Teams credential did not produce an access token.",
                retryable=False,
                provider=self.provider,
            )
        return resolved

    # -- request construction -------------------------------------------

    def _start_url(
        self,
        target: TeamsTarget,
        *,
        mailbox: str,
        app_only: bool,
    ) -> str:
        if target.kind == "channel":
            return (
                f"{GRAPH_API_BASE}/teams/{quote(target.team_id, safe='')}"
                f"/channels/{quote(target.channel_id, safe='')}/messages/delta"
            )
        if app_only:
            # Graph has no app-only per-chat delta endpoint.  Every configured
            # chat keeps its own cursor over this mailbox-wide stream and is
            # filtered by chatId below.
            return (
                f"{GRAPH_API_BASE}/users/{quote(mailbox, safe='')}"
                "/chats/getAllMessages/delta"
            )
        return (
            f"{GRAPH_API_BASE}/chats/{quote(target.chat_id, safe='')}"
            "/messages/delta"
        )

    def _request_for(
        self,
        target: TeamsTarget,
        entry: Mapping[str, Any],
        *,
        mailbox: str,
        app_only: bool,
    ) -> tuple[str, dict[str, Any]]:
        # A continuation page wins over the round's original delta link.  The
        # delta link stays in the cursor for observability and as a fallback,
        # but re-requesting it would replay the already-consumed first page.
        next_link = str(entry.get("next_link") or "").strip()
        if next_link:
            return _graph_url(next_link, self.provider), {}
        delta_link = str(entry.get("delta_link") or "").strip()
        if delta_link:
            return _graph_url(delta_link, self.provider), {}
        top = _cfg_int(self.options, "max_results", MAX_RESULTS, 1, MAX_RESULTS)
        url = self._start_url(target, mailbox=mailbox, app_only=app_only)
        return _graph_url(url, self.provider), {"$top": top}

    def build_request(
        self, credentials: Mapping[str, Any], cursor: Mapping[str, Any] | None
    ) -> PollRequest:
        creds = dict(credentials or {})
        token = _require_access_token(creds, self.provider, "Microsoft Teams")
        app_only = _is_app_only(creds)
        mailbox = self._mailbox(creds, app_only=app_only)
        targets = self._targets()
        cursor = dict(cursor or {})
        target = targets[0]
        entry: dict[str, Any] = dict(cursor)
        if isinstance(cursor.get("targets"), dict):
            target_map = cursor["targets"]
            wanted = str(cursor.get("_teams_target_key") or "").strip()
            if not wanted and len(target_map) == 1:
                wanted = next(iter(target_map))
            entry = {}
            for candidate in targets:
                if wanted and candidate.key != wanted:
                    continue
                target = candidate
                entry = dict(target_map.get(candidate.key) or {})
                break
        url, params = self._request_for(
            target, entry, mailbox=mailbox, app_only=app_only
        )
        return PollRequest(
            method="GET",
            url=url,
            headers=_auth_headers(token),
            params=params,
            timeout=self._timeout(),
        )

    # -- HTTP -----------------------------------------------------------

    async def _get_json(
        self,
        credentials: Mapping[str, Any],
        url: str,
        params: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        token = _require_access_token(credentials, self.provider, "Microsoft Teams")
        target_url = _graph_url(url, self.provider)
        try:
            async with _use_client(self.http_client) as client:
                response = await client.request(
                    "GET",
                    target_url,
                    headers=_auth_headers(token),
                    params=dict(params or {}),
                    timeout=self._timeout(),
                )
        except PollingError:
            raise
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise PollingError(
                ConnectorErrorCode.TIMEOUT,
                "Microsoft Teams request timed out.",
                retryable=True,
                provider=self.provider,
            ) from exc
        except Exception as exc:
            raise PollingError(
                ConnectorErrorCode.UNAVAILABLE,
                "Microsoft Teams endpoint is unreachable.",
                retryable=True,
                provider=self.provider,
            ) from exc

        raise_for_status(response, self.provider, reset_on=(410,))
        try:
            payload = response.json()
        except Exception as exc:
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Microsoft Teams returned a non-JSON response.",
                retryable=False,
                provider=self.provider,
            ) from exc
        if not isinstance(payload, dict):
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Microsoft Teams returned a non-object payload.",
                retryable=False,
                provider=self.provider,
            )
        return payload

    # -- cursor entries -------------------------------------------------

    def _empty_entry(
        self,
        target: TeamsTarget,
        *,
        mailbox: str,
        app_only: bool,
    ) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "kind": target.kind,
            "auth_mode": "app_only" if app_only else "delegated",
            "bootstrap": True,
        }
        if target.kind == "channel":
            entry["team_id"] = target.team_id
            entry["channel_id"] = target.channel_id
        else:
            entry["chat_id"] = target.chat_id
            if app_only:
                entry["mailbox"] = mailbox
                entry["stream"] = "mailbox_chats"
        return entry

    def _entry_matches(
        self,
        target: TeamsTarget,
        entry: Mapping[str, Any],
        *,
        mailbox: str,
        app_only: bool,
    ) -> bool:
        identity_fields = (
            "kind",
            "team_id",
            "channel_id",
            "chat_id",
            "stream",
            "mailbox",
            "auth_mode",
        )
        if not any(entry.get(field) for field in identity_fields):
            # Legacy/minimal cursor entry keyed by the target key.  It can be
            # used as-is; a real entry from this poller always carries ids.
            return True
        entry_kind = str(entry.get("kind") or "").strip().lower()
        if not entry_kind:
            # Legacy entry without an explicit kind: infer it only from the
            # fields that also belong to the configured target.
            if (
                target.kind == "channel"
                and entry.get("team_id")
                and entry.get("channel_id")
            ):
                entry_kind = "channel"
            elif target.kind == "chat" and entry.get("chat_id"):
                entry_kind = "chat"
        if entry_kind != target.kind:
            return False
        stored_mode = str(entry.get("auth_mode") or "").strip().lower()
        expected_mode = "app_only" if app_only else "delegated"
        if stored_mode and stored_mode != expected_mode:
            # Delta tokens are principal-specific; a credential-mode change
            # must take a fresh baseline rather than risk cross-identity use.
            return False
        if target.kind == "channel":
            if str(entry.get("stream") or "").strip().lower() == "mailbox_chats":
                return False
            return (
                str(entry.get("team_id") or "").strip() == target.team_id
                and str(entry.get("channel_id") or "").strip()
                == target.channel_id
            )
        if str(entry.get("chat_id") or "").strip() != target.chat_id:
            return False
        stream = str(entry.get("stream") or "").strip().lower()
        stored_mailbox = str(entry.get("mailbox") or "").strip()
        if not stream and not stored_mailbox:
            # Legacy/minimal chat entry without stream metadata; accept it in
            # either mode.  Entries written by this poller always set both.
            return True
        if app_only:
            same_mailbox = stored_mailbox.casefold() == mailbox.casefold()
            if not stream:
                return same_mailbox
            return same_mailbox and stream == "mailbox_chats"
        # A mailbox-wide app-only stream must not be reused by a delegated
        # per-chat request (or vice versa).
        return stream != "mailbox_chats"

    def _stored_entry(
        self,
        target: TeamsTarget,
        stored_targets: Mapping[str, Any],
        *,
        mailbox: str,
        app_only: bool,
    ) -> dict[str, Any] | None:
        entry = stored_targets.get(target.key)
        if isinstance(entry, dict) and self._entry_matches(
            target, entry, mailbox=mailbox, app_only=app_only
        ):
            return entry
        # Tolerate a cursor written with a different (for example legacy or
        # unencoded) key by matching the entry's typed identity instead.  A
        # minimal entry (only delta_link/next_link) has no identity to match
        # and is only accepted under its exact target key above.
        identity_fields = ("kind", "team_id", "channel_id", "chat_id")
        for candidate in stored_targets.values():
            if not isinstance(candidate, dict):
                continue
            if not any(candidate.get(field) for field in identity_fields):
                continue
            if self._entry_matches(
                target, candidate, mailbox=mailbox, app_only=app_only
            ):
                return candidate
        return None

    def _cursor(self, entries: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
        return {
            "version": CURSOR_VERSION,
            "targets": {key: dict(entry) for key, entry in entries.items()},
            "updated_at": _now_iso(),
        }

    # -- page parsing ---------------------------------------------------

    def _annotate(
        self, item: Mapping[str, Any], target: TeamsTarget | None
    ) -> dict[str, Any]:
        annotated = dict(item)
        if target is None:
            return annotated
        annotated["target_key"] = target.key
        annotated["teams_target"] = target.as_dict()
        if target.kind == "channel":
            annotated["team_id"] = target.team_id
            annotated["channel_id"] = target.channel_id
            annotated.pop("chat_id", None)
        else:
            annotated["chat_id"] = target.chat_id
            annotated.pop("team_id", None)
            annotated.pop("channel_id", None)
        return annotated

    def _apply_page(
        self,
        payload: Any,
        *,
        entry: Mapping[str, Any],
        target: TeamsTarget | None,
        emit: bool,
        app_only: bool,
        seen: set[str] | None = None,
        require_link: bool = True,
    ) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, int]]:
        if not isinstance(payload, dict):
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Microsoft Teams returned a non-object payload.",
                retryable=False,
                provider=self.provider,
            )
        raw_items = payload.get("value")
        if raw_items is None:
            raw_items = []
        if not isinstance(raw_items, list):
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Microsoft Teams returned an invalid 'value' field.",
                retryable=False,
                provider=self.provider,
            )

        delta_link = str(payload.get("@odata.deltaLink") or "").strip()
        next_link = str(payload.get("@odata.nextLink") or "").strip()
        updated = dict(entry)
        if delta_link:
            updated["delta_link"] = _graph_url(delta_link, self.provider)
            updated.pop("next_link", None)
            updated.pop("bootstrap", None)
            updated["synced_at"] = _now_iso()
        elif next_link:
            updated["next_link"] = _graph_url(next_link, self.provider)
            # Keep the round's delta link for observability.  _request_for
            # prioritizes next_link, so the consumed first page is not
            # replayed while pagination is in flight.
        elif require_link:
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Microsoft Teams delta response did not include "
                "@odata.deltaLink or @odata.nextLink.",
                retryable=False,
                provider=self.provider,
            )
        else:
            # Direct parse_response callers may hand over a bare page.  Do
            # not loop on a consumed continuation, but keep the round's delta
            # link if the cursor already had one.
            updated.pop("next_link", None)

        items: list[dict[str, Any]] = []
        filtered = 0
        duplicates = 0
        if seen is None:
            seen = set()
        if emit:
            for raw_item in raw_items:
                if not isinstance(raw_item, dict):
                    continue
                if target is not None and app_only and target.kind == "chat":
                    item_chat = str(
                        raw_item.get("chatId") or raw_item.get("chat_id") or ""
                    ).strip()
                    if item_chat != target.chat_id:
                        filtered += 1
                        continue
                raw_id = raw_item.get("id")
                message_id = str(raw_id).strip() if raw_id is not None else ""
                if message_id:
                    if message_id in seen:
                        duplicates += 1
                        continue
                    seen.add(message_id)
                items.append(self._annotate(raw_item, target))

        return (
            items,
            updated,
            {
                "raw_count": len(raw_items),
                "filtered_chat_count": filtered,
                "duplicate_count": duplicates,
                "done": bool(delta_link),
                "paged": bool(next_link),
            },
        )

    # -- target polling -------------------------------------------------

    def _resync_failed(
        self, exc: PollingError, target: TeamsTarget
    ) -> PollingError:
        return PollingError(
            ConnectorErrorCode.PROVIDER_ERROR,
            f"Microsoft Teams target '{target.key}' could not be "
            "resynchronized after a 410 Gone response.",
            retryable=True,
            status_code=410,
            reset_cursor=False,
            provider=self.provider,
        )

    async def _poll_target(
        self,
        credentials: Mapping[str, Any],
        target: TeamsTarget,
        entry: Mapping[str, Any],
        *,
        mailbox: str,
        app_only: bool,
    ) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
        """Poll one target until its delta link or the per-poll page cap.

        ``410 Gone`` resets only this target's cursor entry.  The next poll
        takes a silent baseline for that target; replayed history is never
        emitted as new events and the other targets' cursors are untouched.
        """
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        current = dict(entry)
        if not _entry_has_link(current):
            # No cursor link means there is no established delta position.
            # Always establish a silent baseline instead of replaying history.
            current["bootstrap"] = True
        pages = 0
        raw_count = 0
        filtered = 0
        duplicates = 0
        resynced = False
        try:
            reset_count = int(current.get("reset_count") or 0)
        except (TypeError, ValueError, OverflowError):
            reset_count = 0
        reset_count = min(max(reset_count, 0), 1_000_000)

        while True:
            if current.get("bootstrap"):
                page_limit = _cfg_int(
                    self.options,
                    "bootstrap_pages",
                    DEFAULT_BOOTSTRAP_PAGES,
                    1,
                    MAX_BOOTSTRAP_PAGES,
                )
            else:
                page_limit = _cfg_int(
                    self.options, "max_pages", DEFAULT_MAX_PAGES, 1, 25
                )
            if pages >= page_limit:
                break

            url, params = self._request_for(
                target, current, mailbox=mailbox, app_only=app_only
            )
            try:
                payload = await self._get_json(credentials, url, params)
            except PollingError as exc:
                if exc.status_code == 410:
                    if _entry_has_link(current):
                        # Only the affected target is reset.  Its next poll
                        # bootstraps silently; do not wipe the shared cursor.
                        resynced = True
                        current = self._empty_entry(
                            target, mailbox=mailbox, app_only=app_only
                        )
                        current["reset_count"] = reset_count + 1
                        current["resynced_at"] = _now_iso()
                        break
                    raise self._resync_failed(exc, target) from exc
                raise

            emit = not bool(current.get("bootstrap"))
            page_items, current, stats = self._apply_page(
                payload,
                entry=current,
                target=target,
                emit=emit,
                app_only=app_only,
                seen=seen,
            )
            items.extend(page_items)
            raw_count += stats["raw_count"]
            filtered += stats["filtered_chat_count"]
            duplicates += stats["duplicate_count"]
            pages += 1

            if stats.get("done"):
                break
            if stats.get("paged"):
                continue

        return (
            items,
            current,
            {
                "pages": pages,
                "raw_count": raw_count,
                "filtered_chat_count": filtered,
                "duplicate_count": duplicates,
                "resynced": resynced,
            },
        )

    # -- contract -------------------------------------------------------

    async def initial_cursor(
        self, credentials: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Establish a silent baseline delta link for every configured target."""
        creds = await self.resolve_credentials(credentials)
        targets = self._targets()
        app_only = _is_app_only(creds)
        mailbox = self._mailbox(creds, app_only=app_only)
        entries: dict[str, dict[str, Any]] = {}
        for target in targets:
            entry = self._empty_entry(
                target, mailbox=mailbox, app_only=app_only
            )
            _, entry, _ = await self._poll_target(
                creds,
                target,
                entry,
                mailbox=mailbox,
                app_only=app_only,
            )
            entries[target.key] = entry
        return self._cursor(entries)

    async def _fetch_once(
        self, credentials: Mapping[str, Any], cursor: dict[str, Any]
    ) -> PollResult:
        targets = self._targets()
        app_only = _is_app_only(credentials)
        mailbox = self._mailbox(credentials, app_only=app_only)
        stored = cursor.get("targets")
        stored_targets = stored if isinstance(stored, dict) else {}

        entries: dict[str, dict[str, Any]] = {}
        for target in targets:
            entry = self._stored_entry(
                target,
                stored_targets,
                mailbox=mailbox,
                app_only=app_only,
            )
            identity = self._empty_entry(
                target, mailbox=mailbox, app_only=app_only
            )
            if entry is None:
                entry = identity
            else:
                entry = dict(entry)
                # Upgrade a legacy/minimal entry with the identity fields the
                # current cursor format expects, without overwriting state.
                for field in (
                    "kind",
                    "auth_mode",
                    "team_id",
                    "channel_id",
                    "chat_id",
                    "mailbox",
                    "stream",
                ):
                    if not entry.get(field) and identity.get(field):
                        entry[field] = identity[field]
            entries[target.key] = entry

        items: list[dict[str, Any]] = []
        total = {
            "pages": 0,
            "raw_count": 0,
            "filtered_chat_count": 0,
            "duplicate_count": 0,
        }
        resynced_targets: list[str] = []
        baseline_targets: list[str] = []

        for target in targets:
            entry = entries[target.key]
            if entry.get("bootstrap") or not _entry_has_link(entry):
                baseline_targets.append(target.key)
            target_items, entry, stats = await self._poll_target(
                credentials,
                target,
                entry,
                mailbox=mailbox,
                app_only=app_only,
            )
            entries[target.key] = entry
            items.extend(target_items)
            for name in total:
                total[name] += int(stats.get(name) or 0)
            if stats.get("resynced"):
                resynced_targets.append(target.key)

        return PollResult(
            items=items,
            next_cursor=self._cursor(entries),
            metadata={
                "mode": "teams_delta",
                "target_count": len(targets),
                "item_count": len(items),
                "raw_count": total["raw_count"],
                "pages": total["pages"],
                "filtered_chat_count": total["filtered_chat_count"],
                "duplicate_count": total["duplicate_count"],
                "resynced": bool(resynced_targets),
                "resynced_targets": resynced_targets,
                "baseline": bool(baseline_targets),
                "baseline_targets": baseline_targets,
            },
        )

    def parse_response(
        self,
        payload: Any,
        cursor: Mapping[str, Any] | None = None,
    ) -> PollResult:
        """Parse one Teams delta page.

        A full cursor map may be supplied with ``_teams_target_key`` and
        ``_teams_target``; otherwise the cursor is treated as a single target
        entry, matching the other native pollers' single-response contract.
        """
        cursor = dict(cursor or {})
        target: TeamsTarget | None = None
        raw_target = cursor.get("_teams_target")
        if isinstance(raw_target, Mapping):
            try:
                target = TeamsTarget.from_value(raw_target)
            except ValueError:
                target = None
        app_only = bool(cursor.get("_teams_app_only"))

        entry = dict(cursor)
        if isinstance(cursor.get("targets"), dict):
            target_map = cursor["targets"]
            key = str(cursor.get("_teams_target_key") or "").strip()
            if not key and len(target_map) == 1:
                key = next(iter(target_map))
            entry = dict(target_map.get(key) or {}) if key else {}
        entry = {
            key: value
            for key, value in entry.items()
            if not str(key).startswith("_teams_")
        }
        if target is None and str(entry.get("kind") or "") in ("channel", "chat"):
            try:
                target = TeamsTarget.from_value(entry)
            except ValueError:
                target = None
        if str(entry.get("stream") or "").strip().lower() == "mailbox_chats":
            app_only = True
        emit = not bool(entry.get("bootstrap"))
        items, updated, stats = self._apply_page(
            payload,
            entry=entry,
            target=target,
            emit=emit,
            app_only=app_only,
            require_link=False,
        )
        return PollResult(
            items=items,
            next_cursor=updated,
            metadata={
                "mode": "delta",
                "item_count": len(items),
                "raw_count": stats["raw_count"],
                "filtered_chat_count": stats["filtered_chat_count"],
                "duplicate_count": stats["duplicate_count"],
                "bootstrap": not emit,
                "baseline": not emit,
            },
        )

    def dedupe_key(self, item: Mapping[str, Any]) -> str:
        target_key = str(item.get("target_key") or "").strip()
        if not target_key:
            teams_target = item.get("teams_target")
            if isinstance(teams_target, Mapping):
                try:
                    target_key = TeamsTarget.from_value(teams_target).key
                except ValueError:
                    target_key = ""
        if not target_key:
            chat_id = str(item.get("chat_id") or item.get("chatId") or "").strip()
            team_id = str(item.get("team_id") or "").strip()
            channel_id = str(item.get("channel_id") or "").strip()
            identity = item.get("channelIdentity")
            if isinstance(identity, Mapping):
                team_id = team_id or str(
                    identity.get("teamId") or identity.get("team_id") or ""
                ).strip()
                channel_id = channel_id or str(
                    identity.get("channelId") or identity.get("channel_id") or ""
                ).strip()
            if chat_id:
                target_key = TeamsTarget(kind="chat", chat_id=chat_id).key
            elif team_id and channel_id:
                target_key = TeamsTarget(
                    kind="channel", team_id=team_id, channel_id=channel_id
                ).key

        raw_id = item.get("id")
        if raw_id is None or str(raw_id).strip() == "":
            raw_id = item.get("message_id")
        message_id = str(raw_id).strip() if raw_id is not None else ""
        if message_id:
            if target_key:
                return f"teams:message:{target_key}:{message_id}"
            return f"teams:message:{message_id}"
        return _key(
            "teams:message",
            {
                "target": target_key,
                "chat_id": item.get("chatId") or item.get("chat_id"),
                "created": item.get("createdDateTime"),
                "etag": item.get("etag"),
                "subject": item.get("subject"),
            },
        )


# ----------------------------------------------------------------------
# Node schema and explicit integration
# ----------------------------------------------------------------------


class MicrosoftTeamsTargetParams(BaseModel):
    """One channel or chat target in the node parameter schema."""

    type: str = Field(
        default="",
        max_length=16,
        validation_alias=AliasChoices("type", "kind"),
    )
    team_id: str = Field(
        default="",
        max_length=255,
        validation_alias=AliasChoices("team_id", "teamId"),
    )
    channel_id: str = Field(
        default="",
        max_length=512,
        validation_alias=AliasChoices("channel_id", "channelId"),
    )
    chat_id: str = Field(
        default="",
        max_length=512,
        validation_alias=AliasChoices("chat_id", "chatId"),
    )

    @model_validator(mode="after")
    def _require_identity(self):
        kind = self.type.strip().lower()
        if kind not in ("", "channel", "chat"):
            raise ValueError("type must be 'channel' or 'chat'.")
        if kind == "chat" or (
            not kind and self.chat_id and not self.team_id and not self.channel_id
        ):
            if not self.chat_id:
                raise ValueError("A chat target needs chat_id.")
            if self.team_id or self.channel_id:
                raise ValueError("A chat target must not set team_id/channel_id.")
            return self
        if self.chat_id:
            raise ValueError("A channel target must not set chat_id.")
        if not self.team_id or not self.channel_id:
            raise ValueError("A channel target needs both team_id and channel_id.")
        return self


class MicrosoftTeamsTriggerParams(BaseModel):
    interval_seconds: int = Field(default=60, ge=30, le=86400)
    targets: list[
        MicrosoftTeamsTargetParams
        | Annotated[str, Field(min_length=1, max_length=512)]
    ] = Field(
        min_length=1,
        max_length=MAX_TARGETS,
        description=(
            "Channel objects with team_id and channel_id, or Teams chat ids."
        ),
    )
    mailbox: str = Field(
        default="",
        max_length=320,
        description=(
            "User principal name or user id for app-only app credentials; "
            "Graph's app-only chat delta is mailbox-scoped."
        ),
    )
    max_results: int = Field(default=MAX_RESULTS, ge=1, le=MAX_RESULTS)
    max_pages: int = Field(default=DEFAULT_MAX_PAGES, ge=1, le=25)
    bootstrap_pages: int = Field(
        default=DEFAULT_BOOTSTRAP_PAGES, ge=1, le=MAX_BOOTSTRAP_PAGES
    )
    timeout_seconds: float = Field(default=30.0, ge=5, le=120)

    @model_validator(mode="after")
    def _require_targets(self):
        if not self.targets:
            raise ValueError(
                "Microsoft Teams trigger needs at least one channel or chat "
                "target."
            )
        return self


#: Short alias used by integration code that names the class generically.
TeamsPoller = MicrosoftTeamsPoller

TEAMS_POLLERS: dict[str, type[NativePoller]] = {
    MicrosoftTeamsPoller.key: MicrosoftTeamsPoller,
}
TEAMS_NATIVE_POLLERS = TEAMS_POLLERS
TEAMS_NATIVE_POLLER_NODE_TYPES: dict[str, str] = {
    MicrosoftTeamsPoller.key: MicrosoftTeamsPoller.key,
}
TEAMS_NODE_OPTION_FIELDS: dict[str, tuple[str, ...]] = {
    MicrosoftTeamsPoller.key: (
        "targets",
        "mailbox",
        "max_results",
        "max_pages",
        "bootstrap_pages",
        "timeout_seconds",
    ),
}

# Provider-prefixed aliases mirror the naming used by the other native
# poller modules and keep integration imports unambiguous.
MICROSOFT_TEAMS_TRIGGER_KEY = TEAMS_POLLER_KEY
MICROSOFT_TEAMS_POLLERS = TEAMS_POLLERS
MICROSOFT_TEAMS_NODE_TYPES = TEAMS_NATIVE_POLLER_NODE_TYPES
MICROSOFT_TEAMS_NODE_OPTION_FIELDS = TEAMS_NODE_OPTION_FIELDS
NATIVE_TEAMS_POLLERS = TEAMS_POLLERS
NATIVE_TEAMS_POLLER_NODE_TYPES = TEAMS_NATIVE_POLLER_NODE_TYPES

_ORIGINAL_UNSUPPORTED_REASON: str | None = None
_TEAMS_NODE_CLASSES_CACHE: tuple[type, ...] | None = None

# Filled lazily by __getattr__ below; the declarations keep type checkers and
# __all__ aware of the names without importing the node runtime at import time.
TEAMS_NATIVE_POLLING_NODE_CLASSES: tuple[type, ...]
MicrosoftTeamsTriggerNode: type


def teams_native_polling_node_classes() -> tuple[type, ...]:
    """Build the Teams trigger node class lazily to avoid import cycles."""
    global _TEAMS_NODE_CLASSES_CACHE
    if _TEAMS_NODE_CLASSES_CACHE is None:
        import app.nodes.registry  # noqa: F401
        from app.nodes.native_polling_triggers import NativePollingTriggerNode

        class MicrosoftTeamsTriggerNode(NativePollingTriggerNode):
            node_type = MicrosoftTeamsPoller.key
            display_name = "Microsoft Teams Trigger"
            description = (
                "Poll Teams channel and chat message deltas with one cursor per "
                "configured channel or chat."
            )
            icon = "msteams"
            credential_types = ["microsoft_graph"]
            parameters_schema = MicrosoftTeamsTriggerParams
            native_poller_key = MicrosoftTeamsPoller.key

        _TEAMS_NODE_CLASSES_CACHE = (MicrosoftTeamsTriggerNode,)
    return _TEAMS_NODE_CLASSES_CACHE


def register_teams_native_pollers() -> tuple[str, ...]:
    """Register the Teams poller and node in the shared native registries.

    Idempotent.  Call this *after* ``register_extra_native_pollers`` so the
    Phase 46 extra registry does not re-add the Teams key to its unsupported
    map after this function removes it.
    """
    global _ORIGINAL_UNSUPPORTED_REASON

    from app.triggers import native_pollers as base
    from app.triggers import registry as trigger_registry

    if _ORIGINAL_UNSUPPORTED_REASON is None:
        _ORIGINAL_UNSUPPORTED_REASON = base.UNSUPPORTED_NATIVE_POLLERS.get(
            TEAMS_POLLER_KEY
        )

    base._POLLERS.update(TEAMS_POLLERS)
    base.NATIVE_POLLER_NODE_TYPES.update(TEAMS_NATIVE_POLLER_NODE_TYPES)
    base._NODE_OPTION_FIELDS.update(TEAMS_NODE_OPTION_FIELDS)
    base.UNSUPPORTED_NATIVE_POLLERS.pop(TEAMS_POLLER_KEY, None)
    trigger_registry.POLL_TRIGGER_TYPES.add(TEAMS_POLLER_KEY)
    trigger_registry.TRIGGER_NODE_TYPES.add(TEAMS_POLLER_KEY)

    import app.nodes.registry  # noqa: F401
    from app.nodes import native_polling_triggers as node_module
    from app.nodes.registry import register

    classes = teams_native_polling_node_classes()
    existing = tuple(node_module.NATIVE_POLLING_NODE_CLASSES)
    for cls in classes:
        register(cls)
        if cls not in existing:
            existing = existing + (cls,)
    node_module.NATIVE_POLLING_NODE_CLASSES = existing
    return (TEAMS_POLLER_KEY,)


register_teams_poller = register_teams_native_pollers
register_microsoft_teams_poller = register_teams_native_pollers


def unregister_teams_native_pollers() -> None:
    """Undo :func:`register_teams_native_pollers` (tests / opt-out)."""
    from app.triggers import native_pollers as base
    from app.triggers import registry as trigger_registry

    base._POLLERS.pop(TEAMS_POLLER_KEY, None)
    base.NATIVE_POLLER_NODE_TYPES.pop(TEAMS_POLLER_KEY, None)
    base._NODE_OPTION_FIELDS.pop(TEAMS_POLLER_KEY, None)
    if _ORIGINAL_UNSUPPORTED_REASON is not None:
        base.UNSUPPORTED_NATIVE_POLLERS[TEAMS_POLLER_KEY] = (
            _ORIGINAL_UNSUPPORTED_REASON
        )
    trigger_registry.POLL_TRIGGER_TYPES.discard(TEAMS_POLLER_KEY)
    trigger_registry.TRIGGER_NODE_TYPES.discard(TEAMS_POLLER_KEY)

    import app.nodes.registry  # noqa: F401
    from app.nodes import native_polling_triggers as node_module
    from app.nodes.registry import NODE_REGISTRY

    extra = set(teams_native_polling_node_classes())
    node_module.NATIVE_POLLING_NODE_CLASSES = tuple(
        cls for cls in node_module.NATIVE_POLLING_NODE_CLASSES if cls not in extra
    )
    for cls in extra:
        if NODE_REGISTRY.get(cls.node_type) is cls:
            NODE_REGISTRY.pop(cls.node_type, None)


unregister_teams_poller = unregister_teams_native_pollers


def __getattr__(name: str) -> Any:
    if name in (
        "TEAMS_NATIVE_POLLING_NODE_CLASSES",
        "MicrosoftTeamsTriggerNode",
    ):
        classes = teams_native_polling_node_classes()
        value = classes if name == "TEAMS_NATIVE_POLLING_NODE_CLASSES" else classes[0]
        globals()[name] = value
        return value
    raise AttributeError(name)


__all__ = [
    "MAX_BOOTSTRAP_PAGES",
    "MAX_RESULTS",
    "MAX_TARGETS",
    "MICROSOFT_TEAMS_NODE_OPTION_FIELDS",
    "MICROSOFT_TEAMS_NODE_TYPES",
    "MICROSOFT_TEAMS_POLLERS",
    "MICROSOFT_TEAMS_TRIGGER_KEY",
    "MicrosoftTeamsPoller",
    "NATIVE_TEAMS_POLLER_NODE_TYPES",
    "NATIVE_TEAMS_POLLERS",
    "MicrosoftTeamsTargetParams",
    "MicrosoftTeamsTriggerNode",  # noqa: F822 (lazy __getattr__)
    "MicrosoftTeamsTriggerParams",
    "TEAMS_NATIVE_POLLER_NODE_TYPES",
    "TEAMS_NATIVE_POLLERS",
    "TEAMS_NATIVE_POLLING_NODE_CLASSES",  # noqa: F822 (lazy __getattr__)
    "TEAMS_NODE_OPTION_FIELDS",
    "TEAMS_POLLER_KEY",
    "TEAMS_POLLERS",
    "TEAMS_PROVIDER",
    "TeamsPoller",
    "TeamsTarget",
    "register_microsoft_teams_poller",
    "register_teams_native_pollers",
    "register_teams_poller",
    "teams_native_polling_node_classes",
    "unregister_teams_native_pollers",
    "unregister_teams_poller",
]
