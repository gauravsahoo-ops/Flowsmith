"""Embedded consumer drain behavior."""

from __future__ import annotations

import pytest

from app.queue.worker import consume_until_idle


class _FakeWorker:
    def __init__(self, results: list[bool]) -> None:
        self._results = list(results)
        self.calls = 0

    async def consume_once(self) -> bool:
        self.calls += 1
        return self._results.pop(0)


@pytest.mark.asyncio
async def test_consume_until_idle_drains_without_sleeping_between_jobs():
    worker = _FakeWorker([True, True, False])
    assert await consume_until_idle(worker) == 2
    assert worker.calls == 3


@pytest.mark.asyncio
async def test_consume_until_idle_returns_zero_when_idle():
    worker = _FakeWorker([False])
    assert await consume_until_idle(worker) == 0
    assert worker.calls == 1
