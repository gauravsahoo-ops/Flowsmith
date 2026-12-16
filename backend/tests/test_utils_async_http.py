"""Shared outbound HTTP client pooling tests."""

from __future__ import annotations

import pytest

from app.utils.async_http import (
    close_shared_async_clients,
    get_shared_async_client,
    shared_async_client,
)


@pytest.mark.asyncio
async def test_shared_client_reused_per_loop_timeout_and_closed():
    client = get_shared_async_client(timeout=5.0)
    assert get_shared_async_client(timeout=5.0) is client
    assert get_shared_async_client(timeout=10.0) is not client

    async with shared_async_client(timeout=5.0) as entered:
        assert entered is client
    assert client.is_closed is False

    await close_shared_async_clients()
    assert client.is_closed is True
    replacement = get_shared_async_client(timeout=5.0)
    assert replacement is not client
    await close_shared_async_clients()
