"""Engine tests --- THE most important file (spec 14, 51.1)."""

from __future__ import annotations

import asyncio

import pytest
import respx
import httpx

from app.engine.executor import execute_workflow
from tests.conftest import conn, make_node, make_workflow


async def test_simple_chain():
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("set", "set_data", parameters={"fields": {"greeting": "hello"}}),
        ],
        [conn("trigger", "set")],
    )
    result = await execute_workflow(wf, [{"name": "world"}])
    assert result.status == "success"
    assert result.results["set"]["main"] == [{"name": "world", "greeting": "hello"}]
    assert result.skipped == []


async def test_http_request_chain(respx_mock):
    respx_mock.get("https://api.example.com/data").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("http", "http_request", parameters={"method": "GET", "url": "https://api.example.com/data"}),
        ],
        [conn("trigger", "http")],
    )
    result = await execute_workflow(wf)
    assert result.status == "success"
    http_out = result.results["http"]["main"][0]
    assert http_out["status"] == 200
    assert http_out["ok"] is True


async def test_branching_true_route():
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("if", "if_condition", parameters={
                "condition": {"left": "{{ $json.subject }}", "operator": "contains", "right": "urgent"}
            }),
            make_node("slack", "slack"),
            make_node("db", "db"),
        ],
        [
            conn("trigger", "if"),
            conn("if", "slack", source_handle="true"),
            conn("if", "db", source_handle="false"),
        ],
    )
    result = await execute_workflow(wf, [{"subject": "urgent: please fix"}])
    assert result.status == "success"
    assert "slack" in result.results
    assert "db" not in result.results
    assert result.results["slack"]["main"][0]["sent_via"] == "slack"
    assert "db" in result.skipped


async def test_branching_false_route():
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("if", "if_condition", parameters={
                "condition": {"left": "{{ $json.subject }}", "operator": "contains", "right": "urgent"}
            }),
            make_node("slack", "slack"),
            make_node("db", "db"),
        ],
        [
            conn("trigger", "if"),
            conn("if", "slack", source_handle="true"),
            conn("if", "db", source_handle="false"),
        ],
    )
    result = await execute_workflow(wf, [{"subject": "weekly report"}])
    assert result.status == "success"
    assert "db" in result.results
    assert "slack" not in result.results
    assert "slack" in result.skipped


async def test_error_stops_downstream():
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("boom", "boom"),
            make_node("set", "set_data", parameters={"fields": {"x": 1}}),
        ],
        [conn("trigger", "boom"), conn("boom", "set")],
    )
    result = await execute_workflow(wf)
    assert result.status == "failed"
    assert result.error is not None
    assert result.error.code == "NODE_ERROR"
    assert result.error.node_id == "boom"
    assert "set" not in result.results
    assert "set" in result.skipped


async def test_wait_for_one_runs_when_one_branch_fails():
    """A wait_for_one merge should not be poisoned by a failed sibling.

    The failed branch still marks the execution failed, but the merge
    itself must run from the live branch instead of being skipped.
    """
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("boom", "boom"),
            make_node("ok", "set_data", parameters={"fields": {"ok": True}}),
            make_node(
                "join", "set_data", parameters={"fields": {"joined": True}},
                settings={"merge_mode": "wait_for_one"},
            ),
        ],
        [
            conn("trigger", "boom"),
            conn("trigger", "ok"),
            conn("boom", "join"),
            conn("ok", "join"),
        ],
    )
    result = await execute_workflow(wf)
    assert "join" in result.results, result.skipped
    assert result.results["join"]["main"][0]["joined"] is True
    assert result.status == "failed"


async def test_continue_on_error_passes_error_item():
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("boom", "boom", settings={"continue_on_error": True}),
            make_node("set", "set_data", parameters={"fields": {"noted": True}}),
        ],
        [conn("trigger", "boom"), conn("boom", "set")],
    )
    result = await execute_workflow(wf)
    assert result.status == "success"
    error_item = result.results["set"]["main"][0]
    assert error_item["noted"] is True
    assert error_item["$error"]["node_id"] == "boom"


