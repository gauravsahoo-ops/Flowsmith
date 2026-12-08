"""Live node.step event contract."""

from __future__ import annotations

import pytest

from app.engine.executor import execute_workflow
from tests.conftest import conn, make_node, make_workflow


@pytest.mark.asyncio
async def test_node_step_events_include_full_payload():
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("set", "set_data", parameters={"values": {"x": 1}}),
        ],
        [conn("trigger", "set")],
    )
    events: list[dict] = []
    result = await execute_workflow(wf, event_sink=events.append)

    node_steps = [event for event in events if event.get("event") == "node.step"]
    assert node_steps, "expected live node.step events"
    step = next(event["step"] for event in node_steps if event.get("node_id") == "set")
    assert step["status"] == "success"
    assert step["step_id"].startswith("stp_")
    assert step["inputs"] is not None
    assert step["outputs"] is not None
    assert step["duration_ms"] >= 0
    assert any(item.get("step_id") == step["step_id"] for item in result.trace)


def test_db_event_sink_persists_step_payload():
    from app.db import get_session
    from app.models import ExecutionEvent
    from app.queue.worker import _DbEventSink

    execution_id = "exec_live_sink"
    sink = _DbEventSink(execution_id)
    try:
        sink({
            "event": "node.step",
            "node_id": "n1",
            "status": "success",
            "step": {
                "step_id": "stp_1_n1",
                "node_id": "n1",
                "inputs": {"main": [{"x": 1}]},
                "outputs": {"main": [{"y": 2}]},
            },
        })
    finally:
        sink.close()

    with get_session() as db:
        row = (
            db.query(ExecutionEvent)
            .filter(ExecutionEvent.execution_id == execution_id, ExecutionEvent.event == "node.step")
            .one()
        )
        assert row.payload["step_id"] == "stp_1_n1"
        assert row.payload["inputs"] == {"main": [{"x": 1}]}


def test_ws_db_drain_returns_step_payload():
    from app.api.ws import _drain_db_events
    from app.db import get_session
    from app.models import ExecutionEvent

    execution_id = "exec_ws_live_step"
    with get_session() as db:
        db.add(ExecutionEvent(
            execution_id=execution_id,
            seq=1,
            event="node.step",
            node_id="n1",
            status="success",
            payload={"step_id": "stp_1_n1", "outputs": {"main": [{"ok": True}]}},
        ))
        db.commit()
        events, after = _drain_db_events(db, execution_id, 0)

    assert after == 1
    assert events[0]["step"]["step_id"] == "stp_1_n1"
    assert events[0]["step"]["outputs"] == {"main": [{"ok": True}]}


@pytest.mark.asyncio
async def test_db_event_sink_async_timer_flushes_step_before_slow_node():
    import asyncio
    from app.db import get_session
    from app.models import ExecutionEvent
    from app.queue.worker import _DbEventSink

    execution_id = "exec_live_timer_flush"
    sink = _DbEventSink(execution_id)
    try:
        sink({
            "event": "node.started",
            "node_id": "trigger",
            "status": "running",
        })
        sink({
            "event": "node.step",
            "node_id": "trigger",
            "status": "success",
            "step": {
                "step_id": "stp_1_trigger",
                "node_id": "trigger",
                "node_type": "manual_trigger",
                "status": "success",
                "outputs": {"main": [{}]},
            },
        })
        sink({
            "event": "node.started",
            "node_id": "wait_1",
            "status": "running",
        })
        # Simulate a slow downstream Wait/HTTP node before sink.close() runs.
        await asyncio.sleep(0.15)
        with get_session() as db:
            rows = (
                db.query(ExecutionEvent)
                .filter(ExecutionEvent.execution_id == execution_id)
                .order_by(ExecutionEvent.seq)
                .all()
            )
            events = [r.event for r in rows]
            assert "node.step" in events
            assert "node.started" in events
    finally:
        sink.close()
