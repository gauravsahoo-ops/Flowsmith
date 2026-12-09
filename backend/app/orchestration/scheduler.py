"""Ready-set graph scheduler extracted from the execution engine (spec 8.2).

The scheduler owns *when* a node runs: readiness (parents finished), merge
modes (``wait_for_all`` / ``wait_for_one``), the parallelism semaphore, pause
gating, bounded cancellation, the cycle fallback and the final status/event
decision. It does not know how a node executes: the engine injects an
``execute_node`` callback that runs the node with tracing and converts errors
into ``_fail`` records.

``initial_results`` doubles as the live results store. The engine passes a
fresh mapping seeded with persisted outputs; the scheduler marks those ids as
scheduled (so they are never re-executed), clears them from their children's
pending sets and records every new node output in the same mapping. The
public ``ExecutionResult.results`` field is only assigned on the pause and
final paths, matching the previous behavior exactly.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Awaitable, Callable

if TYPE_CHECKING:
    from app.engine.executor import ExecutionResult
    from app.engine.node_base import NodeContext
    from app.schemas.workflow import WorkflowNode

# Independent branches run concurrently by default. Callers can cap or
# serialize execution through workflow.settings.max_parallelism.
DEFAULT_MAX_PARALLELISM = 8

MERGE_MODES = ("wait_for_all", "wait_for_one", "combine")

NodeResults = dict[str, dict[str, list[dict[str, Any]]]]


def _merge_mode(node: WorkflowNode) -> str:
    mode = node.settings.get("merge_mode", "wait_for_all")
    return mode if mode in MERGE_MODES else "wait_for_all"


def _add_trace_step(result: Any, **kwargs: Any) -> None:
    """Append a trace row via the engine's canonical step builder.

    Imported lazily: ``app.engine.executor`` imports this module, so a
    module-level import would be circular. The builder is deliberately shared
    so its ``_cap``/telemetry behavior (and test patch targets) stay in one
    place.
    """
    from app.engine.executor import _add_step

    _add_step(result, **kwargs)


def _pending_map(graph: dict[str, Any], seeded: set[str]) -> dict[str, set[str]]:
    """Parents each node still waits for, with seeded parents cleared."""
    pending: dict[str, set[str]] = {
        nid: set(gnode.input_node_ids) for nid, gnode in graph.items()
    }

    # Children whose parents are all pre-seeded become ready immediately.
    for nid in seeded:
        gnode = graph.get(nid)
        if gnode is None:
            continue
        for child in gnode.output_node_ids:
            pending[child].discard(nid)
    return pending


def _cycle_candidate(
    graph: dict[str, Any],
    scheduled: set[str],
    results: NodeResults,
    result: ExecutionResult,
    cancelled: asyncio.Event,
    ctx: NodeContext,
) -> str | None:
    """Node with the fewest incomplete parents, or None when all are done.

    When every active task has drained and nodes remain unscheduled they are
    part of a cycle. Breaking it by running the node with the fewest remaining
    incomplete parents gives that node empty input (its parent has not
    produced output yet), which is the intended cycle-breaking semantics.
    """
    if cancelled.is_set() or ctx.is_cancelled():
        return None
    unscheduled = [
        nid for nid in graph
        if nid not in scheduled
        and nid not in result.skipped
        and nid not in result.node_errors
    ]
    if not unscheduled:
        return None
    unscheduled.sort(
        key=lambda nid: sum(1 for p in graph[nid].input_node_ids if p not in results)
    )
    return unscheduled[0]


def _mark_unreachable_skipped(
    graph: dict[str, Any],
    scheduled: set[str],
    results: NodeResults,
    result: ExecutionResult,
    cancelled: asyncio.Event,
    ctx: NodeContext,
) -> None:
    """Record nodes that could never become ready as skipped."""
    for nid in graph:
        if nid in scheduled or nid in result.skipped or nid in results or nid in result.node_errors:
            continue
        result.skipped.append(nid)
        _add_trace_step(
            result,
            node_id=nid,
            node_type=graph[nid].node.type,
            status="skipped",
            started_at=datetime.now(UTC).isoformat(),
            duration_ms=0,
            note=(
                "Execution cancelled; step was not executed."
                if (cancelled.is_set() or ctx.is_cancelled())
                else "Parent node failed; step was not executed."
            ),
        )


async def _drain_active(active: set[asyncio.Task[None]]) -> None:
    """Cancel active node tasks and wait a bounded time for them to unwind."""
    for task in list(active):
        if not task.done():
            task.cancel()
    if active:
        with contextlib.suppress(asyncio.CancelledError, asyncio.TimeoutError):
            await asyncio.wait(tuple(active), timeout=2.0)


def _reachable_forward(
    graph: dict[str, Any],
    starts: list[str],
    *,
    stop_at: set[str] | None = None,
    ignore_back_to: str | None = None,
) -> set[str]:
    """Forward reachability excluding back-edges and optional stop barrier."""
    visited: set[str] = set()
    stack = [s for s in starts if not stop_at or s not in stop_at]
    while stack:
        curr = stack.pop()
        if curr in visited or curr not in graph:
            continue
        if stop_at and curr in stop_at:
            continue
        visited.add(curr)
        gnode = graph[curr]
        for child in gnode.output_node_ids:
            if ignore_back_to and child in gnode.back_edges and child == ignore_back_to:
                continue
            if child in gnode.back_edges or (stop_at and child in stop_at):
                continue
            stack.append(child)
    return visited


def _detect_iterative_loops(graph: dict[str, Any]) -> dict[str, dict[str, set[str]]]:
    """Identify ``loop`` / ``loop_over_items`` nodes with an iterative body + done/back-edge."""
    configs: dict[str, dict[str, set[str]]] = {}
    for lid, lgn in graph.items():
        if lgn.node.type not in ("loop", "loop_over_items"):
            continue
        loop_children = [
            child
            for child in lgn.output_node_ids
            if (lid, "loop") in graph[child].input_connections
        ]
        done_children = [
            child
            for child in lgn.output_node_ids
            if (lid, "done") in graph[child].input_connections and child not in loop_children
        ]
        back_nodes = {gid for gid, gn in graph.items() if lid in gn.back_edges}
        if not loop_children or (not back_nodes and not done_children):
            continue
        done_reach = _reachable_forward(graph, done_children, ignore_back_to=lid) if done_children else set()
        body_ids = _reachable_forward(graph, loop_children, stop_at=done_reach, ignore_back_to=lid)
        body_ids.discard(lid)
        if not body_ids:
            continue
        configs[lid] = {
            "body_ids": body_ids,
            "back_nodes": back_nodes & body_ids,
            "done_children": set(done_children),
        }
    return configs


async def _run_loop_sub_dag(
    *,
    loop_id: str,
    cfg: dict[str, set[str]],
    graph: dict[str, Any],
    ctx: NodeContext,
    result: ExecutionResult,
    results: NodeResults,
    emit: Callable[..., Any],
    cancelled: asyncio.Event,
    execute_node: Callable[..., Awaitable[None]],
    max_parallelism: int,
) -> None:
    """Execute one iterative loop node batch-by-batch, then materialize accumulated outputs."""
    from app.engine.executor import ExecutionResult as _ExecutionResult

    body_ids = cfg["body_ids"]
    back_nodes = cfg["back_nodes"]
    done_children = cfg["done_children"]
    loop_gnode = graph[loop_id]
    loop_out = results.get(loop_id, {})
    items = list(loop_out.get("loop") or loop_out.get("main") or [])

    if not items:
        now = datetime.now(UTC).isoformat()
        for bid in sorted(body_ids):
            if bid not in result.skipped:
                result.skipped.append(bid)
                _add_trace_step(
                    result,
                    node_id=bid,
                    node_type=graph[bid].node.type,
                    status="skipped",
                    started_at=now,
                    duration_ms=0,
                    note="Loop received 0 items; step was not executed.",
                )
        results[loop_id] = {"loop": [], "done": [], "main": []}
        return

    raw_batch = (loop_gnode.node.parameters or {}).get("batch_size", 0)
    try:
        batch_size = int(raw_batch or 0)
    except (TypeError, ValueError):
        batch_size = 0
    step_size = batch_size if batch_size > 0 else 1
    batches = [items[i:i + step_size] for i in range(0, len(items), step_size)]

    terminal_body = back_nodes or {
        bid
        for bid in body_ids
        if not any(c in body_ids for c in graph[bid].output_node_ids if c not in graph[bid].back_edges)
    }

    accumulated_done: list[dict[str, Any]] = []
    body_accumulated: dict[str, dict[str, list[dict[str, Any]]]] = {bid: {} for bid in body_ids}

    for b_idx, batch in enumerate(batches):
        if cancelled.is_set() or ctx.is_cancelled():
            break

        iter_results: NodeResults = {k: v for k, v in results.items() if k not in body_ids}
        iter_results[loop_id] = {"loop": batch, "main": batch, "done": []}

        sub_result = _ExecutionResult()
        sub_result.emit_event = result.emit_event

        sub_scheduled: set[str] = {k for k in iter_results if k not in body_ids}
        sub_pending: dict[str, set[str]] = {
            bid: {p for p in graph[bid].input_node_ids if p in body_ids}
            for bid in body_ids
        }
        sub_sem = asyncio.Semaphore(max_parallelism)
        sub_active: set[asyncio.Task[None]] = set()

        async def _run_sub_node(bid: str) -> None:
            try:
                async with sub_sem:
                    try:
                        await execute_node(bid, None, results_override=iter_results, result_override=sub_result)
                    except TypeError:
                        await execute_node(bid, None)
            except asyncio.CancelledError:
                cancelled.set()
                ctx._cancelled = True
                emit("node.failed", node_id=bid, status="cancelled")
                _add_trace_step(
                    sub_result,
                    node_id=bid,
                    node_type=graph[bid].node.type,
                    status="cancelled",
                    started_at=datetime.now(UTC).isoformat(),
                    duration_ms=0,
                    note="Cancelled during loop iteration.",
                )
                return

            if sub_result.paused or bid in sub_result.node_errors or cancelled.is_set() or ctx.is_cancelled():
                return
            for child in graph[bid].output_node_ids:
                if child in graph[bid].back_edges or child not in body_ids:
                    continue
                if _merge_mode(graph[child].node) == "wait_for_one":
                    _schedule_sub(child)
                else:
                    sub_pending[child].discard(bid)
                    if not sub_pending[child]:
                        _schedule_sub(child)

        def _schedule_sub(bid: str) -> None:
            if (
                sub_result.paused
                or bid in sub_scheduled
                or bid not in body_ids
                or cancelled.is_set()
                or ctx.is_cancelled()
            ):
                return
            sub_scheduled.add(bid)
            task = asyncio.create_task(_run_sub_node(bid))
            sub_active.add(task)
            task.add_done_callback(sub_active.discard)

        for bid in body_ids:
            if not sub_pending[bid]:
                _schedule_sub(bid)

        while sub_active:
            done_tasks, _ = await asyncio.wait(tuple(sub_active), return_when=asyncio.FIRST_COMPLETED)
            sub_active.difference_update(done_tasks)
            if cancelled.is_set() or ctx.is_cancelled():
                await _drain_active(sub_active)
                break

        for st in sub_result.trace:
            step_copy = dict(st)
            step_copy["step_id"] = f"stp_{len(result.trace) + 1}_{step_copy['node_id']}"
            if step_copy.get("item_index") is None:
                step_copy["item_index"] = b_idx + 1
                step_copy["item_total"] = len(batches)
            result.trace.append(step_copy)

        for bid in body_ids:
            out_map = iter_results.get(bid)
            if isinstance(out_map, dict):
                for handle, hitems in out_map.items():
                    if isinstance(hitems, list):
                        body_accumulated[bid].setdefault(handle, []).extend(hitems)
            if bid in terminal_body and isinstance(out_map, dict):
                term_items = out_map.get("main")
                if not term_items:
                    for vals in out_map.values():
                        if isinstance(vals, list) and vals:
                            term_items = vals
                            break
                if term_items:
                    accumulated_done.extend(term_items)

        if sub_result.paused:
            results.update({bid: outs for bid, outs in body_accumulated.items() if outs})
            result.paused = True
            result.paused_node_id = sub_result.paused_node_id
            result.pause_info = sub_result.pause_info
            return
        if sub_result.error is not None:
            result.node_errors.update(sub_result.node_errors)
            result.error = sub_result.error
            now = datetime.now(UTC).isoformat()
            for dc in sorted(done_children):
                if dc not in result.skipped:
                    result.skipped.append(dc)
                    _add_trace_step(
                        result,
                        node_id=dc,
                        node_type=graph[dc].node.type,
                        status="skipped",
                        started_at=now,
                        duration_ms=0,
                        note="Loop body failed; step was not executed.",
                    )
            return

    for bid, outs in body_accumulated.items():
        if outs:
            results[bid] = outs
    results[loop_id] = {
        "loop": items,
        "done": accumulated_done,
        "main": accumulated_done,
    }


async def schedule_graph(
    *,
    graph: dict[str, Any],
    trigger_items: list[dict[str, Any]],
    ctx: NodeContext,
    result: ExecutionResult,
    emit: Callable[..., Any],
    cancelled: asyncio.Event,
    execute_node: Callable[..., Awaitable[None]],
    max_parallelism: int = DEFAULT_MAX_PARALLELISM,
    initial_results: NodeResults | None = None,
    on_node_output: Callable[[str, Any], Awaitable[None] | None] | None = None,
) -> None:
    """Run the graph's ready-set scheduler.

    Independent branches run concurrently; a node starts once its parents are
    done. ``execute_node`` is injected by the engine and receives
    ``(node_id, seed_items)`` where ``seed_items`` is the trigger payload for
    root nodes and ``None`` for connected nodes.

    ``initial_results`` is the live results mapping (see module docstring):
    its keys are treated as already-scheduled nodes, and executed nodes write
    their outputs into it.
    """
    results: NodeResults = initial_results if initial_results is not None else {}
    sem = asyncio.Semaphore(max_parallelism)
    active: set[asyncio.Task[None]] = set()
    scheduled: set[str] = set(results)
    pending = _pending_map(graph, scheduled)
    iterative_loops = _detect_iterative_loops(graph)
    managed_loop_bodies: set[str] = set()
    for lid, cfg in iterative_loops.items():
        if lid not in scheduled:
            managed_loop_bodies.update(cfg["body_ids"])

    async def _run_node(nid: str) -> None:
        gnode = graph[nid]
        seed = trigger_items if not gnode.input_connections else None
        try:
            async with sem:
                await execute_node(nid, seed)
        except asyncio.CancelledError:
            # The injected callback owns cancellation conversion while a node
            # runs; reaching here means the task was cancelled while waiting
            # for a parallelism slot. Mirror the callback's cancelled-node
            # record so the branch is not silently lost.
            cancelled.set()
            ctx._cancelled = True
            emit("node.failed", node_id=gnode.node.id, status="cancelled")
            _add_trace_step(
                result, node_id=gnode.node.id, node_type=gnode.node.type, status="cancelled",
                started_at=datetime.now(UTC).isoformat(), duration_ms=0,
                note="Cancelled during execution.",
            )
            return

        if result.paused:
            # A paused node stops the run: never schedule its descendants
            # (they resume from persisted outputs, not from an empty branch).
            return
        if nid in result.node_errors:
            return  # _fail already handled this branch's descendants
        if cancelled.is_set() or ctx.is_cancelled():
            return
        if nid in iterative_loops and nid not in results and nid in result.skipped:
            for bid in sorted(iterative_loops[nid]["body_ids"]):
                scheduled.add(bid)
                if bid not in result.skipped:
                    result.skipped.append(bid)
                    _add_trace_step(
                        result,
                        node_id=bid,
                        node_type=graph[bid].node.type,
                        status="skipped",
                        started_at=datetime.now(UTC).isoformat(),
                        duration_ms=0,
                        note="No input items arrived; step was not executed.",
                    )
        elif nid in iterative_loops:
            cfg = iterative_loops[nid]
            scheduled.update(cfg["body_ids"])
            await _run_loop_sub_dag(
                loop_id=nid,
                cfg=cfg,
                graph=graph,
                ctx=ctx,
                result=result,
                results=results,
                emit=emit,
                cancelled=cancelled,
                execute_node=execute_node,
                max_parallelism=max_parallelism,
            )
            if on_node_output is not None:
                for updated_id in [nid, *cfg["body_ids"]]:
                    if updated_id in results:
                        try:
                            maybe_coro = on_node_output(updated_id, results[updated_id])
                            if inspect.isawaitable(maybe_coro):
                                await maybe_coro
                        except Exception:
                            pass
            if result.paused or result.error is not None or cancelled.is_set() or ctx.is_cancelled():
                return

        for child in gnode.output_node_ids:
            # Skip back-edge scheduling (visual loop connections) and managed loop bodies
            if child in gnode.back_edges:
                continue
            if nid in iterative_loops and child in iterative_loops[nid]["body_ids"]:
                continue
            gchild = graph[child]
            if _merge_mode(gchild.node) == "wait_for_one":
                _schedule(child)
            else:
                pending[child].discard(nid)
                if not pending[child]:
                    _schedule(child)

    def _schedule(nid: str) -> None:
        if (
            result.paused
            or nid in scheduled
            or nid in managed_loop_bodies
            or cancelled.is_set()
            or ctx.is_cancelled()
        ):
            return
        scheduled.add(nid)
        task = asyncio.create_task(_run_node(nid))
        active.add(task)
        task.add_done_callback(active.discard)

    for nid in graph:
        if nid in managed_loop_bodies:
            continue
        if not graph[nid].input_connections:
            _schedule(nid)
        elif not pending[nid]:
            # All parents were pre-seeded (durable resume): ready now.
            _schedule(nid)

    try:
        while True:
            if cancelled.is_set() or ctx.is_cancelled():
                break
            while active:
                done, _ = await asyncio.wait(tuple(active), return_when=asyncio.FIRST_COMPLETED)
                active.difference_update(done)
                if cancelled.is_set() or ctx.is_cancelled():
                    break

            if cancelled.is_set() or ctx.is_cancelled():
                break
            # A pause stops new scheduling but lets already-running sibling
            # branches finish so their side effects and outputs are recorded.
            if result.paused:
                break

            candidate = _cycle_candidate(graph, scheduled | managed_loop_bodies, results, result, cancelled, ctx)
            if candidate is None:
                break
            _schedule(candidate)
    finally:
        if cancelled.is_set() or ctx.is_cancelled():
            await _drain_active(active)

    if result.paused:
        # Preserve the checkpoint. Unscheduled descendants are intentionally
        # neither executed nor marked skipped: the resume run replays the
        # paused node and continues from there.
        result.results = results
        result.status = "waiting_approval"
        result.trace.sort(key=lambda s: s["started_at"])
        return

    _mark_unreachable_skipped(graph, scheduled, results, result, cancelled, ctx)

    result.results = results
    result.trace.sort(key=lambda s: s["started_at"])  # chronological across parallel branches
    if result.status != "timeout" and (cancelled.is_set() or ctx.is_cancelled()):
        result.status = "cancelled"
        emit("execution.cancelled", status="cancelled")
    elif result.error:
        result.status = "failed"
        emit("execution.failed", status="failed")
    else:
        result.status = "success"
        emit("execution.completed", status="success")
