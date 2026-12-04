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
