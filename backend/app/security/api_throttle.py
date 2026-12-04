"""Outbound API pacing.

Two mechanisms coexist:

- ``wait_for_api_slot()`` keeps the legacy global spacing between calls in
  one execution. It remains the fallback for callers that cannot identify a
  provider host.
- ``api_slot(provider)`` applies a provider-aware token bucket plus a
  bounded concurrency lease. This is what HTTP connectors use, so calls to
  different providers (or independent branches) no longer serialize behind
  one global 1-second lock.

The provider bucket is keyed by tenant (or execution when no tenant context
is available) and host, so one tenant cannot exhaust another tenant's
allowance. ``Retry-After``/429 responses pause only the affected provider.
"""

from __future__ import annotations

import asyncio
import logging
import time
import weakref
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from functools import lru_cache
from typing import Any, AsyncIterator, Mapping
from urllib.parse import urlparse

from app.telemetry.context import (
    current_execution_id,
    current_organization_id,
    current_workspace_id,
)

logger = logging.getLogger(__name__)

_DEFAULT_INTERVAL = 1.0
_last_call: dict[str, float] = {}
_locks: dict[str, asyncio.Lock] = {}


@dataclass
class _ProviderState:
    tokens: float
    last_refill: float
    semaphore: asyncio.Semaphore
    rate: float
    burst: int
    blocked_until: float = 0.0
    consecutive_429: int = 0


# Event loops own asyncio primitives. A worker may run each execution on a
# fresh loop, so provider state is scoped to the loop and released with it.
_provider_states: Any = weakref.WeakKeyDictionary()

# Provider keys are normalized once; parsing the override JSON on every
# acquire would add avoidable work to the hot path.
@lru_cache(maxsize=8)
def _parse_overrides(raw: str) -> dict[str, dict[str, float]]:
    import json

    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    parsed: dict[str, dict[str, float]] = {}
    for host, values in data.items():
        if not isinstance(host, str) or not isinstance(values, dict):
            continue
        normalized: dict[str, float] = {}
        for key in ("rps", "burst", "concurrency"):
            try:
                normalized[key] = float(values[key])
            except (KeyError, TypeError, ValueError):
                continue
        if normalized:
            parsed[host.strip().lower()] = normalized
    return parsed


def _interval_seconds() -> float:
    from app.config import get_settings

    try:
        value = float(getattr(get_settings(), "api_call_min_interval_seconds", _DEFAULT_INTERVAL))
    except (TypeError, ValueError):
        return _DEFAULT_INTERVAL
    return max(0.0, value)


def _provider_config() -> tuple[bool, float, int, int, float, dict[str, dict[str, float]]]:
    """Return (enabled, default_rps, burst, concurrency, max_retry_after, overrides)."""
    from app.config import get_settings

    settings = get_settings()

    def _number(name: str, default: float) -> float:
        try:
            return float(getattr(settings, name, default))
        except (TypeError, ValueError):
            return default

    enabled = bool(getattr(settings, "provider_rate_limit_enabled", True))
    rate = max(0.0, _number("provider_rate_limit_default_rps", 5.0))
    burst = max(1, int(_number("provider_rate_limit_default_burst", 10)))
    concurrency = max(1, int(_number("provider_rate_limit_default_concurrency", 5)))
    max_retry = max(0.0, _number("provider_rate_limit_max_retry_after_s", 300.0))
    raw = str(getattr(settings, "provider_rate_limit_overrides", "") or "")
    overrides = _parse_overrides(raw) if raw.strip() else {}
    return enabled, rate, burst, concurrency, max_retry, overrides


def _normalize_provider(provider: str | None) -> str:
    if not provider:
        return ""
    raw = str(provider).strip().lower()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw if "://" in raw else f"//{raw}")
        host = (parsed.hostname or "").strip().lower().rstrip(".")
    except Exception:
        return ""
    if not host or "/" in host or any(ch.isspace() for ch in host):
        return ""
    return host


def provider_from_url(url: str) -> str:
    """Return the normalized hostname of an outbound URL ('' when unknown)."""
    return _normalize_provider(url)


def _scope_key() -> str:
    organization_id = current_organization_id.get()
    if organization_id is not None:
        return f"org:{organization_id}"
    workspace_id = current_workspace_id.get()
    if workspace_id:
        return f"ws:{workspace_id}"
    execution_id = current_execution_id.get()
    return f"exec:{execution_id}" if execution_id else "global"


def _provider_limits(host: str) -> tuple[bool, float, int, int, float]:
    enabled, rate, burst, concurrency, max_retry, overrides = _provider_config()
    override = overrides.get(host)
    if override:
        rate = max(0.0, override.get("rps", rate))
        burst = max(1, int(override.get("burst", burst)))
        concurrency = max(1, int(override.get("concurrency", concurrency)))
    return enabled, rate, burst, concurrency, max_retry


