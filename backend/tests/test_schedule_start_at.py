from __future__ import annotations

import logging
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest

from app.engine.node_base import NodeContext
from app.nodes.schedule import ScheduleTriggerNode, ScheduleTriggerParams, TriggerRule
from app.scheduler import Scheduler


class _FakeDB:
    def commit(self) -> None:
        pass


def _rule(**overrides):
    values = {
        "id": "trig_1",
        "workflow_id": "wf_test",
        "user_id": 1,
        "workflow_version": 1,
        "workflow_data": {},
        "node_id": "schedule_1",
        "status": "active",
        "cron": "* * * * *",
        "timezone": "UTC",
        "interval_type": "minutes",
        "interval_value": 1,
        "start_at": datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc),
        "last_fired_at": None,
        "created_at": datetime(2026, 12, 24, 0, 0, tzinfo=timezone.utc),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_trigger_rule_start_at_is_validated_and_timezone_aware():
    rule = TriggerRule(
        interval="minutes",
        value=1,
        timezone="Asia/Kolkata",
        start_at="2026-12-23T00:00",
    )
    assert rule.start_at_utc() == datetime(2026, 12, 22, 18, 30, tzinfo=timezone.utc)

    aware = TriggerRule(
        interval="minutes",
        value=1,
        timezone="Asia/Kolkata",
        start_at="2026-12-23T00:00:00Z",
    )
    assert aware.start_at_utc() == datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc)

    with pytest.raises(ValueError):
        TriggerRule(interval="minutes", value=1, start_at="not-a-date")


def test_scheduler_first_run_uses_start_at_then_previous_run_window():
    scheduler = Scheduler()
    fired: list[dict] = []
    scheduler._try_start = lambda rule, item, db, occ: (fired.append(item) or True)  # type: ignore[method-assign]
    rule = _rule()
    db = _FakeDB()

    # Before start_at: nothing fires.
    assert scheduler._fire(rule, datetime(2026, 12, 22, 23, 59, tzinfo=timezone.utc), db) is False
    assert fired == []

    # At/after start_at: first run covers start_at -> current time.
    first_now = datetime(2026, 12, 24, 11, 35, tzinfo=timezone.utc)
    assert scheduler._fire(rule, first_now, db) is True
    assert len(fired) == 1
    assert fired[0]["timestamp"] == "2026-12-23T00:00:00+00:00"
    assert fired[0]["window_start"] == "2026-12-23T00:00:00+00:00"
    assert fired[0]["window_end"] == "2026-12-24T11:35:00+00:00"
    assert rule.last_fired_at == first_now

    # Not due again within the same interval.
    assert scheduler._fire(rule, datetime(2026, 12, 24, 11, 35, 30, tzinfo=timezone.utc), db) is False
    assert len(fired) == 1

    # Next minute: window starts at the previous run time, no records skipped.
    second_now = datetime(2026, 12, 24, 11, 36, tzinfo=timezone.utc)
    assert scheduler._fire(rule, second_now, db) is True
    assert len(fired) == 2
    assert fired[1]["timestamp"] == "2026-12-24T11:35:00+00:00"
    assert fired[1]["window_start"] == "2026-12-24T11:35:00+00:00"
    assert fired[1]["window_end"] == "2026-12-24T11:36:00+00:00"


@pytest.mark.asyncio
async def test_schedule_trigger_node_propagates_scheduler_payload():
    node = ScheduleTriggerNode()
    params = ScheduleTriggerParams.model_validate({
        "rules": [{"id": "r1", "interval": "minutes", "value": 1, "timezone": "UTC"}]
    })
    ctx = NodeContext(
        execution_id="exec", workflow_id="wf",
        logger=logging.getLogger("test"), http_client=httpx.AsyncClient(),
    )
    seeded = {
        "timestamp": "2026-12-24T11:00:00+00:00",
        "window_start": "2026-12-24T11:00:00+00:00",
        "window_end": "2026-12-24T11:01:00+00:00",
        "cron": "* * * * *",
    }
    try:
        result = await node.run(ctx, params, [seeded])
    finally:
        await ctx.http_client.aclose()
    assert result.output_items == [seeded]


@pytest.mark.asyncio
async def test_schedule_trigger_node_preview_uses_start_at_window():
    node = ScheduleTriggerNode()
    params = ScheduleTriggerParams.model_validate({
        "rules": [{
            "id": "r1",
            "interval": "minutes",
            "value": 1,
            "timezone": "UTC",
            "start_at": "2026-12-23T00:00",
        }]
    })
    ctx = NodeContext(
        execution_id="exec", workflow_id="wf",
        logger=logging.getLogger("test"), http_client=httpx.AsyncClient(),
    )
    try:
        result = await node.run(ctx, params, [])
    finally:
        await ctx.http_client.aclose()
    item = result.output_items[0]
    assert item["timestamp"] == "2026-12-23T00:00:00+00:00"
    assert item["window_start"] == "2026-12-23T00:00:00+00:00"
    assert "window_end" in item
