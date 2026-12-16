"""Event-loop-aware shared ``httpx.AsyncClient`` pool.

Creating a fresh ``httpx.AsyncClient`` per outbound call rebuilds SSL context,
cookie jars and connection pools repeatedly. Workflows, AI providers, OAuth
helpers and connector health checks may share a client instead. Clients are
keyed by the running event loop (so worker/test loops never reuse a client
across loops) and by timeout/options. They are closed during app shutdown.
"""

from __future__ import annotations

import asyncio
import threading
import weakref
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, cast

import httpx

_clients_by_loop: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[tuple[Any, ...], httpx.AsyncClient]
] = weakref.WeakKeyDictionary()
_lock = threading.Lock()


def _client_key(timeout: Any, kwargs: dict[str, Any]) -> tuple[Any, ...]:
    if isinstance(timeout, httpx.Timeout):
        timeout_key: tuple[Any, ...] = (
            "timeout",
            timeout.connect,
            timeout.read,
            timeout.write,
            timeout.pool,
        )
    elif timeout is None:
        timeout_key = ("default",)
    elif isinstance(timeout, (int, float)):
        timeout_key = ("scalar", float(timeout))
    else:
        timeout_key = ("repr", repr(timeout))
    extras = tuple(sorted((key, repr(value)) for key, value in kwargs.items()))
    return (timeout_key, extras)


def get_shared_async_client(
    timeout: Any = None, **kwargs: Any
) -> httpx.AsyncClient:
    """Return a pooled AsyncClient for the current event loop."""
    loop = asyncio.get_running_loop()
    key = _client_key(timeout, kwargs)
    with _lock:
        per_loop = _clients_by_loop.get(loop)
        if per_loop is None:
            per_loop = {}
            _clients_by_loop[loop] = per_loop
        client = per_loop.get(key)
        if client is None or getattr(client, "is_closed", False):
            if timeout is None:
                client = httpx.AsyncClient(**kwargs)
            else:
                client = httpx.AsyncClient(timeout=timeout, **kwargs)
            per_loop[key] = client
        return client


@asynccontextmanager
async def shared_async_client(
    timeout: Any = None, **kwargs: Any
) -> AsyncIterator[httpx.AsyncClient]:
    """Context-manager facade preserving ``async with`` call sites.

    The shared client is intentionally not closed on context exit.
    """
    yield get_shared_async_client(timeout=timeout, **kwargs)


async def close_shared_async_clients(
    loop: asyncio.AbstractEventLoop | None = None,
) -> None:
    """Close and forget pooled clients for the current/passed event loop."""
    try:
        target = loop or asyncio.get_running_loop()
    except RuntimeError:
        return
    with _lock:
        per_loop = _clients_by_loop.pop(target, None)
    if not per_loop:
        return
    for client in per_loop.values():
        aclose: Any = getattr(client, "aclose", None)
        if not callable(aclose):
            continue
        try:
            await cast(Any, aclose)()
        except Exception:
            pass
