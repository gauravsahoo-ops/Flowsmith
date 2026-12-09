"""Graph validation tests (spec 24.3, 51.1)."""

from __future__ import annotations

import pytest

from app.engine.errors import WorkflowValidationError
from app.engine.graph import build_graph, topological_sort, validate_graph
from tests.conftest import conn, make_node, make_workflow


def test_empty_workflow_allowed():
    # Empty canvas is a valid notes scratchpad — no crash, no validation error
    # (user can delete all nodes and add notes/comments)
    validate_graph(make_workflow([]))
    # Should produce empty order and not raise
    order = topological_sort(build_graph(make_workflow([])))
    assert order == []


def test_empty_workflow_with_stray_connection_rejected():
    """An empty canvas is valid, but it cannot smuggle dangling edges."""
    wf = make_workflow([], [conn("ghost", "also_ghost")])
    with pytest.raises(WorkflowValidationError) as exc:
        validate_graph(wf)
    assert "INVALID_CONNECTION" in [i["code"] for i in exc.value.issues]


def test_duplicate_node_ids_rejected():
    wf = make_workflow([make_node("n1", "manual_trigger"), make_node("n1", "set_data")])
    with pytest.raises(WorkflowValidationError) as exc:
        validate_graph(wf)
    codes = [i["code"] for i in exc.value.issues]
    assert "DUPLICATE_NODE_ID" in codes


def test_unknown_node_type_rejected():
    wf = make_workflow([make_node("n1", "does_not_exist")])
    with pytest.raises(WorkflowValidationError) as exc:
        validate_graph(wf)
    assert exc.value.issues[0]["code"] == "UNKNOWN_NODE_TYPE"


def test_invalid_parameter_rejected():
    wf = make_workflow([make_node("n1", "http_request", parameters={"url": ""})])
    with pytest.raises(WorkflowValidationError) as exc:
        validate_graph(wf)
    assert exc.value.issues[0]["code"] == "INVALID_PARAMETER"


def test_dangling_connection_rejected():
    wf = make_workflow(
        [make_node("n1", "manual_trigger")],
        [conn("n1", "ghost")],
    )
    with pytest.raises(WorkflowValidationError) as exc:
        validate_graph(wf)
    codes = [i["code"] for i in exc.value.issues]
    assert "INVALID_CONNECTION" in codes


def test_invalid_output_handle_rejected():
    wf = make_workflow(
        [make_node("n1", "manual_trigger"), make_node("n2", "set_data")],
        [conn("n1", "n2", source_handle="nope")],
    )
    with pytest.raises(WorkflowValidationError) as exc:
        validate_graph(wf)
    assert exc.value.issues[0]["code"] == "INVALID_OUTPUT_HANDLE"


def test_cycle_tolerated():
    """Cycles in the graph topology are now allowed. The engine runs
    each node at most once per pass, so a cycle simply means the
    involved node is scheduled in topological order (any valid order)
    and the cycle edges are extra incoming dependencies for ordering.
    """
    wf = make_workflow(
        [make_node("n1", "set_data"), make_node("n2", "set_data")],
        [conn("n1", "n2"), conn("n2", "n1")],
    )
    # Must not raise; both nodes must appear in the produced order.
    order = topological_sort(build_graph(wf))
    assert set(order) == {"n1", "n2"}
    assert len(order) == 2


def test_self_loop_tolerated():
    """Self-loops are tolerated by the engine (the node still runs once).
    The frontend's `canConnect` rejects self-loops at draw time for UX,
    but the backend should not crash on a workflow that contains one
    (e.g. from an API client or an old saved draft)."""
    wf = make_workflow(
        [make_node("n1", "set_data")],
        [conn("n1", "n1")],
    )
    order = topological_sort(build_graph(wf))
    assert order == ["n1"]


def test_valid_workflow_passes():
    wf = make_workflow(
        [
            make_node("n1", "manual_trigger"),
            make_node("n2", "set_data", parameters={"fields": {"a": 1}}),
        ],
        [conn("n1", "n2")],
    )
    validate_graph(wf)
    order = topological_sort(build_graph(wf))
    assert order.index("n1") < order.index("n2")


def test_duplicate_edges_do_not_break_topological_order():
    """Duplicate wires are allowed; they must not inflate dependency counts."""
    wf = make_workflow(
        [make_node("A", "set_data"), make_node("Z", "set_data"), make_node("B", "set_data")],
        [conn("A", "Z"), conn("A", "Z"), conn("Z", "B")],
    )
    order = topological_sort(build_graph(wf))
    assert order.index("A") < order.index("Z") < order.index("B")


def test_topological_order_respects_dependencies():
    wf = make_workflow(
        [make_node("n1", "set_data"), make_node("n2", "set_data"), make_node("n3", "set_data")],
        [conn("n1", "n3"), conn("n2", "n3")],
    )
    order = topological_sort(build_graph(wf))
    assert order.index("n3") > order.index("n1")
    assert order.index("n3") > order.index("n2")


def _setting_issues(wf):
    with pytest.raises(WorkflowValidationError) as exc:
        validate_graph(wf)
    return [i["code"] for i in exc.value.issues]