def _state_for(host: str, *, rate: float, burst: int, concurrency: int) -> _ProviderState:
    loop = asyncio.get_running_loop()
    per_loop = _provider_states.get(loop)
    if per_loop is None:
        per_loop = {}
        _provider_states[loop] = per_loop
    key = f"{_scope_key()}|{host}"
    state = per_loop.get(key)
    now = time.monotonic()
    if state is None:
        state = _ProviderState(
            tokens=float(burst),
            last_refill=now,
            semaphore=asyncio.Semaphore(concurrency),
            rate=rate,
            burst=burst,
        )
        per_loop[key] = state
    else:
        state.rate = rate
        state.burst = burst
        state.tokens = min(float(burst), state.tokens)
    return state


async def _wait_for_token(state: _ProviderState) -> None:
    """Wait for one token without busy-polling."""
    while True:
        now = time.monotonic()
        if state.blocked_until > now:
            await asyncio.sleep(state.blocked_until - now)
            continue

        elapsed = now - state.last_refill
        if elapsed > 0:
            state.tokens = min(
                float(state.burst),
                state.tokens + elapsed * max(state.rate, 0.0),
            )
            state.last_refill = now

        if state.rate <= 0:
            return
        if state.tokens >= 1.0:
            state.tokens -= 1.0
            return

        await asyncio.sleep(max(0.001, (1.0 - state.tokens) / state.rate))


class _ProviderLease:
    __slots__ = ("_semaphore",)

    def __init__(self, semaphore: asyncio.Semaphore) -> None:
        self._semaphore = semaphore

    def release(self) -> None:
        self._semaphore.release()


@asynccontextmanager
async def api_slot(provider: str | None = None) -> AsyncIterator[None]:
    """Acquire pacing for one outbound call.

    With a provider host, applies the provider token bucket and concurrency
    cap. Without one (or when provider pacing is disabled), falls back to the
    legacy per-execution interval so callers still have a safe default.
    """
    host = _normalize_provider(provider)
    enabled, rate, burst, concurrency, _max_retry = _provider_limits(host) if host else (
        False, 0.0, 1, 1, 0.0
    )
    if not host or not enabled:
        await wait_for_api_slot()
        yield
        return

    state = _state_for(host, rate=rate, burst=burst, concurrency=concurrency)
    await state.semaphore.acquire()
    try:
        await _wait_for_token(state)
        yield
    finally:
        state.semaphore.release()


def _retry_after_seconds(headers: Mapping[str, Any] | None) -> float | None:
    if not headers:
        return None
    raw = next(
        (value for key, value in headers.items() if str(key).lower() == "retry-after"),
        None,
    )
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        pass
    try:
        parsed = parsedate_to_datetime(str(raw))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return max(0.0, (parsed - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


def note_provider_response(
    provider: str | None,
    status_code: int | None,
    headers: Mapping[str, Any] | None = None,
) -> None:
    """Pause a provider after a rate-limit response.

    Called by the HTTP clients after each response. Only the affected
    provider/tenant bucket is paused; other providers and tenants continue.
    """
    host = _normalize_provider(provider)
    if not host or status_code is None:
        return
    enabled, rate, burst, concurrency, max_retry = _provider_limits(host)
    if not enabled:
        return
    try:
        state = _state_for(host, rate=rate, burst=burst, concurrency=concurrency)
    except RuntimeError:
        return

    now = time.monotonic()
    if status_code in (429, 503):
        delay = _retry_after_seconds(headers)
        state.consecutive_429 += 1
        if delay is None:
            delay = 2.0 ** min(state.consecutive_429, 8)
        delay = min(max(delay, 0.0), max_retry)
        state.blocked_until = max(state.blocked_until, now + delay)
        state.tokens = 0.0
        state.last_refill = now
        logger.warning(
            "provider %s returned %s; pausing %.2fs",
            host,
            status_code,
            delay,
        )
    else:
        state.consecutive_429 = 0


async def wait_for_api_slot() -> None:
    """Wait until this execution may issue its next outbound API call.

    Legacy global pacing, kept for callers without a provider host. HTTP
    connectors use ``api_slot(host)`` instead, which allows concurrent calls
    to different providers.
    """
    interval = _interval_seconds()
    if interval <= 0:
        return

    key = current_execution_id.get() or "__global__"
    lock = _locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _locks[key] = lock

    async with lock:
        now = time.monotonic()
        last = _last_call.get(key)
        if last is not None:
            remaining = interval - (now - last)
            if remaining > 0:
                await asyncio.sleep(remaining)
        _last_call[key] = time.monotonic()


def reset_provider_states() -> None:
    """Clear per-loop provider state (tests and explicit resets)."""
    _provider_states.clear()