async def test_expressions_resolve_from_input_and_nodes():
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("set", "set_data", parameters={
                "fields": {
                    "subject": "{{ $json.subject }}",
                    "from_node": "{{ $node.trigger.json.name }}",
                }
            }),
        ],
        [conn("trigger", "set")],
    )
    result = await execute_workflow(wf, [{"subject": "urgent!", "name": "Alice"}])
    assert result.status == "success"
    out = result.results["set"]["main"][0]
    assert out["subject"] == "urgent!"
    assert out["from_node"] == "Alice"


async def test_two_parents_merge_items():
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("a", "set_data", parameters={"fields": {"a": 1}}),
            make_node("b", "set_data", parameters={"fields": {"b": 2}}),
            make_node("c", "set_data", parameters={"fields": {"c": 3}}),
        ],
        [conn("trigger", "a"), conn("trigger", "b"), conn("a", "c"), conn("b", "c")],
    )
    result = await execute_workflow(wf)
    assert result.status == "success"
    c_items = result.results["c"]["main"]
    assert {"a": 1, "c": 3} in c_items
    assert {"b": 2, "c": 3} in c_items


async def test_node_timeout():
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("slow", "slow", settings={"timeout_seconds": 0.05}),
        ],
        [conn("trigger", "slow")],
    )
    result = await execute_workflow(wf)
    assert result.status == "failed"
    assert result.error is not None
    assert result.error.code == "NODE_TIMEOUT"
    assert result.error.retryable is True


async def test_external_task_cancellation():
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("slow", "slow"),
        ],
        [conn("trigger", "slow")],
    )
    task = asyncio.create_task(execute_workflow(wf))
    await asyncio.sleep(0.05)
    task.cancel()
    result = await task
    assert result.status == "cancelled"


async def test_unresolved_expression_kept_intact():
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("set", "set_data", parameters={"fields": {"missing": "{{ $json.nope }}"}}),
        ],
        [conn("trigger", "set")],
    )
    result = await execute_workflow(wf, [{"x": 1}])
    assert result.status == "success"
    assert result.results["set"]["main"][0]["missing"] == "{{ $json.nope }}"


async def test_multiple_trigger_items_flow_through():
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("set", "set_data", parameters={"fields": {"seen": True}}),
        ],
        [conn("trigger", "set")],
    )
    result = await execute_workflow(wf, [{"n": 1}, {"n": 2}])
    assert result.status == "success"
    assert result.results["set"]["main"] == [{"n": 1, "seen": True}, {"n": 2, "seen": True}]


async def test_split_out_empty_array_stops_downstream_flow():
    """When Split Out receives an empty list, it outputs 0 items and downstream nodes are skipped."""
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("split", "split", parameters={"fieldToSplitOut": "items"}),
            make_node("loop", "loop_over_items"),
            make_node("action", "set_data", parameters={"fields": {"executed": True}}),
        ],
        [conn("trigger", "split"), conn("split", "loop"), conn("loop", "action")],
    )
    # Payload has empty array for 'items'
    result = await execute_workflow(wf, [{"items": []}])
    assert result.status == "success"
    # Split Out produces empty list (0 items)
    assert result.results["split"]["main"] == []
    # Both downstream nodes must be skipped
    assert "loop" in result.skipped
    assert "action" in result.skipped
    assert "loop" not in result.results
    assert "action" not in result.results


async def test_split_out_always_output_data_flows_downstream():
    """When Split Out has alwaysOutputData: true, an empty input outputs [{}] and downstream nodes run."""
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("split", "split", parameters={"fieldToSplitOut": "items", "options": {"alwaysOutputData": True}}),
            make_node("action", "set_data", parameters={"fields": {"executed": True}}),
        ],
        [conn("trigger", "split"), conn("split", "action")],
    )
    result = await execute_workflow(wf, [{"items": []}])
    assert result.status == "success"
    assert result.results["split"]["main"] == [{}]
    assert "action" in result.results
    assert result.results["action"]["main"] == [{"executed": True}]


