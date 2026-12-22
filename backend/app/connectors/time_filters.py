"""Shared parsing for CRM "updated since" timestamp filters.

Callers can supply an ISO-8601 timestamp, a Unix timestamp (seconds or
milliseconds), or a relative period such as ``10m`` / ``2h`` / ``1d``
(also ``last 10 minutes`` / ``10 minutes ago``). Empty / ``None`` values
fall back to 1970-01-01T00:00:00Z ("day 1").
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import math
import re
from typing import Any

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_RELATIVE_RE = re.compile(
    r"^\s*(?:(?:last|past)\s+)?(\d+(?:\.\d+)?)\s*"
    r"(s|sec|secs|second|seconds|m|min|mins|minute|minutes|"
    r"h|hr|hrs|hour|hours|d|day|days|w|wk|wks|week|weeks)"
    r"(?:\s+ago)?\s*$",
    re.IGNORECASE,
)
_UNIT_SECONDS = {
    "s": 1.0,
    "sec": 1.0,
    "secs": 1.0,
    "second": 1.0,
    "seconds": 1.0,
    "m": 60.0,
    "min": 60.0,
    "mins": 60.0,
    "minute": 60.0,
    "minutes": 60.0,
    "h": 3600.0,
    "hr": 3600.0,
    "hrs": 3600.0,
    "hour": 3600.0,
    "hours": 3600.0,
    "d": 86400.0,
    "day": 86400.0,
    "days": 86400.0,
    "w": 604800.0,
    "wk": 604800.0,
    "wks": 604800.0,
    "week": 604800.0,
    "weeks": 604800.0,
}


def _from_epoch(number: float, *, kind: str) -> datetime:
    if not math.isfinite(number):
        raise ValueError(f"updated_since must be a finite {kind}.")
    seconds = number / 1000.0 if abs(number) >= 100_000_000_000 else number
    try:
        return max(datetime.fromtimestamp(seconds, tz=UTC), EPOCH)
    except (OverflowError, OSError, ValueError) as exc:
        raise ValueError(f"updated_since {kind} is out of range.") from exc


def parse_updated_since(value: Any, *, now: datetime | None = None) -> datetime:
    """Return a UTC-aware cutoff; empty/``None`` means 1970-01-01T00:00:00Z."""
    if value is None:
        return EPOCH
    if isinstance(value, bool):
        raise ValueError("updated_since must be a timestamp or relative period (e.g. 10m), not a boolean.")
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return max(dt.astimezone(UTC), EPOCH)
    if isinstance(value, date):
        return max(datetime(value.year, value.month, value.day, tzinfo=UTC), EPOCH)
    if isinstance(value, (int, float)):
        return _from_epoch(float(value), kind="timestamp")

    raw = str(value).strip()
    if not raw:
        return EPOCH

    match = _RELATIVE_RE.match(raw)
    if match:
        amount = float(match.group(1))
        unit = _UNIT_SECONDS[match.group(2).lower()]
        current = now or datetime.now(UTC)
        if current.tzinfo is None:
            current = current.replace(tzinfo=UTC)
        return max(current.astimezone(UTC) - timedelta(seconds=amount * unit), EPOCH)

    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", raw):
        return _from_epoch(float(raw), kind="timestamp")

    iso = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError as exc:
        raise ValueError(
            f"Invalid updated_since value '{raw}'. Use an ISO-8601 timestamp "
            "(e.g. 2026-12-19T09:30:00Z), Unix epoch seconds/milliseconds, "
            "or a relative period like 10m, 2h, 1d, or last 10 minutes."
        ) from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return max(dt.astimezone(UTC), EPOCH)


def utc_iso(dt: datetime) -> str:
    """Format as Salesforce SOQL / OData UTC datetime literal."""
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch_ms(dt: datetime) -> int:
    return int(dt.astimezone(UTC).timestamp() * 1000)


UPDATED_SINCE_SCHEMA: dict[str, Any] = {
    "type": "string",
    "title": "Updated since (time period or timestamp)",
    "default": "",
    "placeholder": "10m, 2h, 1d, 2026-12-19T09:30:00Z",
    "description": (
        "Only return records last modified at or after this time. Accepts "
        "relative periods (10m, 2h, 1d, last 10 minutes), ISO-8601 timestamps, "
        "or Unix epoch seconds/milliseconds. Leave empty/null to get all records "
        "from day 1 (1970-01-01T00:00:00Z)."
    ),
}
