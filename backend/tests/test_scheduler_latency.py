"""Scheduler start-latency bounds."""

from __future__ import annotations

from app.scheduler import SECONDS_TICK_INTERVAL_S, TICK_INTERVAL_S, Scheduler


def test_scheduler_tick_intervals_are_bounded():
    assert 0 < TICK_INTERVAL_S <= 1.0
    assert 0 < SECONDS_TICK_INTERVAL_S <= 0.5


def test_scheduler_starts_with_fast_tick():
    scheduler = Scheduler()
    assert scheduler._cached_tick_s <= TICK_INTERVAL_S