async def test_loop_over_items_iterative_batches_and_done_branch():
    """Loop Over Items with loop + back-edge + done executes batch-by-batch sequentially."""
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("loop", "loop_over_items", parameters={"batch_size": 2}),
            make_node("calc", "set_data", parameters={"fields": {"scaled": "{{ $json.id * 10 }}"}}),
            make_node("summary", "set_data", parameters={"fields": {"completed": True}}),
        ],
        [
            conn("trigger", "loop"),
            conn("loop", "calc", source_handle="loop"),
            conn("calc", "loop"),
            conn("loop", "summary", source_handle="done"),
        ],
    )
    items = [{"id": 1}, {"id": 2}, {"id": 3}, {"id": 4}, {"id": 5}]
    result = await execute_workflow(wf, items)
    assert result.status == "success"
    calc_out = result.results["calc"]["main"]
    assert [row["scaled"] for row in calc_out] == [10, 20, 30, 40, 50]
    done_out = result.results["loop"]["done"]
    assert [row["scaled"] for row in done_out] == [10, 20, 30, 40, 50]
    summary_out = result.results["summary"]["main"]
    assert len(summary_out) == 5
    assert all(row["completed"] is True for row in summary_out)
    calc_steps = [s for s in result.trace if s["node_id"] == "calc" and s["status"] == "success"]
    assert len(calc_steps) == 5
    assert [(s.get("item_index"), s.get("item_total")) for s in calc_steps] == [(1, 2), (2, 2), (1, 2), (2, 2), (3, 3)]


async def test_single_item_preview_processes_only_first_loop_item():
    """Inactive-workflow previews process only the first item from the source array."""
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("loop", "loop_over_items", parameters={"batch_size": 1}),
            make_node("calc", "set_data", parameters={"fields": {"scaled": "{{ $json.id * 10 }}"}}),
            make_node("summary", "set_data", parameters={"fields": {"completed": True}}),
        ],
        [
            conn("trigger", "loop"),
            conn("loop", "calc", source_handle="loop"),
            conn("calc", "loop"),
            conn("loop", "summary", source_handle="done"),
        ],
    )
    items = [{"id": 1}, {"id": 2}, {"id": 3}]
    result = await execute_workflow(wf, items, single_item=True)
    assert result.status == "success"
    assert result.results["calc"]["main"] == [{"id": 1, "scaled": 10}]
    assert result.results["summary"]["main"] == [
        {"id": 1, "scaled": 10, "completed": True}
    ]
    calc_steps = [
        s for s in result.trace
        if s["node_id"] == "calc" and s["status"] == "success"
    ]
    assert len(calc_steps) == 1


async def test_single_item_preview_preserves_downstream_split_and_multi_branch_merge():
    """single_item=True trims root entry arrays only, never downstream fan-out or merges."""
    wf = make_workflow(
        [
            make_node("split", "split", parameters={"fieldToSplitOut": "items"}),
            make_node("a", "set_data", parameters={"fields": {"branch": "a"}}),
            make_node("b", "set_data", parameters={"fields": {"branch": "b"}}),
            make_node("merge", "merge", parameters={"strategy": "concat"}),
        ],
        [
            conn("split", "a"),
            conn("split", "b"),
            conn("a", "merge"),
            conn("b", "merge"),
        ],
    )
    items = [{"items": [{"id": 1}, {"id": 2}]}, {"items": [{"id": 99}]}]
    result = await execute_workflow(wf, items, single_item=True)
    assert result.status == "success"
    # Entry seed had 2 items -> trimmed to 1 before splitting into 2 downstream items.
    assert len(result.results["a"]["main"]) == 2
    assert len(result.results["b"]["main"]) == 2
    # Downstream multi-branch merge receives all items from both branches (2 + 2 = 4).
    assert len(result.results["merge"]["main"]) == 4


async def test_loop_over_items_empty_input_skips_body_and_done():
    """When Loop Over Items receives no items, both loop body and done branch are skipped."""
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("split", "split", parameters={"fieldToSplitOut": "items"}),
            make_node("loop", "loop_over_items", parameters={"batch_size": 2}),
            make_node("body", "set_data", parameters={"fields": {"ran": True}}),
            make_node("done_node", "set_data", parameters={"fields": {"finished": True}}),
        ],
        [
            conn("trigger", "split"),
            conn("split", "loop"),
            conn("loop", "body", source_handle="loop"),
            conn("body", "loop"),
            conn("loop", "done_node", source_handle="done"),
        ],
    )
    result = await execute_workflow(wf, [{"items": []}])
    assert result.status == "success"
    assert "loop" in result.skipped
    assert "body" in result.skipped
    assert "done_node" in result.skipped
    assert "body" not in result.results
    assert "done_node" not in result.results