def test_invalid_merge_mode_rejected():
    wf = make_workflow(
        [make_node("n1", "set_data", settings={"merge_mode": "nope"})],
    )
    assert "INVALID_SETTING" in _setting_issues(wf)


def test_valid_merge_modes_accepted():
    for mode in ("wait_for_all", "wait_for_one", "combine"):
        wf = make_workflow(
            [make_node("n1", "set_data", settings={"merge_mode": mode})],
        )
        validate_graph(wf)


def test_invalid_retry_settings_rejected():
    wf = make_workflow(
        [make_node("n1", "set_data", settings={"retry_max_attempts": 50})],
    )
    assert "INVALID_SETTING" in _setting_issues(wf)

    wf = make_workflow(
        [make_node("n1", "set_data", settings={"retry_backoff_seconds": -1})],
    )
    assert "INVALID_SETTING" in _setting_issues(wf)


def test_boolean_and_nonfinite_settings_rejected():
    for settings in (
        {"retry_max_attempts": True},
        {"retry_backoff_seconds": float("nan")},
        {"timeout_seconds": float("inf")},
    ):
        wf = make_workflow(
            [make_node("n1", "set_data", settings=settings)],
        )
        assert "INVALID_SETTING" in _setting_issues(wf), settings

    for settings in ({"max_parallelism": True}, {"timeout_seconds": float("nan")}):
        wf = make_workflow([make_node("n1", "set_data")])
        wf.settings.update(settings)
        assert "INVALID_SETTING" in _setting_issues(wf), settings


def test_invalid_workflow_settings_rejected():
    wf = make_workflow([make_node("n1", "set_data")], wf_id="wf_s")
    wf.settings["max_parallelism"] = 0
    assert "INVALID_SETTING" in _setting_issues(wf)

    wf = make_workflow([make_node("n1", "set_data")], wf_id="wf_s2")
    wf.settings["timeout_seconds"] = -3
    assert "INVALID_SETTING" in _setting_issues(wf)


def test_loop_back_edge_is_visual_only():
    """A body -> loop edge expresses iteration in the editor; it must not
    block the loop node while it waits for its own body to finish."""
    wf = make_workflow(
        [
            make_node("load", "set_data"),
            make_node("split", "loop_over_items", parameters={"field": "records"}),
            make_node("save", "salesforce"),
        ],
        [
            conn("load", "split"),
            conn("split", "save", source_handle="loop"),
            conn("save", "split"),
        ],
    )
    graph = build_graph(wf)
    assert "save" not in graph["split"].input_node_ids
    assert "split" not in graph["save"].output_node_ids
    assert graph["save"].back_edges == ["split"]


def test_switch_dynamic_fallback_and_renamed_handles_validated():
    """Switch nodes support fallback, custom output_name, >3 rules, and expression outputs."""
    wf = make_workflow(
        [
            make_node(
                "sw",
                "switch",
                parameters={
                    "mode": "rules",
                    "rules": [
                        {"id": "r0", "rename_output": True, "output_name": "vip_tier"},
                        {"id": "r1"},
                        {"id": "r2"},
                        {"id": "r3"},
                    ],
                    "options": {"fallbackOutput": True},
                },
            ),
            make_node("vip_out", "noop"),
            make_node("r3_out", "noop"),
            make_node("fb_out", "noop"),
        ],
        [
            conn("sw", "vip_out", source_handle="vip_tier"),
            conn("sw", "r3_out", source_handle="route_3"),
            conn("sw", "fb_out", source_handle="fallback"),
        ],
    )
    validate_graph(wf)

    # Expression mode with 5 outputs must accept route_4
    wf_expr = make_workflow(
        [
            make_node("sw", "switch", parameters={"mode": "expression", "expression": "{{ $json.idx }}", "number_outputs": 5}),
            make_node("out4", "noop"),
        ],
        [conn("sw", "out4", source_handle="route_4")],
    )
    validate_graph(wf_expr)

    # Unconfigured handle must still be rejected
    wf_bad = make_workflow(
        [make_node("sw", "switch"), make_node("out", "noop")],
        [conn("sw", "out", source_handle="missing_branch")],
    )
    with pytest.raises(WorkflowValidationError) as exc:
        validate_graph(wf_bad)
    assert exc.value.issues[0]["code"] == "INVALID_OUTPUT_HANDLE"


def test_router_dynamic_route_handles_validated():
    """Router nodes accept route_0..route_{N-1} matching configured routes and reject out-of-range."""
    wf_ok = make_workflow(
        [make_node("r", "router", parameters={"routes": ["a", "b", "c", "d"]}), make_node("out3", "noop")],
        [conn("r", "out3", source_handle="route_3")],
    )
    validate_graph(wf_ok)

    wf_bad = make_workflow(
        [make_node("r", "router", parameters={"routes": ["a", "b"]}), make_node("out4", "noop")],
        [conn("r", "out4", source_handle="route_4")],
    )
    with pytest.raises(WorkflowValidationError) as exc:
        validate_graph(wf_bad)
    assert exc.value.issues[0]["code"] == "INVALID_OUTPUT_HANDLE"
