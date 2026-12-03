"""Google Business Profile reviews poller (Phase 50, W33).

``google_business_profile_trigger`` is a native reviews poller.  The provider
does not expose a "reviews changed since" filter, so the poller walks
``accounts.locations.reviews.list`` ordered by ``updateTime desc`` and stops at
the stored ``updateTime`` watermark.  The watermark is an ISO-8601 string
normalized to a fixed-width UTC form, which makes lexicographic comparison
correct.  Review ids exactly at the watermark are recorded in
``at_cursor_ids`` so a review is not replayed when several reviews share the
same timestamp.

Cursor shape (stored in ``PollingTrigger.json_body["cursor"]``)::

    {
      "account_id": "123",
      "location_id": "456",
      "update_time": "2026-01-01T00:00:00.000000Z",
      "at_cursor_ids": ["review-id", ...],
      "initialized_at": "...",
      "page_token": "...",           # only while a drain is in flight
      "page_count": 1,
      "drain_max_update_time": "...",
      "drain_at_ids": [...]
    }

The cursor is bound to the account/location pair.  Reconfiguring the trigger
to a different location discards the old watermark and takes a fresh baseline
instead of replaying the new location's history or filtering it with another
location's clock.

A newly registered trigger takes a baseline from the newest reviews page and
emits nothing.  Only reviews whose ``updateTime`` is newer than that baseline
(or exactly at it with an unseen review id) become workflow items, so the
first poll never fabricates historical events.

There is deliberately no ``endpoint_url`` option: requests are always built on
the fixed Business Profile host from typed account/location ids.  OAuth uses
the shared Google refresh-token helper, which also gives the base poller its
one-shot 401 refresh/retry.  429/5xx responses keep the shared retryable
metadata (including ``Retry-After``) for the polling daemon's backoff.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any, Mapping
from urllib.parse import quote, urlparse

from pydantic import BaseModel, Field

from app.connectors import ConnectorErrorCode
from app.triggers import native_pollers as _base_native
from app.triggers.native_pollers import (
    DEFAULT_TIMEOUT,
    NativePoller,
    PollRequest,
    PollResult,
    PollingError,
    _google_access_token,
    _has_fresh_access_token,
    _key,
)

logger = logging.getLogger("triggers.native_business_profile_poller")

GOOGLE_BUSINESS_PROFILE_TRIGGER_KEY = "google_business_profile_trigger"
GOOGLE_BUSINESS_PROFILE_REVIEWS_BASE = "https://mybusiness.googleapis.com/v4"
GOOGLE_BUSINESS_PROFILE_REVIEWS_HOST = "mybusiness.googleapis.com"
ALLOWED_GOOGLE_BUSINESS_PROFILE_HOSTS = frozenset({GOOGLE_BUSINESS_PROFILE_REVIEWS_HOST})
GOOGLE_BUSINESS_PROFILE_SCOPE_HINT = "business.manage"

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 50
DEFAULT_MAX_PAGES = 10
MAX_PAGES = 50

_CREDENTIAL_HINT = (
    "Google Business Profile needs a google_business_profile credential with a "
    f"refresh_token ({GOOGLE_BUSINESS_PROFILE_SCOPE_HINT}); reconnect the "
    "account in Credentials."
)

_PAGE_CURSOR_FIELDS = (
    "page_token",
    "page_count",
    "drain_max_update_time",
    "drain_at_ids",
)


# ----------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------


def _now_timestamp() -> str:
    """UTC now in the same fixed-width form used for provider timestamps."""
    return (
        datetime.now(UTC)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z")
    )


def _normalize_timestamp(value: Any) -> str:
    """Normalize an RFC3339 timestamp to fixed-width UTC (``...Z``).

    Google returns RFC3339 timestamps with 0, 3, 6 or 9 fractional digits.
    Fixed-width microseconds keep string ordering identical to time ordering.
    Returns ``""`` for a missing or malformed value.
    """
    text = str(value or "").strip()
    if not text:
        return ""
    candidate = text[:-1] + "+00:00" if text[-1:].lower() == "z" else text
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat(timespec="microseconds").replace(
        "+00:00", "Z"
    )


def _cfg_int(
    options: Mapping[str, Any], name: str, default: int, low: int, high: int
) -> int:
    try:
        value = int(options.get(name, default))
    except (TypeError, ValueError):
        value = default
    return min(max(value, low), high)


def _normalize_resource_id(value: Any, prefix: str, option: str) -> str:
    """Accept ``123`` or ``accounts/123`` and return the bare id.

    The id is interpolated into a fixed provider path, so separators and
    control characters are rejected instead of being silently quoted away.
    """
    raw = str(value or "").strip()
    if not raw:
        raise PollingError(
            ConnectorErrorCode.NOT_CONFIGURED,
            f"Google Business Profile trigger requires a '{option}' option "
            f"(for example '123' or '{prefix}/123').",
            retryable=False,
            provider=GOOGLE_BUSINESS_PROFILE_TRIGGER_KEY,
        )
    marker = f"{prefix}/"
    if raw.lower().startswith(marker):
        raw = raw[len(marker):]
    if (
        not raw
        or "/" in raw
        or "?" in raw
        or "#" in raw
        or any(char.isspace() or ord(char) < 32 for char in raw)
    ):
        raise PollingError(
            ConnectorErrorCode.NOT_CONFIGURED,
            f"Google Business Profile trigger '{option}' must be a bare "
            f"resource id (received an invalid resource name).",
            retryable=False,
            provider=GOOGLE_BUSINESS_PROFILE_TRIGGER_KEY,
        )
    return raw


def _normalize_location_id(value: Any) -> str:
    raw = str(value or "").strip()
    lowered = raw.lower()
    if "/locations/" in lowered:
        raw = raw[lowered.rindex("/locations/") + len("/locations/"):]
    return _normalize_resource_id(raw, "locations", "location_id")


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple, set)):
        return []
    return [str(item) for item in value if str(item)]


def _review_id(review: Mapping[str, Any]) -> str:
    review_id = str(review.get("reviewId") or "").strip()
    if review_id:
        return review_id
    name = str(review.get("name") or "").strip()
    return name.rsplit("/", 1)[-1] if name else ""


def _review_timestamp(review: Mapping[str, Any]) -> str:
    return _normalize_timestamp(
        review.get("updateTime") or review.get("createTime")
    )


def _watermark(reviews: list[Any]) -> tuple[str, list[str]]:
    """Return the newest normalized timestamp plus its review ids."""
    best = ""
    ids: list[str] = []
    for review in reviews:
        if not isinstance(review, Mapping):
            continue
        review_id = _review_id(review)
        if not review_id:
            continue
        timestamp = _review_timestamp(review)
        if not timestamp:
            continue
        if timestamp > best:
            best = timestamp
            ids = [review_id]
        elif timestamp == best and review_id not in ids:
            ids.append(review_id)
    return best, sorted(ids)


def _assert_business_profile_url(url: str) -> str:
    """Reject anything that is not the fixed Business Profile reviews host."""
    parsed = urlparse(url)
    try:
        port = parsed.port
    except ValueError:
        port = -1
    if (
        parsed.scheme.lower() != "https"
        or (parsed.hostname or "").lower() not in ALLOWED_GOOGLE_BUSINESS_PROFILE_HOSTS
        or parsed.username
        or parsed.password
        or port not in (None, 443)
        or not parsed.path.startswith("/v4/")
    ):
        raise PollingError(
            ConnectorErrorCode.BAD_REQUEST,
            "Google Business Profile reviews must use the fixed "
            "https://mybusiness.googleapis.com/v4 host.",
            retryable=False,
            provider=GOOGLE_BUSINESS_PROFILE_TRIGGER_KEY,
        )
    return url


def _auth_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "Accept-Encoding": "identity",
    }


# ----------------------------------------------------------------------
# Poller
# ----------------------------------------------------------------------


class GoogleBusinessProfileReviewsPoller(NativePoller):
    """Business Profile ``reviews.list`` with an ``updateTime`` watermark."""

    key = GOOGLE_BUSINESS_PROFILE_TRIGGER_KEY
    provider = "google_business_profile"
    credential_type = "google_business_profile"
    supports_oauth = True
    default_interval_seconds = 300

    # -- credentials ----------------------------------------------------

    async def resolve_credentials(
        self, credentials: Mapping[str, Any], *, force_refresh: bool = False
    ) -> dict[str, Any]:
        creds = dict(credentials or {})
        if (
            not force_refresh
            and not creds.get("refresh_token")
            and not _has_fresh_access_token(creds)
        ):
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                _CREDENTIAL_HINT,
                retryable=False,
                provider=self.provider,
            )
        try:
            return await _google_access_token(
                creds,
                http_client=self.http_client,
                force_refresh=force_refresh,
            )
        except PollingError as exc:
            if exc.code == ConnectorErrorCode.NOT_CONFIGURED.value:
                raise PollingError(
                    ConnectorErrorCode.NOT_CONFIGURED,
                    _CREDENTIAL_HINT,
                    retryable=False,
                    provider=self.provider,
                ) from exc
            raise

    # -- ids / request --------------------------------------------------

    def _account_id(self) -> str:
        return _normalize_resource_id(
            self.options.get("account_id"), "accounts", "account_id"
        )

    def _location_id(self) -> str:
        return _normalize_location_id(self.options.get("location_id"))

    def _identity(self) -> tuple[str, str]:
        return self._account_id(), self._location_id()

    def _page_size(self) -> int:
        return _cfg_int(
            self.options, "page_size", DEFAULT_PAGE_SIZE, 1, MAX_PAGE_SIZE
        )

    def _max_pages(self) -> int:
        return _cfg_int(
            self.options, "max_pages", DEFAULT_MAX_PAGES, 1, MAX_PAGES
        )

    def _reviews_url(self, account_id: str, location_id: str) -> str:
        return _assert_business_profile_url(
            f"{GOOGLE_BUSINESS_PROFILE_REVIEWS_BASE}"
            f"/accounts/{quote(account_id, safe='')}"
            f"/locations/{quote(location_id, safe='')}/reviews"
        )

    def _request_params(self, cursor: Mapping[str, Any]) -> dict[str, Any]:
        params: dict[str, Any] = {
            "pageSize": self._page_size(),
            "orderBy": "updateTime desc",
        }
        page_token = str(cursor.get("page_token") or "").strip()
        if page_token:
            params["pageToken"] = page_token
        return params

    def build_request(
        self, credentials: Mapping[str, Any], cursor: Mapping[str, Any] | None
    ) -> PollRequest:
        cursor = cursor or {}
        token = str(credentials.get("access_token") or "").strip()
        if not token:
            raise PollingError(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Google Business Profile needs an OAuth access token; "
                "resolve credentials first.",
                retryable=False,
                provider=self.provider,
            )
        account_id, location_id = self._identity()
        return PollRequest(
            method="GET",
            url=self._reviews_url(account_id, location_id),
            headers=_auth_headers(token),
            params=self._request_params(cursor),
            timeout=float(self.options.get("timeout_seconds") or DEFAULT_TIMEOUT),
        )

    # -- cursor baseline ------------------------------------------------

    def _reviews(self, payload: Any) -> list[Any]:
        if not isinstance(payload, dict):
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Google Business Profile returned a non-object payload.",
                retryable=False,
                provider=self.provider,
            )
        reviews = payload.get("reviews")
        if reviews is None:
            reviews = []
        if not isinstance(reviews, list):
            raise PollingError(
                ConnectorErrorCode.PROVIDER_ERROR,
                "Google Business Profile returned an invalid 'reviews' field.",
                retryable=False,
                provider=self.provider,
            )
        return reviews

    def _baseline_cursor(
        self, payload: Any, account_id: str, location_id: str
    ) -> dict[str, Any]:
        reviews = self._reviews(payload)
        watermark, at_cursor_ids = _watermark(reviews)
        return {
            "account_id": account_id,
            "location_id": location_id,
            "update_time": watermark or _now_timestamp(),
            "at_cursor_ids": at_cursor_ids,
            "initialized_at": _now_timestamp(),
        }

    async def initial_cursor(
        self, credentials: Mapping[str, Any]
    ) -> dict[str, Any]:
        creds = await self.resolve_credentials(credentials)
        account_id, location_id = self._identity()
        request = self.build_request(creds, {})
        payload, _headers, _status = await self._execute_http(request)
        return self._baseline_cursor(payload, account_id, location_id)

    def _cursor_matches(
        self,
        cursor: Mapping[str, Any],
        account_id: str,
        location_id: str,
    ) -> bool:
        return bool(_normalize_timestamp(cursor.get("update_time"))) and (
            str(cursor.get("account_id") or "") == account_id
            and str(cursor.get("location_id") or "") == location_id
        )

    async def _fetch_once(
        self, credentials: Mapping[str, Any], cursor: dict[str, Any]
    ) -> PollResult:
        account_id, location_id = self._identity()
        if not self._cursor_matches(cursor, account_id, location_id):
            baseline = await self.initial_cursor(credentials)
            return PollResult(
                items=[],
                next_cursor=baseline,
                metadata={
                    "baseline": True,
                    "mode": "baseline",
                    "reason": "cursor_uninitialized",
                },
            )
        try:
            return await super()._fetch_once(credentials, cursor)
        except PollingError as exc:
            if cursor.get("page_token") and exc.status_code in (400, 404):
                # Page tokens are short-lived.  Restart the drain from the
                # newest page rather than wedging the trigger on a token the
                # provider no longer accepts.  Replayed items are removed by
                # the daemon's review-id dedupe keys.
                logger.info(
                    "restarting Google Business Profile drain after stale page "
                    "token (status %s)",
                    exc.status_code,
                )
                restarted = {
                    key: value
                    for key, value in cursor.items()
                    if key not in _PAGE_CURSOR_FIELDS
                }
                restarted["restarted_at"] = _now_timestamp()
                return await super()._fetch_once(credentials, restarted)
            raise

    # -- parsing --------------------------------------------------------

    def _review_item(
        self,
        review: Mapping[str, Any],
        review_id: str,
        update_time: str,
        watermark: str,
        account_id: str,
        location_id: str,
    ) -> dict[str, Any]:
        create_time = _normalize_timestamp(review.get("createTime"))
        event = (
            "review_created"
            if create_time and create_time > watermark
            else "review_updated"
        )
        return {
            **review,
            "event": event,
            "review_id": review_id,
            "account_id": account_id,
            "location_id": location_id,
            "star_rating": review.get("starRating"),
            "comment": review.get("comment") or "",
            "create_time": create_time,
            "update_time": update_time,
        }

    def parse_response(
        self,
        payload: Any,
        cursor: Mapping[str, Any] | None = None,
    ) -> PollResult:
        cursor = dict(cursor or {})
        reviews = self._reviews(payload)
        account_id, location_id = self._identity()

        if not self._cursor_matches(cursor, account_id, location_id):
            return PollResult(
                items=[],
                next_cursor=self._baseline_cursor(payload, account_id, location_id),
                metadata={
                    "baseline": True,
                    "mode": "baseline",
                    "reason": "cursor_uninitialized",
                    "raw_count": len(reviews),
                },
            )

        watermark = _normalize_timestamp(cursor.get("update_time"))
        at_cursor = set(_string_list(cursor.get("at_cursor_ids")))
        drain_max = (
            _normalize_timestamp(cursor.get("drain_max_update_time")) or watermark
        )
        drain_at = _string_list(cursor.get("drain_at_ids"))
        try:
            previous_pages = int(cursor.get("page_count") or 0)
        except (TypeError, ValueError):
            previous_pages = 0
        page_count = min(max(previous_pages, 0), 10_000) + 1
        max_pages = self._max_pages()

        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        skipped = 0
        malformed = 0
        page_newest = ""
        emitted_this_page = 0

        for raw in reviews:
            if not isinstance(raw, dict):
                malformed += 1
                continue
            review_id = _review_id(raw)
            update_time = _review_timestamp(raw)
            if not review_id or not update_time:
                malformed += 1
                continue
            if update_time > page_newest:
                page_newest = update_time

            if update_time > drain_max:
                drain_max = update_time
                drain_at = [review_id]
            elif update_time == drain_max and review_id not in drain_at:
                drain_at.append(review_id)

            if review_id in seen:
                skipped += 1
                continue
            seen.add(review_id)

            if update_time < watermark or (
                update_time == watermark and review_id in at_cursor
            ):
                skipped += 1
                continue

            items.append(
                self._review_item(
                    raw,
                    review_id,
                    update_time,
                    watermark,
                    account_id,
                    location_id,
                )
            )
            emitted_this_page += 1

        next_token = str(payload.get("nextPageToken") or "").strip()
        # Reviews are ordered by updateTime desc, so a page whose newest entry
        # is already at or below the watermark (with nothing new emitted)
        # cannot be followed by newer reviews.
        stop_early = bool(
            page_newest
            and page_newest <= watermark
            and emitted_this_page == 0
        )
        more_pages = bool(next_token) and page_count < max_pages and not stop_early
        truncated = bool(next_token) and not more_pages and not stop_early

        base_cursor = {
            "account_id": account_id,
            "location_id": location_id,
            "initialized_at": cursor.get("initialized_at") or _now_timestamp(),
        }
        if more_pages:
            next_cursor = {
                **base_cursor,
                "update_time": watermark,
                "at_cursor_ids": sorted(at_cursor),
                "page_token": next_token,
                "page_count": page_count,
                "drain_max_update_time": drain_max,
                "drain_at_ids": sorted(set(drain_at)),
            }
            mode = "reviews_paged"
        elif truncated:
            # The page cap was hit before the drain reached the old watermark.
            # Keep the old watermark and drop the page token: the next poll
            # restarts from the newest page, and the daemon's review-id dedupe
            # keys prevent repeated executions for items already emitted.
            next_cursor = {
                **base_cursor,
                "update_time": watermark,
                "at_cursor_ids": sorted(at_cursor),
                "truncated_at": _now_timestamp(),
            }
            mode = "reviews_truncated"
        else:
            new_watermark = drain_max or watermark or _now_timestamp()
            if new_watermark == watermark:
                new_at = sorted(at_cursor | set(drain_at))
            else:
                new_at = sorted(set(drain_at))
            next_cursor = {
                **base_cursor,
                "update_time": new_watermark,
                "at_cursor_ids": new_at,
            }
            mode = "reviews"

        return PollResult(
            items=items,
            next_cursor=next_cursor,
            metadata={
                "mode": mode,
                "raw_count": len(reviews),
                "emitted_count": len(items),
                "skipped_count": skipped,
                "malformed_count": malformed,
                "watermark": next_cursor.get("update_time"),
                "paged": bool(next_cursor.get("page_token")),
                "truncated": mode == "reviews_truncated",
            },
        )

    def dedupe_key(self, item: Mapping[str, Any]) -> str:
        review_id = str(item.get("review_id") or "").strip()
        update_time = _normalize_timestamp(item.get("update_time")) or str(
            item.get("update_time") or ""
        ).strip()
        if review_id and update_time:
            return f"gbp:review:{review_id}:{update_time}"
        if review_id:
            return f"gbp:review:{review_id}"
        return _key(
            "gbp:review",
            {
                "review_id": item.get("review_id"),
                "update_time": item.get("update_time"),
                "star_rating": item.get("star_rating"),
                "comment": item.get("comment"),
            },
        )


# Conventional alias for callers that do not need the "reviews" qualifier.
GoogleBusinessProfilePoller = GoogleBusinessProfileReviewsPoller


# ----------------------------------------------------------------------
# Node params / integration metadata
# ----------------------------------------------------------------------


class GoogleBusinessProfileTriggerParams(BaseModel):
    interval_seconds: int = Field(default=300, ge=30, le=86400)
    account_id: str = Field(
        min_length=1,
        max_length=255,
        description="Business Profile account id, with or without the 'accounts/' prefix.",
    )
    location_id: str = Field(
        min_length=1,
        max_length=255,
        description="Business Profile location id, with or without the 'locations/' prefix.",
    )
    page_size: int = Field(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE)
    max_pages: int = Field(
        default=DEFAULT_MAX_PAGES,
        ge=1,
        le=MAX_PAGES,
        description="Safety cap on pages followed in one poll.",
    )
    timeout_seconds: float = Field(default=30.0, ge=5, le=120)


BUSINESS_PROFILE_POLLERS: dict[str, type[NativePoller]] = {
    GoogleBusinessProfileReviewsPoller.key: GoogleBusinessProfileReviewsPoller,
}

GOOGLE_BUSINESS_PROFILE_NODE_TYPES: dict[str, str] = {
    key: key for key in BUSINESS_PROFILE_POLLERS
}

GOOGLE_BUSINESS_PROFILE_NODE_OPTION_FIELDS: dict[str, tuple[str, ...]] = {
    GOOGLE_BUSINESS_PROFILE_TRIGGER_KEY: (
        "account_id",
        "location_id",
        "page_size",
        "max_pages",
        "timeout_seconds",
    ),
}

_NODE_CLASS_CACHE: type | None = None


def business_profile_trigger_node_class() -> type:
    """Build the passive trigger node lazily (avoids an import cycle).

    The node registry must finish loading before ``app.nodes`` can be
    imported from here; mirroring ``native_pollers_extra`` keeps registration
    safe when the built-in loader imports this module.
    """
    global _NODE_CLASS_CACHE
    if _NODE_CLASS_CACHE is None:
        import app.nodes.registry  # noqa: F401
        from app.nodes.native_polling_triggers import NativePollingTriggerNode

        class GoogleBusinessProfileTriggerNode(NativePollingTriggerNode):
            node_type = GOOGLE_BUSINESS_PROFILE_TRIGGER_KEY
            display_name = "Google Business Profile Trigger"
            description = (
                "Poll new and updated Business Profile reviews with an "
                "updateTime watermark."
            )
            icon = "google_business_profile"
            credential_types = ["google_business_profile"]
            parameters_schema = GoogleBusinessProfileTriggerParams
            native_poller_key = GoogleBusinessProfileReviewsPoller.key

        _NODE_CLASS_CACHE = GoogleBusinessProfileTriggerNode
    return _NODE_CLASS_CACHE


def register_google_business_profile_poller() -> tuple[str, ...]:
    """Register the poller and node in the shared runtime registries.

    Idempotent.  The polling daemon resolves the trigger through
    ``app.triggers.native_pollers._POLLERS`` / ``NATIVE_POLLER_NODE_TYPES`` and
    ``app.triggers.registry`` classifies polling node types, so all three
    registries are updated here.
    """
    from app.nodes import native_polling_triggers as node_module
    from app.nodes.registry import register
    from app.triggers import registry as trigger_registry

    _base_native._POLLERS.update(BUSINESS_PROFILE_POLLERS)
    _base_native.NATIVE_POLLER_NODE_TYPES.update(GOOGLE_BUSINESS_PROFILE_NODE_TYPES)
    _base_native._NODE_OPTION_FIELDS.update(
        GOOGLE_BUSINESS_PROFILE_NODE_OPTION_FIELDS
    )
    _base_native.UNSUPPORTED_NATIVE_POLLERS.pop(
        GOOGLE_BUSINESS_PROFILE_TRIGGER_KEY, None
    )
    trigger_registry.POLL_TRIGGER_TYPES.add(GOOGLE_BUSINESS_PROFILE_TRIGGER_KEY)
    trigger_registry.TRIGGER_NODE_TYPES.add(GOOGLE_BUSINESS_PROFILE_TRIGGER_KEY)

    cls = business_profile_trigger_node_class()
    if cls not in node_module.NATIVE_POLLING_NODE_CLASSES:
        node_module.NATIVE_POLLING_NODE_CLASSES = (
            *node_module.NATIVE_POLLING_NODE_CLASSES,
            cls,
        )
    register(cls)
    return tuple(BUSINESS_PROFILE_POLLERS)


def unregister_google_business_profile_poller() -> None:
    """Undo :func:`register_google_business_profile_poller` (tests/opt-out)."""
    from app.nodes import native_polling_triggers as node_module
    from app.nodes.registry import NODE_REGISTRY
    from app.triggers import registry as trigger_registry

    for key in BUSINESS_PROFILE_POLLERS:
        _base_native._POLLERS.pop(key, None)
        _base_native.NATIVE_POLLER_NODE_TYPES.pop(key, None)
        _base_native._NODE_OPTION_FIELDS.pop(key, None)
    trigger_registry.POLL_TRIGGER_TYPES.discard(GOOGLE_BUSINESS_PROFILE_TRIGGER_KEY)
    trigger_registry.TRIGGER_NODE_TYPES.discard(GOOGLE_BUSINESS_PROFILE_TRIGGER_KEY)

    cls = business_profile_trigger_node_class()
    node_module.NATIVE_POLLING_NODE_CLASSES = tuple(
        item
        for item in node_module.NATIVE_POLLING_NODE_CLASSES
        if item is not cls
    )
    if NODE_REGISTRY.get(GOOGLE_BUSINESS_PROFILE_TRIGGER_KEY) is cls:
        NODE_REGISTRY.pop(GOOGLE_BUSINESS_PROFILE_TRIGGER_KEY, None)


register_business_profile_poller = register_google_business_profile_poller

__all__ = [
    "ALLOWED_GOOGLE_BUSINESS_PROFILE_HOSTS",
    "BUSINESS_PROFILE_POLLERS",
    "GOOGLE_BUSINESS_PROFILE_NODE_OPTION_FIELDS",
    "GOOGLE_BUSINESS_PROFILE_NODE_TYPES",
    "GOOGLE_BUSINESS_PROFILE_REVIEWS_BASE",
    "GOOGLE_BUSINESS_PROFILE_REVIEWS_HOST",
    "GOOGLE_BUSINESS_PROFILE_SCOPE_HINT",
    "GOOGLE_BUSINESS_PROFILE_TRIGGER_KEY",
    "GoogleBusinessProfilePoller",
    "GoogleBusinessProfileReviewsPoller",
    "GoogleBusinessProfileTriggerParams",
    "business_profile_trigger_node_class",
    "register_business_profile_poller",
    "register_google_business_profile_poller",
    "unregister_google_business_profile_poller",
]