async def test_loop_over_items_body_failure_stops_and_skips_done():
    """Failure inside an iterative loop aborts remaining batches and skips the done branch."""
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("loop", "loop_over_items", parameters={"batch_size": 1}),
            make_node("boom", "boom"),
            make_node("done_node", "set_data", parameters={"fields": {"finished": True}}),
        ],
        [
            conn("trigger", "loop"),
            conn("loop", "boom", source_handle="loop"),
            conn("boom", "loop"),
            conn("loop", "done_node", source_handle="done"),
        ],
    )
    result = await execute_workflow(wf, [{"id": 1}, {"id": 2}])
    assert result.status == "failed"
    assert result.error is not None
    assert "done_node" in result.skipped
    assert "done_node" not in result.results


async def test_http_request_bounded_item_concurrency_preserves_order(monkeypatch):
    """Multi-item http_request runs items concurrently (up to 5) while preserving output order."""
    from app.nodes.http_request import HTTPRequestNode

    in_flight = 0
    peak = 0

    async def fake_run(self, ctx, params, input_items):
        nonlocal in_flight, peak
        from app.engine.node_base import NodeResult

        in_flight += 1
        peak = max(peak, in_flight)
        try:
            await asyncio.sleep(0.05)
            idx = input_items[0]["idx"]
            return NodeResult(output_items=[{"idx": idx, "status": 200, "ok": True}])
        finally:
            in_flight -= 1

    monkeypatch.setattr(HTTPRequestNode, "run", fake_run)
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("http", "http_request", parameters={"method": "GET", "url": "https://api.example.com/item"}),
        ],
        [conn("trigger", "http")],
    )
    items = [{"idx": i} for i in range(6)]
    result = await execute_workflow(wf, items)
    assert result.status == "success"
    assert peak >= 2
    assert [row["idx"] for row in result.results["http"]["main"]] == [0, 1, 2, 3, 4, 5]


async def test_multi_item_progress_emitted_past_trace_cap(monkeypatch):
    """Batches larger than MAX_INDIVIDUAL_TRACE_ITEMS emit node.progress events instead of going silent."""
    import app.engine.executor as exec_mod

    monkeypatch.setattr(exec_mod, "MAX_INDIVIDUAL_TRACE_ITEMS", 3)
    events: list[dict] = []
    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("set", "set_data", parameters={"fields": {"ok": True}}),
        ],
        [conn("trigger", "set")],
    )
    items = [{"n": i} for i in range(105)]
    result = await execute_workflow(wf, items, event_sink=events.append)
    assert result.status == "success"
    assert len(result.results["set"]["main"]) == 105
    prog = [ev for ev in events if ev.get("event") == "node.progress" and ev.get("node_id") == "set"]
    assert [(ev["processed"], ev["total"]) for ev in prog] == [(100, 105), (105, 105)]


async def test_on_node_output_checkpoints_upstream_before_downstream_finishes(monkeypatch):
    """Completed upstream nodes emit on_node_output before downstream nodes finish."""
    from app.nodes.set_data import SetDataNode

    checkpointed: list[tuple[str, object]] = []
    seen_upstream_when_downstream_started: list[str] = []

    orig_run = SetDataNode.run

    async def tracked_run(self, ctx, params, input_items):
        if params.fields.get("stage") == "downstream":
            seen_upstream_when_downstream_started.extend(nid for nid, _ in checkpointed)
        return await orig_run(self, ctx, params, input_items)

    monkeypatch.setattr(SetDataNode, "run", tracked_run)

    async def on_out(node_id: str, output: object) -> None:
        checkpointed.append((node_id, output))

    wf = make_workflow(
        [
            make_node("trigger", "manual_trigger"),
            make_node("upstream", "set_data", parameters={"fields": {"stage": "upstream"}}),
            make_node("downstream", "set_data", parameters={"fields": {"stage": "downstream"}}),
        ],
        [conn("trigger", "upstream"), conn("upstream", "downstream")],
    )
    result = await execute_workflow(wf, [{"k": 1}], on_node_output=on_out)
    assert result.status == "success"
    assert "upstream" in seen_upstream_when_downstream_started
    assert [nid for nid, _ in checkpointed] == ["trigger", "upstream", "downstream"]


