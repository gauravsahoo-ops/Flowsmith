import time

import pytest

from app.security import api_throttle
from app.telemetry.context import current_execution_id


@pytest.mark.asyncio
async def test_api_calls_are_spaced_per_execution(monkeypatch):
    monkeypatch.setattr(api_throttle, "_interval_seconds", lambda: 0.08)
    token = current_execution_id.set("exec_throttle_test")
    try:
        started = time.monotonic()
        await api_throttle.wait_for_api_slot()
        await api_throttle.wait_for_api_slot()
        elapsed = time.monotonic() - started
    finally:
        current_execution_id.reset(token)
        api_throttle._last_call.pop("exec_throttle_test", None)
        api_throttle._locks.pop("exec_throttle_test", None)

    assert elapsed >= 0.07
