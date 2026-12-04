"""Global spacing between outbound third-party API calls.

Workflow runs frequently fan out one connector call per record. To avoid
bursting a provider (and to match the product's default integration
cadence), each execution may make at most one outbound HTTP call per
``API_CALL_MIN_INTERVAL_SECONDS`` (default 1.0s).

The throttle is keyed by execution id so concurrent runs do not delay
each other. Calls within one execution share a lock and a "last call"
timestamp; the first call runs immediately and each subsequent call
waits for the remaining interval.
"""

from __future__ import annotations

import asyncio
import time

from app.telemetry.context import current_execution_id

_DEFAULT_INTERVAL = 1.0
_last_call: dict[str, float] = {}
_locks: dict[str, asyncio.Lock] = {}


def _interval_seconds() -> float:
    from app.config import get_settings

    try:
        value = float(getattr(get_settings(), "api_call_min_interval_seconds", _DEFAULT_INTERVAL))
    except (TypeError, ValueError):
        return _DEFAULT_INTERVAL
    return max(0.0, value)


async def wait_for_api_slot() -> None:
    """Wait until this execution may issue its next outbound API call."""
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
