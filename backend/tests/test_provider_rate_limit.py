"""Provider-aware outbound pacing tests."""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager

import httpx
import pytest

from app.security import api_throttle
from app.security.api_throttle import provider_from_url
from app.telemetry.context import current_organization_id


def _config(
    *,
    enabled: bool = True,
    rate: float = 10.0,
    burst: int = 3,
    concurrency: int = 5,
    max_retry: float = 30.0,
):
    return lambda: (enabled, rate, burst, concurrency, max_retry, {})


@pytest.fixture(autouse=True)
def _reset_limiter():
    api_throttle.reset_provider_states()
    yield
    api_throttle.reset_provider_states()


@pytest.mark.asyncio
async def test_burst_is_immediate_then_rate_limits(monkeypatch):
    monkeypatch.setattr(api_throttle, "_provider_config", _config(rate=10.0, burst=3))

    started = time.monotonic()
    for _ in range(3):
        async with api_throttle.api_slot("api.example.com"):
            pass
    assert time.monotonic() - started < 0.20

    started = time.monotonic()
    async with api_throttle.api_slot("api.example.com"):
        pass
    assert time.monotonic() - started >= 0.05


@pytest.mark.asyncio
async def test_ten_calls_use_the_burst_not_one_per_second(monkeypatch):
    # Regression guard for the old global 1-call/second gate: ten calls in
    # one execution used to cost ~9 seconds. The default burst makes them
    # immediate; only the 11th call waits for the refill.
    monkeypatch.setattr(
        api_throttle,
        "_provider_config",
        _config(rate=5.0, burst=10, concurrency=10),
    )
    started = time.monotonic()
    for _ in range(10):
        async with api_throttle.api_slot("api.example.com"):
            pass
    assert time.monotonic() - started < 0.5


@pytest.mark.asyncio
async def test_different_providers_do_not_block_each_other(monkeypatch):
    monkeypatch.setattr(api_throttle, "_provider_config", _config(rate=2.0, burst=1))

    async with api_throttle.api_slot("a.example.com"):
        pass
    started = time.monotonic()
    async with api_throttle.api_slot("b.example.com"):
        pass
    assert time.monotonic() - started < 0.15


@pytest.mark.asyncio
async def test_provider_bucket_is_isolated_per_tenant(monkeypatch):
    monkeypatch.setattr(api_throttle, "_provider_config", _config(rate=2.0, burst=1))

    token = current_organization_id.set(1)
    try:
        async with api_throttle.api_slot("api.example.com"):
            pass
        started = time.monotonic()
        async with api_throttle.api_slot("api.example.com"):
            pass
        assert time.monotonic() - started >= 0.30

        # A different tenant has its own bucket and proceeds immediately.
        current_organization_id.set(2)
        started = time.monotonic()
        async with api_throttle.api_slot("api.example.com"):
            pass
        assert time.monotonic() - started < 0.15
    finally:
        current_organization_id.reset(token)


@pytest.mark.asyncio
async def test_retry_after_pauses_only_that_provider(monkeypatch):
    monkeypatch.setattr(api_throttle, "_provider_config", _config(rate=20.0, burst=5))

    api_throttle.note_provider_response(
        "api.example.com", 429, {"Retry-After": "0.20"}
    )
    started = time.monotonic()
    async with api_throttle.api_slot("api.example.com"):
        pass
    assert time.monotonic() - started >= 0.12

    started = time.monotonic()
    async with api_throttle.api_slot("other.example.com"):
        pass
    assert time.monotonic() - started < 0.15


@pytest.mark.asyncio
async def test_concurrency_cap(monkeypatch):
    monkeypatch.setattr(
        api_throttle,
        "_provider_config",
        _config(rate=1000.0, burst=100, concurrency=2),
    )
    active = 0
    peak = 0
    lock = asyncio.Lock()

    async def one() -> None:
        nonlocal active, peak
        async with api_throttle.api_slot("api.example.com"):
            async with lock:
                active += 1
                peak = max(peak, active)
            await asyncio.sleep(0.03)
            async with lock:
                active -= 1

    await asyncio.gather(*[one() for _ in range(6)])
    assert peak <= 2


@pytest.mark.asyncio
async def test_disabled_provider_pacing_falls_back_to_global(monkeypatch):
    monkeypatch.setattr(api_throttle, "_provider_config", _config(enabled=False))
    called: list[int] = []

    async def fake_global() -> None:
        called.append(1)

    monkeypatch.setattr(api_throttle, "wait_for_api_slot", fake_global)
    async with api_throttle.api_slot("api.example.com"):
        pass
    async with api_throttle.api_slot(None):
        pass
    assert called == [1, 1]


def test_provider_from_url_normalizes_host():
    assert provider_from_url("https://API.Example.com:443/path") == "api.example.com"
    assert provider_from_url("api.example.com:443") == "api.example.com"
    assert provider_from_url("") == ""
    assert provider_from_url("not a url") == ""


def test_default_google_sheets_pacing_stays_under_write_quota():
    from app.config import Settings
    from app.security.api_throttle import _parse_overrides

    raw = Settings.model_fields["provider_rate_limit_overrides"].default
    sheets = _parse_overrides(raw).get("sheets.googleapis.com")
    assert sheets is not None
    # 0.85 rps + burst 5 is at most ~56 requests in the first minute,
    # below Google's 60 write requests/minute/user quota.
    assert sheets["rps"] <= 0.9
    assert sheets["burst"] <= 5
    assert sheets["concurrency"] == 1


@pytest.mark.asyncio
async def test_safe_client_uses_provider_slot(monkeypatch):
    from app.security import safe_http_client as shc

    seen: list[str] = []

    @asynccontextmanager
    async def fake_slot(provider=None):
        seen.append(provider or "")
        yield

    monkeypatch.setattr(api_throttle, "api_slot", fake_slot)
    monkeypatch.setattr(api_throttle, "note_provider_response", lambda *a, **k: None)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True}, request=request)

    client = shc.SafeHTTPClient(transport=httpx.MockTransport(handler))
    response = await client.get("https://api.example.com/items")
    assert response.status_code == 200
    assert seen == ["api.example.com"]
